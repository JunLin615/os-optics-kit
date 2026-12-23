"""Which live cases a session may read or change. A channel holds the runs of every requirement of a workspace, and a
team or host-led delivery closes its requirement to every session without a design post (``delivery.portfolio``).

A case is closed when any requirement its records name is closed. Without a host session nothing is."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Iterable

from ..design_scope import DESIGNS_DIR, STORE_DIR
from ..team.store import actor as host_actor
from ..tree import store as st
from ..workflow_common import WorkflowError
from . import registry
from .channel import WORKSPACE_CHANNEL_DIR, folder_workspace


class Access:
    """The current session's view of one channel. Keep one per operation or reader: it remembers where the recorded
    paths lie, and asks the ledger every time."""

    def __init__(self, channel: str | Path) -> None:
        self.channel = Path(channel).resolve()
        self._places: dict[str, Path | None] = {}
        self._tails: dict[str, tuple[Any, Any, int, list[st.TreeStore]]] = {}

    def _workspace(self, path: str) -> Path | None:
        if path not in self._places:
            try:
                self._places[path] = folder_workspace(path)
            except (OSError, ValueError):
                self._places[path] = None
        return self._places[path]

    def _trees(self, records: Iterable[dict[str, Any] | None]) -> list[st.TreeStore]:
        """The trees of the requirements that the records name: in the channel's own workspace, in the session's and in
        those holding the recorded files (a channel can lie anywhere)."""
        named: dict[str, set[Path]] = {}
        for doc in records:
            design = doc.get("design") if isinstance(doc, dict) else None
            if doc is None or not isinstance(design, str) or not registry.valid_design(design):
                continue
            places = named.setdefault(design, set())
            for key in ("project", "run_dir", "origin_dir"):
                if isinstance(doc.get(key), str) and (found := self._workspace(doc[key])) is not None:
                    places.add(found)
        if not named:
            return []
        common = set()
        if self.channel.name == WORKSPACE_CHANNEL_DIR and self.channel.parent.name == STORE_DIR:
            common.add(self.channel.parent.parent)
        try:
            common.add(st.locate().workspace.resolve())
        except (WorkflowError, FileNotFoundError):  # the last: a deleted current directory
            pass
        return [st.TreeStore._resolved(place, design=design)
                for design, places in named.items() for place in sorted(places | common)]

    def closed(self, records: Iterable[dict[str, Any] | None]) -> bool:
        """Whether a reader passes over these records. Nothing was attempted, so nothing is recorded."""
        return bool(host_actor()) and self.any_closed(self._trees(records), {})

    @staticmethod
    def any_closed(trees: Iterable[st.TreeStore], known: dict[Path, bool]) -> bool:
        """``known`` keeps the answers of one pass, so many cases of one requirement ask its ledger once."""
        from ..delivery.portfolio import closed

        for tree in trees:
            if tree.root not in known:
                known[tree.root] = closed(tree)
            if known[tree.root]:
                return True
        return False

    def closed_tails(self, tails: dict[str, Any]) -> set[str]:
        """The keys of the closed ones among the cases a viewer follows (``follow.CaseTail``)."""
        if not host_actor():
            return set()
        known: dict[Path, bool] = {}
        found = set()
        for key, tail in list(tails.items()):
            meta, versions, count = tail.meta, tail.versions, len(tail.attempts)
            seen = self._tails.get(key)
            if seen is None or seen[0] is not meta or seen[1] is not versions or seen[2] != count:
                attempts = [each.doc for each in list(tail.attempts.values())]
                seen = self._tails[key] = meta, versions, count, self._trees([meta, *versions.values(), *attempts])
            if self.any_closed(seen[3], known):
                found.add(key)
        return found

    def case_closed(self, case_id: str) -> bool:
        return bool(host_actor()) and self.closed(_records(self.channel, case_id))

    def require(self, case_id: str) -> None:
        """Refuse an operation that names a closed case (``DELIVERY_DENIED``). The ledger records the refusal."""
        if not host_actor():
            return
        for tree in self._trees(_records(self.channel, case_id)):
            _enter(tree, case_id)


def viewer_session() -> str | None:
    """Whose view a viewer started by this process serves, as its descriptor records it: None without a host session."""
    session = (host_actor() or {}).get("session")
    return None if session is None else hashlib.sha256(session.encode("utf-8")).hexdigest()


def same_view(owner: Any, workspace: str | Path, channel: str | Path | None) -> bool:
    """Whether a running viewer of session ``owner`` (``viewer_session``) shows this session what its own would. Rights
    differ only where a team or host-led delivery exists. There a viewer without a session shows everything, and so
    suits a session that no delivery keeps out."""
    from ..delivery.portfolio import NAME, closed, follow

    if owner == viewer_session():
        return True
    places = {Path(workspace).resolve()}
    if channel is not None and (found := folder_workspace(channel)) is not None:
        places.add(found)
    try:
        places.add(st.locate().workspace.resolve())
    except (WorkflowError, FileNotFoundError):  # the last: a deleted current directory
        pass
    for place in places:
        folder = place / STORE_DIR
        for ledger in (folder / NAME, *sorted((folder / DESIGNS_DIR).glob(f"*/{NAME}"))):
            if not ledger.is_file():
                continue
            design = None if ledger.parent == folder else ledger.parent.name
            try:
                separated = follow(ledger).separated
            except WorkflowError:
                separated = True
            if separated and (owner is not None or closed(st.TreeStore._resolved(place, design=design))):
                return False
    return True


def _enter(tree: st.TreeStore, case_id: str) -> None:
    from ..delivery.portfolio import guard_access

    try:
        guard_access("live", opened=lambda: tree)
    except WorkflowError as exc:
        raise registry.LiveRunError(exc.code, str(exc), case_id=case_id) from None


def _records(channel: Path, case_id: str) -> list[dict[str, Any] | None]:
    """Every record of a case that can name a requirement (a stream an earlier kit wrote names none)."""
    if not registry.valid_id(case_id):
        return []
    return [registry.read_case(channel, case_id), *registry.read_versions(channel, case_id).values(),
            *(registry.read_attempt(channel, case_id, n) for n in registry.attempt_numbers(channel, case_id))]

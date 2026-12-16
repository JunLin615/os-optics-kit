"""Embedded Viewer hosting (``view --embed``): the frame policy, the approved parent origins and the bridge routes.

Frame policy. Ordinary ``view`` keeps ``X-Frame-Options: SAMEORIGIN`` and ``frame-ancestors 'self'``. In embedded mode
every response of this Viewer instance drops ``X-Frame-Options`` and sends ``frame-ancestors 'self' <parent
origins>``, where the parent origins are configured per instance, independently of the listener address
(``--parent-origin``; default ``DEFAULT_PARENT_ORIGINS``: only DSH Desktop's exact renderer origin ``dsh-app://app``).
A Web workbench's
origin is never implied: it is given explicitly, as the exact ``http://127.0.0.1:<port>`` or
``http://localhost:<port>`` it is served from (a ``:*`` port is accepted when given explicitly, and admits every page
on that host, whatever its port: on loopback that includes another OS user's local server, so ``view`` warns on
stderr). Ports are canonical decimal (``:05173`` is ``:5173``, the default port is dropped), as browsers serialize
origins. ``'self'`` stays because the Viewer frames its own engine pages. Chromium refuses
the source expression ``http://[::1]:*`` in ``frame-ancestors``, so an IPv6-literal parent is refused here: a
workbench served from ``[::1]`` is unsupported in v1.

Custom schemes (``CUSTOM_SCHEMES``: DSH Desktop's ``dsh-app``) come in two forms. The exact origin
``dsh-app://<host>`` (one DNS label, no port, path, user or wildcard; lowercased, as browsers serialize it) admits that
one origin only: DSH Desktop serves its workbench from ``dsh-app://app``, while sibling origins of the same scheme
(``dsh-app://shell`` serves the update windows) are refused. The scheme source ``dsh-app:`` admits every page of the
scheme; it is still accepted when given explicitly, for launchers that predate the exact form.

Routes (embedded mode only; GET/HEAD like every other route):

* ``/api/embed/config``: ``{v, instance_id, origin, parent_origins}`` (public; what the page bridge needs).
* ``/api/embed/proof?nonce=&instance_id=``: ``{v, nonce, instance_id, proof}``, the HMAC of ``embed_auth`` for this
  instance and its own origin. The Viewer page asks for it when its parent sends a challenge, so the secret itself
  never reaches the page, a URL, a response or a message.
* ``/api/embed/health?nonce=``: ``{v, nonce, instance_id, proof}``, a health proof bound to the instance, its origin,
  workspace and process; ``--ensure`` checks it against the descriptor before it reuses an instance. The workspace
  path and process id are inside the MAC only (the caller has them from the descriptor), never in the response.

The two proof routes refuse a request whose ``Sec-Fetch-Site`` header names another site or origin, so another site's
page in a browser cannot use them. A request without that header (a local process, a non-browser client) is answered:
under the v1 threat model that is acceptable, because a proof only says "the holder of this instance's secret serves
``http://127.0.0.1:<port>``". The MAC binds the Viewer's own origin and instance, so a local process can only obtain
proofs for the live instance it is talking to, which is exactly what a workbench wants verified; and a process that
later takes over a stale descriptor's port cannot reach the dead instance's secret to forge a proof for it. Hostile
code with the same file privileges can read the descriptor anyway and is outside the v1 boundary. Both routes also
refuse a malformed nonce or another instance's id.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from http import HTTPStatus
import os
import re
from typing import Any, Iterable
from urllib.parse import parse_qs

from . import embed_auth
from .snapshot import SnapshotError

#: The bind address of an embedded Viewer: an explicit IPv4 loopback socket (never a hostname, wildcard or IPv6).
EMBED_HOST = "127.0.0.1"
#: DSH Desktop's renderer (workbench) origin: the one page origin that frames the Viewer in the desktop app.
DESKTOP_PARENT_ORIGIN = "dsh-app://app"
#: Approved workbench (parent) origins when ``--parent-origin`` is not given: DSH Desktop's exact origin only (not the
#: whole ``dsh-app:`` scheme, whose other hosts are not the workbench); a Web workbench names its own origin explicitly.
DEFAULT_PARENT_ORIGINS = (DESKTOP_PARENT_ORIGIN,)
#: The only custom schemes a parent origin may name (DSH Desktop's), as an exact ``scheme://host`` origin or as a
#: scheme source ``scheme:``. Every other scheme (http(s) aside: ws, chrome-extension, moz-extension, file, ...) is
#: refused.
CUSTOM_SCHEMES = frozenset({"dsh-app"})
#: The page bridge, inserted into the Viewer's own pages in embedded mode.
BRIDGE_ASSET = "embed-bridge.js"
_BRIDGE_TAG = b'<script src="/assets/embed-bridge.js"></script>\n'

_HOST_SOURCE = re.compile(r"(https?)://([a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?)(?::(\*|[0-9]{1,5}))?")
_SCHEME_SOURCE = re.compile(r"([a-z][a-z0-9+.-]{0,31}):")
# a custom-scheme origin: scheme://one-dns-label (no dot, port, path, query, user or wildcard)
_CUSTOM_ORIGIN = re.compile(r"([a-z][a-z0-9+.-]{0,31})://([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)")


def validate_parent_origin(value: str) -> str:
    """One approved parent origin in its canonical spelling, or ``EMBED_ORIGIN_INVALID``.

    Accepted: ``http(s)://HOST[:PORT|:*]`` (a DNS name or an IPv4 literal; no path, user or wildcard host; a ``:*``
    port admits every port of that host), the exact origin ``<custom scheme>://<host>`` of a ``CUSTOM_SCHEMES`` scheme
    (``dsh-app://app``: one DNS label as the host; no port, path, user or wildcard) and, for older launchers, the scheme
    source ``dsh-app:``."""
    text = str(value).strip()
    lowered = text.lower()

    def refuse(why: str) -> SnapshotError:
        return SnapshotError("EMBED_ORIGIN_INVALID", f"--parent-origin {text!r}: {why}", origin=text)

    if lowered.startswith(("http://[", "https://[")):
        raise refuse("an IPv6-literal parent is unsupported in v1: Chromium refuses it in frame-ancestors; serve the "
                     "workbench from 127.0.0.1 or localhost")
    match = _HOST_SOURCE.fullmatch(lowered)
    if match:
        scheme, host, port = match.groups()
        if ".." in host:
            raise refuse("not a host name")
        if port not in (None, "*"):
            port = str(int(port))  # canonical decimal, as a browser serializes the origin (:05173 is :5173)
            if not 1 <= int(port) <= 65535:
                raise refuse("port out of range")
        if port is not None and port != "*" and int(port) == (80 if scheme == "http" else 443):
            port = None  # the default port: one spelling
        return f"{scheme}://{host}" + (f":{port}" if port else "")
    match = _CUSTOM_ORIGIN.fullmatch(lowered)
    if match:
        if match.group(1) not in CUSTOM_SCHEMES:
            raise refuse(f"the scheme {match.group(1)}: is not an approved workbench scheme (only "
                         f"{', '.join(sorted(CUSTOM_SCHEMES))})")
        return lowered
    match = _SCHEME_SOURCE.fullmatch(lowered)
    if match:
        if match.group(1) not in CUSTOM_SCHEMES:
            raise refuse(f"the scheme {match.group(1)}: is not an approved workbench scheme (only "
                         f"{', '.join(sorted(s + ':' for s in CUSTOM_SCHEMES))}); a scheme alone admits every page of "
                         "that scheme")
        return lowered
    raise refuse("use http(s)://HOST[:PORT|:*], the exact dsh-app://app origin or the dsh-app: scheme")


def parent_origins(values: Iterable[str] | None) -> tuple[str, ...]:
    """The approved parent origins: ``values`` validated (duplicates dropped, order kept), else the defaults."""
    items = list(values or ())
    if not items:
        return DEFAULT_PARENT_ORIGINS
    out: list[str] = []
    for item in items:
        canonical = validate_parent_origin(item)
        if canonical not in out:
            out.append(canonical)
    return tuple(out)


def origin_allowed(origin: str, patterns: Iterable[str]) -> bool:
    """Does the serialized ``origin`` (``event.origin``) match one approved pattern? An opaque ``"null"`` never does.

    A scheme source (``dsh-app:``) matches every ``dsh-app://<host>``; a ``:*`` port every port of its host; any other
    pattern (``dsh-app://app``, ``http://127.0.0.1:5173``) only the equal origin. The page bridge (``embed-bridge.js``)
    applies the same rule."""
    if not origin or origin == "null":
        return False
    for pattern in patterns:
        if pattern.endswith(":") and "//" not in pattern:
            if re.fullmatch(re.escape(pattern) + r"//[^/?#\s]+", origin):
                return True
            continue
        if pattern.endswith(":*"):
            if re.fullmatch(re.escape(pattern[:-2]) + r"(?::[0-9]{1,5})?", origin):
                return True
        elif origin == pattern:
            return True
    return False


@dataclass(frozen=True)
class EmbedConfig:
    """One embedded Viewer instance: its public id, approved parents, workspace and secret (never in its repr)."""

    instance_id: str
    workspace: str
    parent_origins: tuple[str, ...] = DEFAULT_PARENT_ORIGINS
    secret: bytes = field(default=b"", repr=False)

    def __post_init__(self) -> None:
        if len(self.secret) < embed_auth.MIN_SECRET_BYTES:
            raise ValueError("the embed secret needs at least 32 bytes")


def security_headers(common: Iterable[tuple[str, str]], csp: str,
                     embed: EmbedConfig | None) -> tuple[tuple[str, str], ...]:
    """The security headers of every response: ``common`` and ``csp`` as given in ordinary mode; in embedded mode
    without ``X-Frame-Options`` and with this instance's ``frame-ancestors``."""
    if embed is None:
        return (*tuple(common), ("Content-Security-Policy", csp))
    ancestors = "frame-ancestors " + " ".join(("'self'", *embed.parent_origins))
    directives = [part.strip() for part in csp.split(";") if part.strip()]
    directives = [d for d in directives if not d.startswith("frame-ancestors")] + [ancestors]
    kept = tuple((name, value) for name, value in common if name.lower() != "x-frame-options")
    return (*kept, ("Content-Security-Policy", "; ".join(directives)))


def page_headers(headers: Iterable[tuple[str, str]], embed: EmbedConfig | None) -> tuple[tuple[str, str], ...]:
    """The headers of a page or redirect response. In ordinary mode, ``headers`` as given. In embedded mode the page's
    ``Cross-Origin-Resource-Policy`` is ``cross-origin``: the workbench checks that the Viewer is alive with a
    credential-less ``no-cors`` fetch of the page URL from its own origin, which ``same-origin`` makes the browser
    refuse (``ERR_BLOCKED_BY_RESPONSE.NotSameOrigin``), so the Viewer looked dead and was never shown. Who may frame
    the page is still decided by ``frame-ancestors``; JSON routes and assets keep ``same-origin``."""
    headers = tuple(headers)
    if embed is None:
        return headers
    return tuple((name, "cross-origin" if name.lower() == "cross-origin-resource-policy" else value)
                 for name, value in headers)


def page_bytes(html: bytes, embed: EmbedConfig | None) -> bytes:
    """A Viewer page as served: in embedded mode with the bridge script at the end of its head (after prefs.js,
    whose host overrides the bridge sets)."""
    if embed is None:
        return html
    head = html.find(b"</head>")
    return html if head < 0 else html[:head] + _BRIDGE_TAG + html[head:]


def viewer_origin(port: int) -> str:
    return f"http://{EMBED_HOST}:{port}"


def handle_request(handler: Any, path: str, query: str, *, head: bool) -> None:
    """Answer ``/api/embed/...`` for the embedded server of ``handler`` (module docstring)."""
    embed: EmbedConfig = handler.server.embed
    origin = viewer_origin(handler.server.server_address[1])

    def error(status: HTTPStatus, code: str, message: str) -> None:
        handler._send_json(status, {"error": {"code": code, "message": message}}, head=head)

    if path == "/api/embed/config":
        handler._send_json(HTTPStatus.OK, {"v": embed_auth.PROTOCOL_VERSION, "instance_id": embed.instance_id,
                                           "origin": origin, "parent_origins": list(embed.parent_origins)},
                           head=head)
        return
    if path not in ("/api/embed/proof", "/api/embed/health"):
        error(HTTPStatus.NOT_FOUND, "NOT_FOUND", f"not found: {path[:200]}")
        return
    fetch_site = (handler.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if fetch_site and fetch_site != "same-origin":
        error(HTTPStatus.FORBIDDEN, "EMBED_FORBIDDEN", "only the Viewer's own pages may ask for a proof")
        return
    params = parse_qs(query, keep_blank_values=True)
    nonce = (params.get("nonce") or [""])[0]
    if not embed_auth.nonce_ok(nonce):
        error(HTTPStatus.BAD_REQUEST, "EMBED_NONCE_INVALID",
              "nonce must be unpadded base64url of at least 32 random bytes")
        return
    if path == "/api/embed/proof":
        instance_id = (params.get("instance_id") or [""])[0]
        if instance_id != embed.instance_id:
            error(HTTPStatus.CONFLICT, "EMBED_INSTANCE_MISMATCH", "the challenge names another Viewer instance")
            return
        proof = embed_auth.compute_proof(embed.secret, nonce, embed.instance_id, origin)
        handler._send_json(HTTPStatus.OK, {"v": embed_auth.PROTOCOL_VERSION, "nonce": nonce,
                                           "instance_id": embed.instance_id, "proof": proof}, head=head)
        return
    proof = embed_auth.compute_health_proof(embed.secret, nonce, embed.instance_id, origin, embed.workspace,
                                            os.getpid())
    # the workspace path and pid are bound by the MAC only: the caller has them from the descriptor
    handler._send_json(HTTPStatus.OK, {"v": embed_auth.PROTOCOL_VERSION, "nonce": nonce,
                                       "instance_id": embed.instance_id, "proof": proof}, head=head)

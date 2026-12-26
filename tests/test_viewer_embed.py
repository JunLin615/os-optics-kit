"""``os-optics-kit view --embed`` (#143 B1): frame policy, IPv4 loopback bind, endpoint descriptor, identity proof and
``--ensure``. The page bridge's message handling runs in a real browser in ``tests/test_viewer_browser.py``."""

from __future__ import annotations

import base64
import contextlib
import errno
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

from os_optics_kit.viewer import LocalViewerServer, SnapshotError, embed, embed_auth, endpoint
from os_optics_kit.viewer import server as server_module
from tests.workflow_fixtures import ROOT, TempDir, requires_engine

PROJECT = ROOT / "cases" / "detector-measurements" / "project.json"
POSIX = sys.platform != "win32"
requires_posix = unittest.skipUnless(POSIX, "POSIX permissions")
ENV = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "tools"), str(ROOT),
                                                     os.environ.get("PYTHONPATH", "")])}


def _child_python(env=None):
    """Launch the interpreter itself so Popen owns the process whose PID and lifetime these tests check."""
    base = getattr(sys, "_base_executable", sys.executable)
    if not POSIX and os.path.normcase(base) != os.path.normcase(sys.executable):
        # Match multiprocessing.popen_spawn_win32: bypass the venv redirector but keep its environment.
        return base, {**(os.environ if env is None else env), "__PYVENV_LAUNCHER__": sys.executable}
    return sys.executable, env


def _nonce() -> str:
    return embed_auth.b64u_encode(secrets.token_bytes(32))


#: Parent origins a test workbench on loopback uses (given explicitly: the default admits only DSH Desktop's
#: dsh-app://app; the dsh-app: scheme source is what older launchers still pass).
LOOPBACK_PARENTS = ("http://127.0.0.1:*", "http://localhost:*", "dsh-app:")


def _config(workspace: str = "/ws", origins: tuple[str, ...] = embed.DEFAULT_PARENT_ORIGINS) -> embed.EmbedConfig:
    instance_id, secret = endpoint.new_identity()
    return embed.EmbedConfig(instance_id=instance_id, workspace=workspace, parent_origins=origins, secret=secret)


def _independent_proof(secret: bytes, nonce: str, instance_id: str, origin: str) -> str:
    """The proof as the issue states it, computed without the module under test."""
    message = json.dumps(["os-optics.viewer-auth.v1", nonce, instance_id, origin], separators=(",", ":"))
    mac = hmac.new(secret, message.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode("ascii").rstrip("=")


def _get(port: int, path: str, headers: dict | None = None, host: str = "127.0.0.1") -> tuple[int, dict, bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=10)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
    finally:
        conn.close()


def _head(port: int, path: str) -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("HEAD", path)
        response = conn.getresponse()
        response.read()
        return {name.lower(): value for name, value in response.getheaders()}
    finally:
        conn.close()


class _FakeSession:
    """Enough of a ViewerSession for the routes that never read a snapshot (assets, /api/embed/*)."""

    poll_interval = 0.4

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------------------------- proof

class ProofTests(unittest.TestCase):
    def setUp(self):
        self.instance_id, self.secret = endpoint.new_identity()
        self.origin = "http://127.0.0.1:43210"
        self.descriptor = {"instance_id": self.instance_id, "origin": self.origin,
                           "secret": embed_auth.b64u_encode(self.secret)}

    def test_identity_is_random_hex_and_32_secret_bytes(self):
        ids = {endpoint.new_identity()[0] for _ in range(20)}
        self.assertEqual(len(ids), 20)
        self.assertTrue(all(len(i) == 32 and int(i, 16) >= 0 for i in ids))
        self.assertEqual(len(self.secret), 32)
        self.assertNotIn("=", self.descriptor["secret"])
        self.assertEqual(embed_auth.b64u_decode(self.descriptor["secret"]), self.secret)

    def test_proof_matches_the_stated_construction_and_the_reference_verifier(self):
        nonce = _nonce()
        proof = embed_auth.compute_proof(self.secret, nonce, self.instance_id, self.origin)
        self.assertEqual(proof, _independent_proof(self.secret, nonce, self.instance_id, self.origin))
        self.assertNotIn("=", proof)
        self.assertTrue(embed_auth.verify_descriptor_proof(self.descriptor, nonce, self.origin, proof))

    def test_wrong_secret_instance_origin_nonce_or_replay_fail(self):
        nonce = _nonce()
        proof = embed_auth.compute_proof(self.secret, nonce, self.instance_id, self.origin)
        stale = dict(self.descriptor, secret=embed_auth.b64u_encode(secrets.token_bytes(32)))
        other_instance = dict(self.descriptor, instance_id=endpoint.new_identity()[0])
        cases = {
            "stale or wrong secret": (stale, nonce, self.origin, proof),
            "other instance": (other_instance, nonce, self.origin, proof),
            "other origin": (self.descriptor, nonce, "http://127.0.0.1:43211", proof),
            "replayed for a fresh nonce": (self.descriptor, _nonce(), self.origin, proof),
            "short nonce": (self.descriptor, embed_auth.b64u_encode(b"x" * 16), self.origin,
                            embed_auth.compute_proof(self.secret, embed_auth.b64u_encode(b"x" * 16),
                                                     self.instance_id, self.origin)),
            "padded nonce": (self.descriptor, nonce + "=", self.origin, proof),
            "not a string": (self.descriptor, nonce, self.origin, None),
            "truncated proof": (self.descriptor, nonce, self.origin, proof[:-1]),
            "short secret": (dict(self.descriptor, secret=embed_auth.b64u_encode(b"k" * 16)), nonce, self.origin,
                             proof),
            "no secret": ({k: v for k, v in self.descriptor.items() if k != "secret"}, nonce, self.origin, proof),
        }
        for name, args in cases.items():
            with self.subTest(name):
                self.assertFalse(embed_auth.verify_descriptor_proof(*args))

    def test_health_and_auth_domains_do_not_verify_each_other(self):
        nonce = _nonce()
        health = embed_auth.compute_health_proof(self.secret, nonce, self.instance_id, self.origin, "/ws", 7)
        self.assertFalse(embed_auth.verify_descriptor_proof(self.descriptor, nonce, self.origin, health))
        answer = {"instance_id": self.instance_id, "origin": self.origin, "workspace": "/ws", "pid": 7,
                  "nonce": nonce, "proof": embed_auth.compute_proof(self.secret, nonce, self.instance_id, self.origin)}
        full = dict(self.descriptor, workspace="/ws", pid=7)
        self.assertFalse(embed_auth.verify_health(full, nonce, answer))
        self.assertTrue(embed_auth.verify_health(full, nonce, dict(answer, proof=health)))
        self.assertFalse(embed_auth.verify_health(dict(full, workspace="/other"), nonce, dict(answer, proof=health)))

    def test_base64url_is_strict(self):
        for bad in ("", "a", "ab=", "a+b/", "ab cd", "AB", 7):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                embed_auth.b64u_decode(bad)  # type: ignore[arg-type]
        self.assertEqual(embed_auth.b64u_decode("AA"), b"\x00")


# --------------------------------------------------------------------------------------------- frame policy

class FramePolicyTests(unittest.TestCase):
    def test_parent_origins_are_validated_and_ipv6_literals_refused(self):
        ok = {"http://127.0.0.1:*": "http://127.0.0.1:*", "http://LOCALHOST:5173": "http://localhost:5173",
              "dsh-app:": "dsh-app:", "https://workbench.example:443": "https://workbench.example",
              # DSH Desktop's exact origin, as browsers serialize it (lowercase), and another single-label host
              "dsh-app://app": "dsh-app://app", "DSH-APP://APP": "dsh-app://app", " dsh-app://app ": "dsh-app://app",
              "dsh-app://shell": "dsh-app://shell",
              "http://127.0.0.1:80": "http://127.0.0.1",
              # canonical decimal ports, as a browser serializes event.origin
              "http://127.0.0.1:05173": "http://127.0.0.1:5173", "http://localhost:00080": "http://localhost",
              "https://workbench.example:0443": "https://workbench.example"}
        for given, canonical in ok.items():
            with self.subTest(given=given):
                self.assertEqual(embed.validate_parent_origin(given), canonical)
        for bad in ("http://[::1]:*", "http://[::1]:8080", "*", "'self'", "null", "http:", "https:", "data:",
                    "http://*.example", "http://host/path", "http://user@host", "http://host:0", "http://host:99999",
                    "ftp://host", "", "chrome-extension:", "moz-extension:", "ws:", "wss:", "file:",
                    "vscode-webview:", "app:", "dsh-app-evil:",
                    # a custom-scheme origin is one exact scheme://label: no dot, port, path, user, wildcard or other
                    # scheme
                    "dsh-app://app.evil", "dsh-app://app:1234", "dsh-app://app/path", "dsh-app://app/",
                    "dsh-app://user@app", "dsh-app://*", "dsh-app://", "dsh-app://-app", "dsh-app://app?x",
                    "dsh-app://app#x", "dsh-other://app", "dsh-app-evil://app", "file://", "file:///", "app://app",
                    "chrome-extension://app"):
            with self.subTest(bad=bad), self.assertRaises(SnapshotError) as caught:
                embed.validate_parent_origin(bad)
            self.assertEqual(caught.exception.code, "EMBED_ORIGIN_INVALID")
        self.assertEqual(embed.parent_origins(None), embed.DEFAULT_PARENT_ORIGINS)
        # the default is DSH Desktop's exact workbench origin, in its canonical spelling: no scheme source, and no
        # http(s) parent is ever implied
        self.assertEqual(embed.DEFAULT_PARENT_ORIGINS, (embed.DESKTOP_PARENT_ORIGIN,))
        self.assertEqual(embed.parent_origins(embed.DEFAULT_PARENT_ORIGINS), embed.DEFAULT_PARENT_ORIGINS)
        self.assertFalse(any(o.endswith(":") or o.startswith("http") for o in embed.DEFAULT_PARENT_ORIGINS))
        self.assertEqual(embed.parent_origins(["dsh-app:", "DSH-APP:"]), ("dsh-app:",))
        self.assertEqual(embed.parent_origins(["dsh-app://app", "DSH-APP://APP"]), ("dsh-app://app",))
        self.assertEqual(embed.parent_origins(["http://127.0.0.1:5173", "dsh-app:"]),
                         ("http://127.0.0.1:5173", "dsh-app:"))
        self.assertNotIn("[::1]", " ".join(embed.DEFAULT_PARENT_ORIGINS))
        # a zero-padded port matches the origin the browser reports
        self.assertTrue(embed.origin_allowed("http://127.0.0.1:5173", embed.parent_origins(["http://127.0.0.1:05173"])))
        with self.assertRaises(SnapshotError):
            embed.validate_parent_origin("http://host:00000")

    def test_the_default_admits_only_the_desktop_workbench_origin(self):
        self.assertTrue(embed.origin_allowed(embed.DESKTOP_PARENT_ORIGIN, embed.DEFAULT_PARENT_ORIGINS))
        # any local page (another port, another loopback name), an opaque origin and the desktop scheme's other hosts:
        # refused by default
        for origin in ("http://127.0.0.1:5173", "http://localhost:3000", "https://127.0.0.1", "null", "",
                       "chrome-extension://abcdef", "dsh-app:", "dsh-app://main", "dsh-app://workbench",
                       "dsh-app://shell"):
            with self.subTest(origin=origin):
                self.assertFalse(embed.origin_allowed(origin, embed.DEFAULT_PARENT_ORIGINS))

    def test_a_viewer_started_for_the_exact_desktop_origin_refuses_every_sibling(self):
        """C2: a Viewer started with ``--parent-origin dsh-app://app`` admits that origin only: the update windows'
        ``dsh-app://shell``, any other host, port, path, user or wildcard, another scheme, a lookalike scheme, an
        http(s) page named app, an opaque or a file origin are refused; its frame-ancestors names exactly that origin.
        The older scheme source still admits the desktop scheme's every host (what older launchers asked for)."""
        exact = embed.parent_origins(["dsh-app://app"])
        self.assertTrue(embed.origin_allowed("dsh-app://app", exact))
        siblings = ("dsh-app://shell", "dsh-app://main", "dsh-app://appx", "dsh-app://app.evil", "dsh-app://app:1234",
                    "dsh-app://app/path", "dsh-app://user@app", "dsh-app://*", "dsh-other://app", "dsh-app-evil://app",
                    "http://app", "https://app", "null", "file://", "", "dsh-app:", "DSH-APP://APP")
        for origin in siblings:
            with self.subTest(origin=origin):
                self.assertFalse(embed.origin_allowed(origin, exact))
        headers = dict(embed.security_headers(server_module.COMMON_SECURITY_HEADERS, server_module.APP_CSP,
                                              _config(origins=exact)))
        self.assertTrue(headers["Content-Security-Policy"].endswith("frame-ancestors 'self' dsh-app://app"),
                        headers["Content-Security-Policy"])
        legacy = embed.parent_origins(["dsh-app:"])
        for origin in ("dsh-app://app", "dsh-app://shell", "dsh-app://main"):
            with self.subTest(legacy=origin):
                self.assertTrue(embed.origin_allowed(origin, legacy))

    def test_origin_matching(self):
        patterns = LOOPBACK_PARENTS  # an explicit :* port admits every port of that host
        for origin in ("http://127.0.0.1:5173", "http://127.0.0.1", "http://localhost:9", "dsh-app://main"):
            with self.subTest(origin=origin):
                self.assertTrue(embed.origin_allowed(origin, patterns))
        for origin in ("null", "", "http://[::1]:5173", "https://127.0.0.1:5173", "http://127.0.0.2:5173",
                       "http://evil.localhost:1", "dsh-app:", "dsh-app://main/path", "http://localhost.evil:1"):
            with self.subTest(origin=origin):
                self.assertFalse(embed.origin_allowed(origin, patterns))
        self.assertTrue(embed.origin_allowed("http://localhost:5173", ("http://localhost:5173",)))
        self.assertFalse(embed.origin_allowed("http://localhost:5174", ("http://localhost:5173",)))

    def test_ordinary_headers_are_unchanged_and_embedded_ones_name_the_parents(self):
        ordinary = dict(embed.security_headers(server_module.COMMON_SECURITY_HEADERS, server_module.APP_CSP, None))
        self.assertEqual(ordinary["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(ordinary["Content-Security-Policy"], server_module.APP_CSP)
        self.assertTrue(server_module.APP_CSP.endswith("frame-ancestors 'self'"))
        config = _config(origins=("http://localhost:*", "dsh-app:"))
        embedded = dict(embed.security_headers(server_module.COMMON_SECURITY_HEADERS, server_module.APP_CSP, config))
        self.assertNotIn("X-Frame-Options", embedded)
        csp = embedded["Content-Security-Policy"]
        self.assertTrue(csp.endswith("frame-ancestors 'self' http://localhost:* dsh-app:"), csp)
        self.assertEqual(csp.count("frame-ancestors"), 1)
        self.assertIn("script-src 'self'", csp)
        self.assertEqual(embedded["Cache-Control"], "no-store")

    def test_the_config_hides_its_secret(self):
        config = _config()
        self.assertNotIn(config.secret.hex(), repr(config))
        self.assertNotIn(embed_auth.b64u_encode(config.secret), repr(config))
        with self.assertRaises(ValueError):
            embed.EmbedConfig(instance_id="x", workspace="/ws", secret=b"short")


# --------------------------------------------------------------------------------------------- descriptor files

@contextlib.contextmanager
def _group_lookup(folder: Path, *, members: tuple[str, ...] = ("owner",), name: str = "owner",
                  other_primary: bool = False, owner_primary: bool = True, unknown: bool = False):
    """Answer the user and group database lookups for ``folder``'s owner and group as if its owner were ``owner`` and
    its group ``name`` with the supplementary ``members`` (``other_primary``: another user's primary group too)."""
    st = os.stat(folder)
    owner_entry = SimpleNamespace(pw_name="owner", pw_uid=st.st_uid, pw_gid=st.st_gid if owner_primary else -1)
    other_entry = SimpleNamespace(pw_name="someone-else", pw_uid=st.st_uid + 4242,
                                  pw_gid=st.st_gid if other_primary else -1)
    group_entry = SimpleNamespace(gr_name=name, gr_gid=st.st_gid, gr_mem=list(members))
    real_getpwuid, real_getgrgid = endpoint.pwd.getpwuid, endpoint.grp.getgrgid

    def getpwuid(uid):
        if uid != st.st_uid:
            return real_getpwuid(uid)
        if unknown:
            raise KeyError(uid)
        return owner_entry

    def getgrgid(gid):
        return group_entry if gid == st.st_gid else real_getgrgid(gid)

    with mock.patch.object(endpoint.pwd, "getpwuid", getpwuid), \
            mock.patch.object(endpoint.grp, "getgrgid", getgrgid), \
            mock.patch.object(endpoint.pwd, "getpwall", lambda: [owner_entry, other_entry]):
        yield



class EndpointFileTests(unittest.TestCase):
    def test_default_run_dir_is_private_and_ignored_by_git(self):
        with TempDir() as tmp:
            folder = endpoint.default_endpoint_file(tmp).parent
            endpoint.protect_dir(folder, managed=True)
            self.assertEqual((folder / ".gitignore").read_text(encoding="utf-8").splitlines()[-1], "*")
            if POSIX:
                self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700)
            path = folder / "viewer.json"
            endpoint.publish(path, {"schema": endpoint.DESCRIPTOR_SCHEMA, "schema_version": 1, "secret": "s"})
            if shutil.which("git"):
                # Windows can drop an empty Git config value from the native environment after patch.dict
                # restores os.environ. Pass the complete Python mapping to all three commands.
                env = None if POSIX else os.environ.copy()
                subprocess.run(["git", "init", "-q", str(tmp)], check=True, capture_output=True, env=env)
                ignored = subprocess.run(["git", "-C", str(tmp), "check-ignore", "-q",
                                          ".os-optics/run/viewer.json"], capture_output=True, env=env)
                self.assertEqual(ignored.returncode, 0)
                status = subprocess.run(["git", "-C", str(tmp), "status", "--porcelain", "--untracked-files=all"],
                                        capture_output=True, text=True, check=True, env=env).stdout
                self.assertNotIn("run/", status)

    @requires_posix
    def test_loose_default_dir_is_tightened_and_other_dirs_must_already_be_private(self):
        with TempDir() as tmp:
            folder = tmp / ".os-optics" / "run"
            folder.mkdir(parents=True)
            os.chmod(folder, 0o755)
            endpoint.protect_dir(folder, managed=True)
            self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700)
            custom = tmp / "custom"
            custom.mkdir()
            os.chmod(custom, 0o755)
            with self.assertRaises(SnapshotError) as caught:
                endpoint.protect_dir(custom, managed=False)
            self.assertEqual(caught.exception.code, "EMBED_ENDPOINT_UNPROTECTED")
            self.assertFalse((custom / ".gitignore").exists())
            fresh = tmp / "fresh" / "dir"
            endpoint.protect_dir(fresh, managed=False)  # created here, so ours to protect
            self.assertEqual(stat.S_IMODE(os.stat(fresh).st_mode), 0o700)

    @requires_posix
    def test_symlinked_or_replaceable_dirs_fail_closed(self):
        with TempDir() as tmp:
            real = tmp / "real"
            real.mkdir(mode=0o700)
            link = tmp / "link"
            link.symlink_to(real, target_is_directory=True)
            with self.assertRaises(SnapshotError) as caught:
                endpoint.protect_dir(link, managed=True)
            self.assertEqual(caught.exception.code, "EMBED_ENDPOINT_UNPROTECTED")
            shared = tmp / "shared"
            shared.mkdir()
            os.chmod(shared, 0o777)  # writable by everyone, not sticky: run/ could be replaced
            with self.assertRaises(SnapshotError):
                endpoint.protect_dir(shared / "run", managed=True)
            os.chmod(shared, 0o1777)  # sticky (like /tmp): another user cannot rename our directory
            endpoint.protect_dir(shared / "run2", managed=True)

    @requires_posix
    def test_every_ancestor_up_to_the_root_must_not_be_replaceable(self):
        with TempDir() as tmp:
            open_dir = tmp / "open"
            open_dir.mkdir()
            os.chmod(open_dir, 0o777)  # writable by everyone, not sticky, two levels up
            deep = open_dir / "deep"
            deep.mkdir(mode=0o755)
            os.chmod(deep, 0o755)
            with self.assertRaises(SnapshotError) as caught:
                endpoint.protect_dir(deep / ".os-optics" / "run", managed=True)
            self.assertEqual(caught.exception.code, "EMBED_ENDPOINT_UNPROTECTED")
            self.assertIn(open_dir.as_posix(), str(caught.exception))
            os.chmod(open_dir, 0o775)  # writable by a group shared with another user: also refused
            with _group_lookup(open_dir, members=("someone-else",)), self.assertRaises(SnapshotError) as caught:
                endpoint.protect_dir(deep / ".os-optics" / "run", managed=True)
            self.assertIn("private group", str(caught.exception))
            os.chmod(open_dir, 0o1777)  # sticky, like /tmp: accepted
            endpoint.protect_dir(deep / ".os-optics" / "run", managed=True)
            # an ancestor reached through a symbolic link is checked where it resolves to as well
            os.chmod(open_dir, 0o777)
            safe = tmp / "safe"
            safe.mkdir(mode=0o755)
            os.chmod(safe, 0o755)
            (safe / "via").symlink_to(deep, target_is_directory=True)
            with self.assertRaises(SnapshotError):
                endpoint.protect_dir(safe / "via" / "run3", managed=True)

    @requires_posix
    def test_a_group_writable_ancestor_is_accepted_only_for_its_owners_private_group(self):
        """Debian/Ubuntu's default ``umask 002`` with user private groups makes ordinary folders group-writable;
        like Debian's ssh StrictModes, that is accepted when no one but the owner is in the group."""
        with TempDir() as tmp:
            workspace = tmp / "ws"
            workspace.mkdir()
            os.chmod(workspace, 0o775)
            run = workspace / ".os-optics" / "run"
            with _group_lookup(workspace):  # the owner's private group
                endpoint.protect_dir(run, managed=True)
            self.assertEqual(stat.S_IMODE(os.stat(run).st_mode), 0o700)  # the run directory itself stays 0700
            endpoint.publish(run / "viewer.json", {"schema": endpoint.DESCRIPTOR_SCHEMA, "secret": "s"})
            self.assertEqual(stat.S_IMODE(os.stat(run / "viewer.json").st_mode), 0o600)
            for refused in ({"members": ("someone-else",)},  # a supplementary member besides the owner
                            {"members": ("owner", "someone-else")},
                            {"other_primary": True},  # another user's primary group
                            {"name": "staff"},  # a group named for no one
                            {"members": (), "owner_primary": False},  # no member at all
                            # named for the owner and listing only the owner, but not the owner's primary group: with
                            # SSSD/LDAP that do not enumerate, other users of it may be invisible
                            {"owner_primary": False},
                            {"unknown": True}):  # an owner or group the system cannot name
                with self.subTest(**refused), _group_lookup(workspace, **refused):
                    with self.assertRaises(SnapshotError) as caught:
                        endpoint.protect_dir(run, managed=True)
                    self.assertEqual(caught.exception.code, "EMBED_ENDPOINT_UNPROTECTED")
            os.chmod(workspace, 0o777)  # writable by everyone, not sticky: refused even with a private group
            with _group_lookup(workspace), self.assertRaises(SnapshotError) as caught:
                endpoint.protect_dir(run, managed=True)
            self.assertIn("writable by other users", str(caught.exception))
            os.chmod(workspace, 0o1777)  # sticky: accepted whatever the group
            at = os.stat(workspace)
            # (the folders above are not what is tested: the temporary directory may itself be group-writable)
            with mock.patch.object(endpoint, "_is_private_group", lambda st: not os.path.samestat(st, at)):
                endpoint.protect_dir(run, managed=True)

    @requires_posix
    def test_a_real_user_private_group_is_recognized(self):
        """Without mocks: this user's own private group (``ubuntu:ubuntu``, ``root:root``) is private when the system
        has one, so a workspace made under ``umask 002`` works."""
        import grp
        import pwd
        with TempDir() as tmp:
            workspace = tmp / "ws"
            workspace.mkdir()
            os.chmod(workspace, 0o775)
            st = os.stat(workspace)
            owner = pwd.getpwuid(st.st_uid).pw_name
            group = grp.getgrgid(st.st_gid)
            private = group.gr_name == owner and set(group.gr_mem) <= {owner} and \
                pwd.getpwuid(st.st_uid).pw_gid == st.st_gid and all(
                entry.pw_uid == st.st_uid for entry in pwd.getpwall() if entry.pw_gid == st.st_gid)
            if not private:
                self.skipTest(f"{owner}'s group {group.gr_name} is not a user private group here")
            self.assertTrue(endpoint._is_private_group(st))
            endpoint.protect_dir(workspace / ".os-optics" / "run", managed=True)

    @requires_posix
    def test_files_are_written_read_and_locked_only_in_a_still_private_directory(self):
        with TempDir() as tmp:
            folder = tmp / ".os-optics" / "run"
            endpoint.protect_dir(folder, managed=True)
            path = folder / "viewer.json"
            endpoint.publish(path, {"schema": endpoint.DESCRIPTOR_SCHEMA, "schema_version": 1})
            os.chmod(folder, 0o755)  # loosened after the check
            with self.assertRaises(SnapshotError) as caught:
                endpoint.publish(path, {"schema": endpoint.DESCRIPTOR_SCHEMA, "schema_version": 1})
            self.assertEqual(caught.exception.code, "EMBED_ENDPOINT_UNPROTECTED")
            self.assertIsNone(endpoint.read_descriptor(path))
            with self.assertRaises(SnapshotError), endpoint.locked(path, wait_s=0.1):
                pass
            self.assertEqual(sorted(p.name for p in folder.iterdir()), [".gitignore", "viewer.json"])

    def test_a_workspace_path_that_is_not_utf8_still_round_trips_and_proves(self):
        workspace = "/ws/caf\udce9"  # a Linux path byte 0xe9 as Python sees it (surrogate escape)
        config = _config(workspace=workspace)
        nonce = _nonce()
        proof = embed_auth.compute_health_proof(config.secret, nonce, config.instance_id, "http://127.0.0.1:9",
                                                workspace, 42)
        expected = hashlib.sha256(os.fsencode(workspace)).hexdigest()
        self.assertEqual(embed_auth.workspace_digest(workspace), expected)
        with TempDir() as tmp:
            folder = tmp / ".os-optics" / "run"
            endpoint.protect_dir(folder, managed=True)
            descriptor = endpoint.build_descriptor(port=9, config=config, tree_root=workspace, channel=None,
                                                   started_at=endpoint.utc_now())
            endpoint.publish(folder / "viewer.json", descriptor)
            self.assertTrue((folder / "viewer.json").read_bytes().isascii())
            back = endpoint.read_descriptor(folder / "viewer.json")
        self.assertEqual(back["workspace"], workspace)
        answer = {"v": 1, "nonce": nonce, "instance_id": config.instance_id, "proof": proof}
        self.assertTrue(embed_auth.verify_health(dict(back, pid=42), nonce, answer))

    def test_publish_is_atomic_owner_only_and_leaves_no_temporary_file(self):
        with TempDir() as tmp:
            folder = tmp / ".os-optics" / "run"
            endpoint.protect_dir(folder, managed=True)
            path = folder / "viewer.json"
            first = {"schema": endpoint.DESCRIPTOR_SCHEMA, "schema_version": 1, "instance_id": "a", "secret": "x"}
            endpoint.publish(path, first)
            first_bytes = path.read_bytes()
            # POSIX: keep the first file open, so its inode stays allocated and its number cannot be handed to a later
            # file (ext4 reuses a freed inode number at once: comparing bare st_ino numbers was flaky)
            original = os.open(path, os.O_RDONLY) if POSIX else None
            if original is not None:
                self.addCleanup(os.close, original)
            second = dict(first, instance_id="b")
            stop = threading.Event()
            seen: list[str | None] = []

            def reader():
                while not stop.is_set():
                    doc = endpoint.read_descriptor(path)
                    seen.append(doc and doc["instance_id"])

            thread = threading.Thread(target=reader)
            thread.start()
            try:
                for i in range(50):
                    endpoint.publish(path, second if i % 2 else first)
                endpoint.publish(path, second)
            finally:
                stop.set()
                thread.join()
            self.assertEqual(endpoint.read_descriptor(path)["instance_id"], "b")
            self.assertTrue(seen and set(seen) <= {"a", "b"}, set(seen))  # never a partial or missing file
            if original is not None:
                # replaced, never rewritten in place: the first file is unlinked and still holds its own bytes
                self.assertNotEqual(os.stat(path).st_ino, os.fstat(original).st_ino)
                self.assertEqual(os.fstat(original).st_nlink, 0)
                self.assertEqual(os.pread(original, 65536, 0), first_bytes)
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(sorted(p.name for p in folder.iterdir()), [".gitignore", "viewer.json"])

    @requires_posix
    def test_publish_is_owner_only_under_a_permissive_umask(self):
        with TempDir() as tmp:
            old = os.umask(0)
            try:
                folder = tmp / ".os-optics" / "run"
                endpoint.protect_dir(folder, managed=True)
                endpoint.publish(folder / "viewer.json", {"schema": endpoint.DESCRIPTOR_SCHEMA})
            finally:
                os.umask(old)
            self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(folder / "viewer.json").st_mode), 0o600)

    @requires_posix
    def test_readers_refuse_shared_or_linked_descriptors(self):
        with TempDir() as tmp:
            folder = tmp / ".os-optics" / "run"
            endpoint.protect_dir(folder, managed=True)
            path = folder / "viewer.json"
            endpoint.publish(path, {"schema": endpoint.DESCRIPTOR_SCHEMA, "schema_version": 1})
            self.assertIsNotNone(endpoint.read_descriptor(path))
            os.chmod(path, 0o644)
            self.assertIsNone(endpoint.read_descriptor(path))
            os.chmod(path, 0o600)
            link = folder / "link.json"
            link.symlink_to(path)
            self.assertIsNone(endpoint.read_descriptor(link))
            path.write_text("{not json", encoding="utf-8")
            self.assertIsNone(endpoint.read_descriptor(path))

    def test_the_start_lock_serializes_and_retract_keeps_a_later_instance(self):
        with TempDir() as tmp:
            folder = tmp / ".os-optics" / "run"
            endpoint.protect_dir(folder, managed=True)
            path = folder / "viewer.json"
            code = ("import sys, time; sys.path[:0] = sys.argv[2:4]\n"
                    "from os_optics_kit.viewer import endpoint\n"
                    "with endpoint.locked(__import__('pathlib').Path(sys.argv[1])):\n"
                    "    print('locked', flush=True); time.sleep(30)\n")
            python, env = _child_python()
            holder = subprocess.Popen([python, "-c", code, str(path), str(ROOT / "tools"), str(ROOT)],
                                      env=env, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(holder.stdout.readline().strip(), "locked")
                with self.assertRaises(SnapshotError) as caught, endpoint.locked(path, wait_s=0.3):
                    pass
                self.assertEqual(caught.exception.code, "EMBED_ENDPOINT_BUSY")
                endpoint.publish(path, {"schema": endpoint.DESCRIPTOR_SCHEMA, "schema_version": 1,
                                        "instance_id": "mine"})
                self.assertFalse(endpoint.retract(path, "mine", wait_s=0.3))  # lock busy: left alone
            finally:
                holder.kill()
                holder.wait()
                holder.stdout.close()
            self.assertFalse(endpoint.retract(path, "someone-else"))
            self.assertTrue(path.exists())
            self.assertTrue(endpoint.retract(path, "mine"))
            self.assertFalse(path.exists())


# --------------------------------------------------------------------------------------------- server (no engine)

class EmbeddedServerTests(unittest.TestCase):
    def _server(self, config: embed.EmbedConfig | None, **options) -> LocalViewerServer:
        server = LocalViewerServer(_FakeSession(), host="127.0.0.1", port=0, embed=config, **options)  # type: ignore[arg-type]
        self.addCleanup(server.close)
        return server

    def test_embedded_listener_is_ipv4_loopback_and_frames_for_the_parents_only(self):
        config = _config()
        server = self._server(config)
        self.assertEqual(server._httpd.socket.family, socket.AF_INET)
        self.assertEqual(config.parent_origins, embed.DEFAULT_PARENT_ORIGINS)
        self.assertEqual(server._httpd.socket.getsockname()[:2], ("127.0.0.1", server.port))
        self.assertEqual(server.url, f"http://127.0.0.1:{server.port}/")
        self.assertEqual(server._httpd.instance_id, config.instance_id)
        status, headers, _ = _get(server.port, "/assets/live.css")
        self.assertEqual(status, 200)
        self.assertNotIn("x-frame-options", headers)
        self.assertTrue(headers["content-security-policy"].endswith(
            "frame-ancestors 'self' " + " ".join(embed.DEFAULT_PARENT_ORIGINS)), headers["content-security-policy"])
        self.assertNotIn("[::1]", headers["content-security-policy"])
        status, headers, body = _get(server.port, "/assets/embed-bridge.js")
        self.assertEqual((status, headers["content-type"]), (200, "text/javascript; charset=utf-8"))
        self.assertIn(b"os-optics.auth.proof", body)
        status, headers, _ = _get(server.port, "/api/embed/nope")
        self.assertEqual(status, 404)
        self.assertNotIn("x-frame-options", headers)

    def test_embedded_pages_can_be_probed_cross_origin_but_data_and_assets_stay_same_origin(self):
        # The workbench checks the Viewer is alive with a no-cors fetch of its URL from the workbench origin;
        # Cross-Origin-Resource-Policy: same-origin made Chromium refuse it, so the real Viewer never showed.
        server = self._server(_config())
        status, headers, body = _get(server.port, "/")
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-type"].startswith("text/html"), headers["content-type"])
        self.assertIn(b"embed-bridge.js", body)
        self.assertEqual(headers["cross-origin-resource-policy"], "cross-origin")
        self.assertTrue(headers["content-security-policy"].endswith(
            "frame-ancestors 'self' " + " ".join(embed.DEFAULT_PARENT_ORIGINS)))
        self.assertEqual(_head(server.port, "/")["cross-origin-resource-policy"], "cross-origin")
        for path in ("/assets/live.css", "/assets/embed-bridge.js", "/assets/live.html", "/api/embed/nope"):
            with self.subTest(path=path):
                self.assertEqual(_get(server.port, path)[1]["cross-origin-resource-policy"], "same-origin")
        ordinary = self._server(None)
        status, headers, _ = _get(ordinary.port, "/")
        self.assertEqual((status, headers["cross-origin-resource-policy"]), (200, "same-origin"))
        self.assertEqual(embed.page_headers(server_module.COMMON_SECURITY_HEADERS, None),
                         server_module.COMMON_SECURITY_HEADERS)

    def test_ordinary_mode_keeps_its_frame_policy_and_has_no_embed_routes(self):
        server = self._server(None)
        status, headers, _ = _get(server.port, "/assets/live.css")
        self.assertEqual(status, 200)
        self.assertEqual(headers["x-frame-options"], "SAMEORIGIN")
        self.assertEqual(headers["content-security-policy"], server_module.APP_CSP)
        self.assertEqual(_get(server.port, "/api/embed/config")[0], 404)
        self.assertEqual(_get(server.port, f"/api/embed/proof?nonce={_nonce()}&instance_id=x")[0], 404)
        self.assertNotIn(b"embed-bridge", embed.page_bytes(server_module._kit_asset_bytes("index.html"), None))

    def test_the_live_page_serves_its_inspect_overlay_as_its_own_files(self):
        """Inspect inside the Live page (live-inspect.js, live-inspect.css) is served from the Viewer's own origin
        under the page's CSP (scripts and styles 'self' only, nothing inline; frames 'self' only), and the Live page
        loads it before its main script, so every link the page draws can use it."""
        server = self._server(_config())
        for name, kind in (("live-inspect.js", "text/javascript"), ("live-inspect.css", "text/css")):
            with self.subTest(name=name):
                status, headers, body = _get(server.port, "/assets/" + name)
                self.assertEqual((status, headers["content-type"].split(";")[0]), (200, kind))
                self.assertTrue(body)
                # the page's policy, read as directives: scripts, styles and frames from this origin only, no inline
                # exception anywhere
                csp = {}
                for directive in headers["content-security-policy"].split(";"):
                    words = directive.split()
                    if words:
                        csp[words[0]] = set(words[1:])
                for name_ in ("script-src", "style-src", "frame-src"):
                    self.assertEqual(csp.get(name_), {"'self'"}, (name_, csp))
                self.assertFalse(any("unsafe" in source for sources in csp.values() for source in sources), csp)
        # the Live page loads it before the scripts that draw Inspect links (the trees, the page itself)
        live = server_module._kit_asset_bytes("live.html").decode("utf-8")
        scripts = re.findall(r'<script src="/assets/([^"]+)"></script>', live)
        self.assertIn("live-inspect.js", scripts)
        for user in ("live-panels.js", "live-tree.js", "live.js"):
            with self.subTest(user=user):
                self.assertLess(scripts.index("live-inspect.js"), scripts.index(user))

    def test_pages_carry_the_bridge_first_only_in_embedded_mode(self):
        for name in ("index.html", "live.html"):
            html = embed.page_bytes(server_module._kit_asset_bytes(name), _config())
            with self.subTest(name=name):
                head = html[:html.index(b"</head>")]
                self.assertIn(b'<script src="/assets/embed-bridge.js"></script>', head)
                self.assertLess(html.index(b"embed-bridge.js"), html.index(b"<body"))

    def test_proof_route_matches_the_reference_verifier_and_refuses_misuse(self):
        config = _config()
        server = self._server(config)
        origin = f"http://127.0.0.1:{server.port}"
        descriptor = endpoint.build_descriptor(port=server.port, config=config, tree_root=None, channel=None,
                                               started_at=endpoint.utc_now())
        nonce = _nonce()
        status, _, body = _get(server.port, f"/api/embed/proof?nonce={nonce}&instance_id={config.instance_id}",
                               {"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(status, 200)
        answer = json.loads(body)
        self.assertEqual((answer["v"], answer["nonce"], answer["instance_id"]), (1, nonce, config.instance_id))
        self.assertTrue(embed_auth.verify_descriptor_proof(descriptor, nonce, origin, answer["proof"]))
        self.assertFalse(embed_auth.verify_descriptor_proof(descriptor, _nonce(), origin, answer["proof"]))
        stale = dict(descriptor, secret=embed_auth.b64u_encode(secrets.token_bytes(32)))
        self.assertFalse(embed_auth.verify_descriptor_proof(stale, nonce, origin, answer["proof"]))
        refusals = {
            f"/api/embed/proof?nonce={nonce}&instance_id={'0' * 32}": (409, "EMBED_INSTANCE_MISMATCH", {}),
            f"/api/embed/proof?nonce=short&instance_id={config.instance_id}": (400, "EMBED_NONCE_INVALID", {}),
            f"/api/embed/proof?instance_id={config.instance_id}": (400, "EMBED_NONCE_INVALID", {}),
            f"/api/embed/proof?nonce={nonce}&instance_id={config.instance_id}": (
                403, "EMBED_FORBIDDEN", {"Sec-Fetch-Site": "cross-site"}),
            f"/api/embed/health?nonce={nonce}": (403, "EMBED_FORBIDDEN", {"Sec-Fetch-Site": "same-site"}),
        }
        for path, (code, error, headers) in refusals.items():
            with self.subTest(path=path, headers=headers):
                status, _, body = _get(server.port, path, headers)
                self.assertEqual((status, json.loads(body)["error"]["code"]), (code, error))
        status, _, body = _get(server.port, f"/api/embed/health?nonce={nonce}")
        health = json.loads(body)
        # the public health answer holds the MAC and what the caller supplied or knows, never the workspace or pid
        self.assertEqual(sorted(health), ["instance_id", "nonce", "proof", "v"])
        self.assertTrue(embed_auth.verify_health(dict(descriptor, workspace="/ws"), nonce, health))
        for wrong in (dict(descriptor, workspace="/other"), dict(descriptor, pid=os.getpid() + 1),
                      dict(descriptor, origin=f"http://127.0.0.1:{server.port + 1}")):
            self.assertFalse(embed_auth.verify_health(wrong, nonce, health))
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
        conn.request("POST", f"/api/embed/proof?nonce={nonce}&instance_id={config.instance_id}", body=b"")
        self.assertEqual(conn.getresponse().status, 405)
        conn.close()

    def test_no_public_response_holds_the_secret(self):
        config = _config()
        server = self._server(config)
        secret_texts = (embed_auth.b64u_encode(config.secret).encode(), config.secret.hex().encode(), config.secret)
        nonce = _nonce()
        for path in ("/api/embed/config", f"/api/embed/proof?nonce={nonce}&instance_id={config.instance_id}",
                     f"/api/embed/health?nonce={nonce}", "/assets/embed-bridge.js", "/api/embed/proof",
                     "/does-not-exist"):
            status, headers, body = _get(server.port, path)
            blob = body + json.dumps(headers).encode()
            with self.subTest(path=path):
                for text in secret_texts:
                    self.assertNotIn(text, blob)

    def test_an_embedded_viewer_answers_only_its_canonical_host(self):
        server = self._server(_config())
        port = server.port
        self.assertEqual(_get(port, "/api/embed/config", {"Host": f"127.0.0.1:{port}"})[0], 200)
        for host in (f"localhost:{port}", f"[::1]:{port}", "127.0.0.1", "localhost", f"127.0.0.1:{port + 1}",
                     f"evil.example:{port}"):
            with self.subTest(host=host):
                status, _, body = _get(port, "/api/embed/config", {"Host": host})
                self.assertEqual((status, json.loads(body)["error"]["code"]), (403, "FORBIDDEN_HOST"))
        ordinary = self._server(None)
        self.assertEqual(_get(ordinary.port, "/assets/live.css", {"Host": f"localhost:{ordinary.port}"})[0], 200)

    def test_a_restart_on_the_same_port_answers_only_for_the_new_instance(self):
        old_config = _config()
        old = LocalViewerServer(_FakeSession(), host="127.0.0.1", port=0, embed=old_config)  # type: ignore[arg-type]
        port = old.port
        old_descriptor = endpoint.build_descriptor(port=port, config=old_config, tree_root=None, channel=None,
                                                   started_at=endpoint.utc_now())
        self.assertTrue(endpoint.probe(old_descriptor))
        old.close()
        self.assertFalse(endpoint.probe(old_descriptor))  # nobody listens
        new_config = _config()
        new = self._server_on(port, new_config)
        new_descriptor = endpoint.build_descriptor(port=new.port, config=new_config, tree_root=None, channel=None,
                                                   started_at=endpoint.utc_now())
        self.assertFalse(endpoint.probe(old_descriptor))  # the port is reused, the old secret proves nothing
        self.assertTrue(endpoint.probe(new_descriptor))
        nonce = _nonce()
        self.assertEqual(_get(port, f"/api/embed/proof?nonce={nonce}&instance_id={old_config.instance_id}")[0], 409)
        _, _, body = _get(port, f"/api/embed/proof?nonce={nonce}&instance_id={new_config.instance_id}")
        proof = json.loads(body)["proof"]
        self.assertFalse(embed_auth.verify_descriptor_proof(old_descriptor, nonce, old_descriptor["origin"], proof))
        self.assertTrue(embed_auth.verify_descriptor_proof(new_descriptor, nonce, new_descriptor["origin"], proof))

    def _server_on(self, port: int, config: embed.EmbedConfig) -> LocalViewerServer:
        for _ in range(50):  # the closed listener's port may take a moment to be free again
            try:
                server = LocalViewerServer(_FakeSession(), host="127.0.0.1", port=port, embed=config)  # type: ignore[arg-type]
            except SnapshotError:
                threading.Event().wait(0.1)
                continue
            self.addCleanup(server.close)
            return server
        self.skipTest(f"port {port} was not free again")

    def test_probe_never_follows_a_redirect(self):
        """probe() reads the literal published address only: a 3xx is a failed probe even when its target would
        answer with a valid health proof."""
        config = _config()
        answers: dict[str, int] = {}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                path, _, query = self.path.partition("?")
                nonce = query.partition("nonce=")[2]
                port = self.server.server_address[1]
                if path == "/api/embed/health" and mode["status"] != 200:
                    answers["redirected"] = answers.get("redirected", 0) + 1
                    self.send_response(mode["status"])
                    self.send_header("Location", f"/good?nonce={nonce}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                answers[path] = answers.get(path, 0) + 1
                proof = embed_auth.compute_health_proof(config.secret, nonce, config.instance_id,
                                                        f"http://127.0.0.1:{port}", config.workspace, os.getpid())
                body = json.dumps({"v": 1, "nonce": nonce, "instance_id": config.instance_id,
                                   "proof": proof}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        mode = {"status": 200}
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        descriptor = endpoint.build_descriptor(port=httpd.server_address[1], config=config, tree_root=None,
                                               channel=None, started_at=endpoint.utc_now())
        self.assertTrue(endpoint.probe(descriptor))  # the control: a direct valid answer
        for status in (301, 302, 303, 307, 308):
            mode["status"] = status
            with self.subTest(status=status):
                self.assertFalse(endpoint.probe(descriptor))
        self.assertEqual(answers.get("/good", 0), 0)  # the redirect target was never asked
        self.assertEqual(answers["redirected"], 5)

    def test_incompatible_hosts_and_a_failed_ipv4_bind_are_refused(self):
        for host in ("localhost", "::1", "0.0.0.0"):
            with self.subTest(host=host), self.assertRaises(SnapshotError) as caught:
                LocalViewerServer(_FakeSession(), host=host, port=0, embed=_config())  # type: ignore[arg-type]
            self.assertEqual(caught.exception.code, "EMBED_HOST_INCOMPATIBLE")
        unavailable = OSError(errno.EADDRNOTAVAIL, "Cannot assign requested address")
        with mock.patch.object(server_module._ViewerHTTPServer, "server_bind", side_effect=unavailable) as bind, \
                self.assertRaises(SnapshotError) as caught:
            LocalViewerServer(_FakeSession(), host="127.0.0.1", port=0, embed=_config())  # type: ignore[arg-type]
        self.assertEqual(caught.exception.code, "EMBED_BIND_FAILED")
        self.assertEqual(bind.call_count, 1)  # never retried with another address
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen(1)
            with self.assertRaises(SnapshotError) as caught:
                LocalViewerServer(_FakeSession(), host="127.0.0.1", port=taken.getsockname()[1],  # type: ignore[arg-type]
                                  embed=_config())
            self.assertEqual(caught.exception.code, "EMBED_BIND_FAILED")


# --------------------------------------------------------------------------------------------- reuse (no engine)

class ReuseTests(unittest.TestCase):
    INPUT = {"kind": "project", "path": "/ws/p.json", "project": "/ws/p.json", "run": None, "configuration": None,
             "live": False, "evaluate": False}

    def _descriptor(self, **changes) -> dict:
        config = _config()
        doc = endpoint.build_descriptor(port=9, config=config, tree_root=None, channel=None,
                                        started_at=endpoint.utc_now(), input_spec=dict(self.INPUT))
        return {**doc, **changes}

    def test_reuse_needs_the_same_resolved_input(self):
        doc = self._descriptor()
        args = {"workspace": "/ws", "parent_origins": embed.DEFAULT_PARENT_ORIGINS, "channel": None}
        with mock.patch.object(endpoint, "probe", return_value=True) as probe:
            self.assertTrue(endpoint.reusable(doc, input_spec=dict(self.INPUT), **args))
            self.assertEqual(probe.call_count, 1)
            for key, value in (("path", "/ws/q.json"), ("project", "/ws/other.json"), ("run", "/ws/runs/r"),
                               ("configuration", "cfg-2"), ("live", True), ("evaluate", True), ("kind", "run")):
                with self.subTest(key=key):
                    self.assertFalse(endpoint.reusable(doc, input_spec={**self.INPUT, key: value}, **args))
            self.assertFalse(endpoint.reusable(doc, input_spec=None, **args))
            self.assertFalse(endpoint.reusable(self._descriptor(input=None), input_spec=dict(self.INPUT), **args))
            self.assertEqual(probe.call_count, 1)  # a different input is never probed

    def test_reuse_needs_the_same_design_tree(self):
        """A --tree start never reuses a tree-less Viewer, nor the reverse, nor one serving another tree."""
        args = {"workspace": "/ws", "parent_origins": embed.DEFAULT_PARENT_ORIGINS, "channel": None,
                "input_spec": dict(self.INPUT)}
        plain, treed = self._descriptor(), self._descriptor(tree_root="/ws")
        with mock.patch.object(endpoint, "probe", return_value=True):
            self.assertTrue(endpoint.reusable(plain, **args))
            self.assertTrue(endpoint.reusable(plain, tree_root=None, **args))
            self.assertFalse(endpoint.reusable(plain, tree_root="/ws", **args))
            self.assertTrue(endpoint.reusable(treed, tree_root="/ws", **args))
            self.assertFalse(endpoint.reusable(treed, tree_root=None, **args))
            self.assertFalse(endpoint.reusable(treed, tree_root="/other", **args))

    def test_the_launch_workspace_is_the_tree_workspace_when_given(self):
        """--tree: the workspace, the default descriptor and tree_root are the resolved tree workspace; without it the
        workspace follows PATH and tree_root is null; an explicit --endpoint-file is kept either way."""
        with TempDir() as tmp:
            tree_ws = tmp / "tree-ws"
            (tree_ws / ".os-optics").mkdir(parents=True)
            (tree_ws / ".os-optics" / "VERSION").write_text("1\n", encoding="utf-8")
            plain = tmp / "plain"
            plain.mkdir()
            (plain / "p.json").write_text("{}", encoding="utf-8")

            def launch(**changes):
                fields = {"embed": True, "parent_origin": None, "endpoint_file": None, "ensure": True, "host": None,
                          "once": False, "path": plain / "p.json"}
                args = SimpleNamespace(**{**fields, **changes})
                return endpoint.EmbeddedLaunch.from_args(args)

            bare = launch()
            bare.resolve(plain / "p.json", None)
            self.assertEqual((bare.workspace, bare.tree_root), (plain.resolve(), None))
            self.assertEqual(bare.endpoint_file, plain.resolve() / ".os-optics" / "run" / "viewer.json")
            self.assertTrue(bare.managed)
            treed = launch()
            treed.resolve(plain / "p.json", tree_ws)
            self.assertEqual((treed.workspace, treed.tree_root), (tree_ws.resolve(), tree_ws.resolve()))
            self.assertEqual(treed.endpoint_file, tree_ws.resolve() / ".os-optics" / "run" / "viewer.json")
            self.assertTrue(treed.managed)
            explicit = launch(endpoint_file=tmp / "elsewhere" / "v.json")
            explicit.resolve(plain / "p.json", tree_ws)
            self.assertEqual(explicit.endpoint_file, Path(os.path.abspath(tmp / "elsewhere" / "v.json")))
            self.assertFalse(explicit.managed)
            self.assertEqual(explicit.tree_root, tree_ws.resolve())
            with self.assertRaises(RuntimeError):  # locked() needs a resolved workspace
                with launch().locked(channel=None):
                    pass
            self.assertIsNone(bare.wildcard_warning())
            wild = launch(parent_origin=["http://127.0.0.1:*", "http://localhost:5173"]).wildcard_warning()
            self.assertEqual((wild["code"], wild["parent_origins"]), ("EMBED_PARENT_ORIGIN_WILDCARD",
                                                                      ["http://127.0.0.1:*"]))
            self.assertIn("another OS user", wild["message"])

    def test_input_record_holds_the_resolved_spec(self):
        from os_optics_kit.viewer.snapshot import TargetSpec

        spec = TargetSpec(kind="run", input_path=Path("/ws/runs/r"), project_path=Path("/ws/p.json"),
                          run_dir=Path("/ws/runs/r"), configuration_id="cfg")
        self.assertEqual(endpoint.input_record(spec, live=True), {
            "kind": "run", "path": os.fspath(Path("/ws/runs/r")), "project": os.fspath(Path("/ws/p.json")),
            "run": os.fspath(Path("/ws/runs/r")), "configuration": "cfg", "live": True, "evaluate": False})

    def test_the_workspace_follows_path_not_the_current_directory(self):
        with TempDir() as tmp:
            ws = tmp / "ws"
            (ws / ".os-optics").mkdir(parents=True)
            (ws / ".os-optics" / "VERSION").write_text("1\n", encoding="utf-8")
            (ws / "sub").mkdir()
            (ws / "sub" / "p.json").write_text("{}", encoding="utf-8")
            (ws / "runs" / "r").mkdir(parents=True)
            plain = tmp / "plain"
            (plain / "runs" / "r").mkdir(parents=True)
            (plain / "p.json").write_text("{}", encoding="utf-8")
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                self.assertEqual(endpoint.workspace_of(ws / "sub" / "p.json"), ws)
                self.assertEqual(endpoint.workspace_of(ws / "runs" / "r"), ws)
                self.assertEqual(endpoint.workspace_of(plain / "p.json"), plain)
                self.assertEqual(endpoint.workspace_of(plain / "runs" / "r"), plain / "runs")
                self.assertEqual(endpoint.workspace_of(Path("plain") / "p.json"), plain)
            finally:
                os.chdir(cwd)

    def test_a_dead_descriptor_is_retracted_and_a_live_one_kept(self):
        with TempDir() as tmp:
            folder = tmp / ".os-optics" / "run"
            endpoint.protect_dir(folder, managed=True)
            path = folder / "viewer.json"
            endpoint.publish(path, self._descriptor())
            with mock.patch.object(endpoint, "probe", return_value=True):
                self.assertFalse(endpoint.retract_dead(path))
            self.assertTrue(path.exists())
            with mock.patch.object(endpoint, "probe", return_value=False):
                self.assertTrue(endpoint.retract_dead(path))
            self.assertFalse(path.exists())
            self.assertFalse(endpoint.retract_dead(path))  # nothing there


class StaleDescriptorTests(unittest.TestCase):
    """A closed loopback port takes Windows about 2 s to refuse: a start asks it once, or not at all."""

    def _start(self, connect: BaseException, *, gone: bool = False) -> int:
        """How often an ``--ensure`` start over a stale descriptor tries to connect."""
        with TempDir() as tmp:
            project = tmp / "p.json"
            shutil.copyfile(PROJECT, project)
            launch = endpoint.EmbeddedLaunch.from_args(SimpleNamespace(
                embed=True, parent_origin=None, endpoint_file=None, ensure=True, host=None, once=False))
            assert launch is not None
            launch.resolve(project, None)
            path = launch.endpoint_file
            assert path is not None
            with launch.locked(channel=None):
                stale = endpoint.build_descriptor(port=9, config=_config(str(launch.workspace)), tree_root=None,
                                                  channel=None, started_at=endpoint.utc_now())
                endpoint.publish(path, stale)
                server = LocalViewerServer(_FakeSession(), host="127.0.0.1", port=0,  # type: ignore[arg-type]
                                           embed=launch.config)
                self.addCleanup(server.close)
                with mock.patch.object(http.client.HTTPConnection, "connect", side_effect=connect) as asked, \
                        mock.patch.object(endpoint, "_process_gone", return_value=gone):
                    self.assertIsNone(launch.reusable_record())
                    record = launch.publish(server, {})
                self.assertIsNone(record["embed"]["replaced"])
            current = endpoint.read_descriptor(path)
            assert current is not None
            self.assertNotEqual(current["instance_id"], stale["instance_id"])
            return asked.call_count

    def test_a_port_that_refuses_is_asked_once_in_a_start(self):
        self.assertEqual(self._start(ConnectionRefusedError()), 1)

    def test_a_viewer_that_is_slow_to_answer_is_asked_again(self):
        self.assertEqual(self._start(TimeoutError()), 2)

    def test_the_port_of_a_process_that_ended_is_not_asked(self):
        self.assertEqual(self._start(ConnectionRefusedError(), gone=True), 0)

    def test_only_windows_goes_by_the_process(self):
        from os_optics_kit.study import store

        for platform, alive, gone in (("win32", False, True), ("win32", True, False), ("linux", False, False),
                                      ("darwin", False, False)):
            with self.subTest(platform=platform, alive=alive), \
                    mock.patch.object(endpoint.sys, "platform", platform), \
                    mock.patch.object(store, "_windows_process", return_value=(alive, None)):
                self.assertEqual(endpoint._process_gone(4242), gone)

    def test_a_failed_start_does_not_ask_the_port_again(self):
        refused: set[str] = set()
        config = _config()
        stale = endpoint.build_descriptor(port=9, config=config, tree_root=None, channel=None,
                                          started_at=endpoint.utc_now())
        with TempDir() as tmp:
            path = endpoint.default_endpoint_file(tmp)
            endpoint.protect_dir(path.parent, managed=True)
            endpoint.publish(path, stale)
            with mock.patch.object(http.client.HTTPConnection, "connect", side_effect=ConnectionRefusedError()) as asked:
                self.assertFalse(endpoint.probe(stale, refused=refused))
                self.assertTrue(endpoint.retract_dead(path, refused=refused))
            self.assertEqual((asked.call_count, path.exists()), (1, False))


class SystemProgramTextTests(unittest.TestCase):
    def test_words_in_the_console_code_page_are_read_and_never_raise(self):
        said = "拒绝访问".encode("gbk")
        with mock.patch("locale.getencoding", return_value="cp936"):
            self.assertEqual(endpoint._child_text(said + b"\r\n"), "拒绝访问")
        with mock.patch("locale.getencoding", return_value="utf-8"):  # Python's UTF-8 mode on the same system
            self.assertIn("�", endpoint._child_text(said))


class StopSignalTests(unittest.TestCase):
    def test_ctrl_break_stops_the_viewer_where_there_is_one(self):
        from os_optics_kit import viewer_tool

        for names in (("SIGINT", "SIGTERM", "SIGBREAK"), ("SIGINT", "SIGTERM")):
            numbers = {name: 1000 + n for n, name in enumerate(names)}
            handlers = {number: f"before {name}" for name, number in numbers.items()}
            before, stopped = dict(handlers), threading.Event()

            def install(number, handler, handlers=handlers):
                previous, handlers[number] = handlers[number], handler
                return previous

            fake = SimpleNamespace(signal=install, getsignal=handlers.get, **numbers)
            # the signal lands while the Viewer sleeps; it never waits on the event the handler sets (kit#337: a
            # signal while wait() held the event's lock deadlocked the handler on it)
            clock = SimpleNamespace(sleep=lambda _s: handlers[numbers[names[-1]]](0, None))
            with self.subTest(names=names), mock.patch.object(viewer_tool, "signal", fake), \
                    mock.patch.object(viewer_tool, "time", clock), \
                    mock.patch.object(stopped, "wait", side_effect=AssertionError("waited on the stop event")):
                viewer_tool._wait_until_stopped(stopped)
            self.assertTrue(stopped.is_set())
            self.assertEqual(handlers, before)  # restored


# --------------------------------------------------------------------------------------------- CLI

def _view(cwd: Path, *args: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    python, env = _child_python(ENV)
    return subprocess.run([python, "-m", "os_optics_kit", "view", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=timeout)


class EmbedCLIRefusalTests(unittest.TestCase):
    """Refused before the Engine is needed, and before anything is written."""

    def test_incompatible_options_exit_4_with_no_descriptor(self):
        with TempDir() as tmp:
            project = tmp / "p.json"
            shutil.copyfile(PROJECT, project)
            cases = {
                ("--embed", "--host", "localhost"): "EMBED_HOST_INCOMPATIBLE",
                ("--embed", "--host", "::1"): "EMBED_HOST_INCOMPATIBLE",
                ("--embed", "--host", "0.0.0.0"): "EMBED_HOST_INCOMPATIBLE",
                ("--embed", "--parent-origin", "http://[::1]:*"): "EMBED_ORIGIN_INVALID",
                ("--embed", "--parent-origin", "dsh-app://app/path"): "EMBED_ORIGIN_INVALID",
                ("--embed", "--once"): "USAGE",
                ("--ensure",): "USAGE",
                ("--endpoint-file", "x.json"): "USAGE",
                ("--parent-origin", "dsh-app:"): "USAGE",
            }
            for args, code in cases.items():
                with self.subTest(args=args):
                    done = _view(tmp, str(project), "--no-open", *args)
                    self.assertEqual(done.returncode, 4, done.stderr)
                    self.assertEqual(done.stdout, "")
                    error = json.loads(done.stderr)["error"]
                    self.assertEqual(error["code"], code)
                    if code == "EMBED_HOST_INCOMPATIBLE":
                        self.assertIn("127.0.0.1", error["message"])
                    self.assertFalse((tmp / ".os-optics").exists())

    @requires_posix
    def test_an_endpoint_that_cannot_be_kept_private_fails_closed(self):
        with TempDir() as tmp:
            project = tmp / "p.json"
            shutil.copyfile(PROJECT, project)
            shared = tmp / "shared"
            shared.mkdir()
            os.chmod(shared, 0o755)
            done = _view(tmp, str(project), "--no-open", "--embed", "--endpoint-file", str(shared / "viewer.json"))
            self.assertEqual(done.returncode, 4, done.stderr)
            self.assertIn(json.loads(done.stderr)["error"]["code"], ("EMBED_ENDPOINT_UNPROTECTED",
                                                                     "ENGINE_NOT_INSTALLED"))
            self.assertEqual(sorted(p.name for p in shared.iterdir()), [])


# Windows terminate() bypasses the Viewer's finally block. A private pipe lets the child deliver SIGINT to
# its own main thread, even without a shared console. A raw read holds no buffered stream lock at shutdown
# when --ensure reuses an existing viewer and exits on its own.
_WINDOWS_VIEWER = """
import _thread, os, runpy, threading
import os_optics  # Load the Engine's native libraries before blocking on stdin on Windows.
def stop_on_eof():
    os.read(0, 1)
    _thread.interrupt_main()
threading.Thread(target=stop_on_eof, daemon=True).start()
runpy.run_module("os_optics_kit", run_name="__main__", alter_sys=True)
"""


# Windows' Ctrl-Break, played by a signal a POSIX system can send.
_CTRL_BREAK_VIEWER = """
import runpy, signal
signal.SIGBREAK = signal.SIGUSR1
runpy.run_module("os_optics_kit", run_name="__main__", alter_sys=True)
"""


# A Viewer whose main thread is held up for a second after each line it prints, as when another of its threads holds
# the interpreter lock: a host that stops it as soon as it reads the startup line stops it in that second.
_HELD_AFTER_PRINT_VIEWER = """
import runpy, time
from os_optics_kit import _output
_print = _output.print_json
def print_json(*args, **kwargs):
    _print(*args, **kwargs)
    time.sleep(1.0)
_output.print_json = print_json
runpy.run_module("os_optics_kit", run_name="__main__", alter_sys=True)
"""


# A Viewer whose main thread, in any Event.wait, holds the event's lock all the time it waits: a stop signal then
# always lands while that lock is held, as it does now and then on a busy machine (kit#337).
_LOCK_HELD_WAIT_VIEWER = """
import runpy, threading, time
_wait = threading.Event.wait
def wait(self, timeout=None):
    if threading.current_thread() is not threading.main_thread():
        return _wait(self, timeout)
    with self._cond:
        time.sleep(min(timeout if timeout is not None else 0.25, 0.25))
        return self._flag
threading.Event.wait = wait
runpy.run_module("os_optics_kit", run_name="__main__", alter_sys=True)
"""


# A Viewer stopped (SIGTERM) right after it published its descriptor, before its startup line: as by a host that finds
# it by its descriptor (kit#335).
_STOPPED_AFTER_PUBLISH_VIEWER = """
import runpy, signal
from os_optics_kit.viewer import endpoint
_publish = endpoint.EmbeddedLaunch.publish
def publish(self, server, payload):
    record = _publish(self, server, payload)
    signal.raise_signal(signal.SIGTERM)
    return record
endpoint.EmbeddedLaunch.publish = publish
runpy.run_module("os_optics_kit", run_name="__main__", alter_sys=True)
"""


class _Viewer:
    """A ``view`` process in ``cwd`` and its startup record."""

    def __init__(self, cwd: Path, *args: str, path: Path | None = None, embedded: bool = True,
                 code: str | None = None) -> None:
        python, env = _child_python(ENV)
        if code is None and not POSIX:
            code = _WINDOWS_VIEWER
        command = ["-m", "os_optics_kit"] if code is None else ["-c", code]
        options = ["--no-open", "--embed"] if embedded else ["--no-open"]
        self.proc = subprocess.Popen([python, *command, "view", str(path or cwd / "p.json"), *options, *args],
                                     cwd=cwd, env=env, stdin=None if POSIX else subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.record: dict = {}
        self.output: str | None = None

    def ready(self, timeout: float = 90.0) -> dict:
        line: list[str] = []
        reader = threading.Thread(target=lambda: line.append(self.proc.stdout.readline()))
        reader.start()
        reader.join(timeout)
        if not line or not line[0]:
            raise AssertionError(f"viewer did not start: {self.stop()}")
        self.record = json.loads(line[0])
        return self.record

    def stop(self) -> str:
        if self.output is not None:
            return self.output
        if self.proc.stdin is not None:
            self.proc.stdin.close()
        if self.proc.poll() is None:
            if POSIX:
                self.proc.terminate()  # SIGTERM: the viewer's clean stop
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        out = (self.proc.stdout.read() if self.proc.stdout else "") + (self.proc.stderr.read() if self.proc.stderr else "")
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream:
                stream.close()
        self.output = out
        return out


@requires_engine
class EmbedCLITests(unittest.TestCase):
    def setUp(self):
        tmp = TempDir()
        self.ws = tmp.__enter__()
        self.addCleanup(tmp.__exit__, None, None, None)
        shutil.copyfile(PROJECT, self.ws / "p.json")
        self.descriptor_path = self.ws / ".os-optics" / "run" / "viewer.json"
        self.viewers: list[_Viewer] = []
        self.logs: list[str] = []
        self.addCleanup(self._stop_all)

    def _stop_all(self):
        for viewer in self.viewers:
            viewer.stop()

    def _start(self, *args: str, cwd: Path | None = None, path: Path | None = None) -> tuple[_Viewer, dict]:
        viewer = _Viewer(cwd or self.ws, *args, path=path)
        self.viewers.append(viewer)
        return viewer, viewer.ready()

    def _descriptor(self) -> dict:
        doc = endpoint.read_descriptor(self.descriptor_path)
        self.assertIsNotNone(doc)
        return doc

    def _proof(self, port: int, instance_id: str) -> tuple[str, str]:
        nonce = _nonce()
        status, _, body = _get(port, f"/api/embed/proof?nonce={nonce}&instance_id={instance_id}")
        self.assertEqual(status, 200, body)
        return nonce, json.loads(body)["proof"]

    def test_descriptor_bind_address_and_secret_hygiene(self):
        viewer, record = self._start()
        doc = self._descriptor()
        port = doc["port"]
        self.assertEqual(record["url"], f"http://127.0.0.1:{port}/")
        self.assertEqual({k: doc[k] for k in ("url", "origin", "host", "pid", "instance_id")},
                         {"url": record["url"], "origin": f"http://127.0.0.1:{port}", "host": "127.0.0.1",
                          "pid": viewer.proc.pid, "instance_id": record["embed"]["instance_id"]})
        self.assertEqual(doc["workspace"], str(self.ws))
        self.assertEqual(doc["embed"], {"enabled": True, "parent_origins": list(embed.DEFAULT_PARENT_ORIGINS)})
        self.assertIsNone(doc["channel"])
        self.assertEqual(doc["input"], {"kind": "project", "path": str(self.ws / "p.json"),
                                        "project": str(self.ws / "p.json"), "run": None, "configuration": None,
                                        "live": False, "evaluate": False})
        self.assertEqual(len(embed_auth.b64u_decode(doc["secret"])), 32)
        self.assertNotEqual(doc["secret"], doc["instance_id"])
        self.assertRegex(doc["started_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        if POSIX:
            self.assertEqual(stat.S_IMODE(os.stat(self.descriptor_path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(self.descriptor_path.parent).st_mode), 0o700)
        # the listener is the published IPv4 loopback address and nothing else
        with socket.create_connection(("127.0.0.1", port), timeout=5):
            pass
        with contextlib.suppress(OSError), socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as six:
            six.settimeout(2)
            self.assertNotEqual(six.connect_ex(("::1", port)), 0)  # no IPv6 listener (where IPv6 exists)
        nonce, proof = self._proof(port, doc["instance_id"])
        self.assertTrue(embed_auth.verify_descriptor_proof(doc, nonce, doc["origin"], proof))
        # the secret is in no URL, public response or log
        secret = doc["secret"].encode()
        for path in ("/", "/api/health", "/api/snapshot", "/api/embed/config", f"/api/embed/health?nonce={nonce}",
                     "/assets/embed-bridge.js", "/engine-view/"):
            status, headers, body = _get(port, path)
            self.assertNotIn(secret, body + json.dumps(headers).encode(), path)
        self.assertNotIn(doc["secret"], json.dumps(record))
        logs = viewer.stop()
        self.assertNotIn(doc["secret"], logs)
        self.assertFalse(self.descriptor_path.exists())  # a clean stop removes its descriptor
        self.assertTrue((self.descriptor_path.parent / ".gitignore").is_file())

    @requires_posix
    def test_ctrl_break_is_a_clean_stop(self):
        """Windows can send a process in a group of its own only Ctrl-Break; it ended the Viewer before its cleanup."""
        viewer = _Viewer(self.ws, code=_CTRL_BREAK_VIEWER)
        self.viewers.append(viewer)
        viewer.ready()
        self.assertTrue(self.descriptor_path.exists())
        viewer.proc.send_signal(signal.SIGUSR1)
        self.assertEqual(viewer.proc.wait(20), 0)
        self.assertFalse(self.descriptor_path.exists())

    @unittest.skipIf(POSIX, "Windows' own Ctrl-Break")
    def test_a_real_ctrl_break_is_a_clean_stop_on_windows(self):
        """kit#197 item 2 on Windows itself: a Viewer in a process group of its own is sent Ctrl-Break (the only
        console signal it can be sent there) and stops cleanly, removing its descriptor."""
        python, env = _child_python(ENV)
        proc = subprocess.Popen([python, "-m", "os_optics_kit", "view", str(self.ws / "p.json"), "--no-open", "--embed"],
                                cwd=self.ws, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)  # type: ignore[attr-defined]
        try:
            line = proc.stdout.readline() if proc.stdout else ""
            self.assertTrue(line, "the viewer did not start")
            self.assertTrue(self.descriptor_path.exists())
            try:
                os.kill(proc.pid, signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
            except OSError as exc:  # no console to send it through (a service without one)
                self.skipTest(f"no console for Ctrl-Break: {exc}")
            code = proc.wait(30)
            self.assertEqual(code, 0, proc.stderr.read() if proc.stderr else "")
            self.assertFalse(self.descriptor_path.exists())
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=30)

    @requires_posix
    def test_a_stop_as_soon_as_the_startup_line_is_read_is_clean(self):
        """The stop signals are the Viewer's before it prints its startup line: a SIGTERM that follows the line at
        once ended the process with the signal's default action, leaving its descriptor behind."""
        viewer = _Viewer(self.ws, code=_HELD_AFTER_PRINT_VIEWER)
        self.viewers.append(viewer)
        viewer.ready()
        self.assertTrue(self.descriptor_path.exists())
        viewer.proc.terminate()
        self.assertEqual(viewer.proc.wait(20), 0)
        self.assertFalse(self.descriptor_path.exists())

    @unittest.skipUnless(POSIX, "POSIX signals")
    def test_a_stop_signal_never_waits_for_a_lock_the_viewer_holds(self):
        """kit#337: the stop signals' handler sets the stop event in the main thread; a Viewer that waited on that
        event hung when the signal landed while the wait held the event's lock, and was killed with its descriptor
        left behind. It sleeps instead, so a stop is clean however the signal lands."""
        viewer = _Viewer(self.ws, code=_LOCK_HELD_WAIT_VIEWER)
        self.viewers.append(viewer)
        viewer.ready()
        self.assertTrue(self.descriptor_path.exists())
        viewer.proc.terminate()
        self.assertEqual(viewer.proc.wait(20), 0)
        self.assertFalse(self.descriptor_path.exists())

    @unittest.skipUnless(POSIX, "a POSIX stop signal raised in the Viewer itself")
    def test_a_stop_before_the_startup_line_after_the_descriptor_is_published_is_clean(self):
        """kit#335: the stop signals are the Viewer's before it publishes its descriptor, so a stop between the two
        (a host that found it by its descriptor) is a clean stop that retracts it."""
        viewer = _Viewer(self.ws, code=_STOPPED_AFTER_PUBLISH_VIEWER)
        self.viewers.append(viewer)
        self.assertEqual(viewer.proc.wait(60), 0, viewer.stop())
        self.assertEqual(json.loads(viewer.stop().splitlines()[0])["status"], "READY")
        self.assertFalse(self.descriptor_path.exists())

    def test_a_failure_after_the_descriptor_is_published_retracts_it(self):
        """kit#335: a start that fails after it published (here opening its live channel) retracts its descriptor
        and closes its server."""
        from os_optics_kit import viewer_tool
        from tests.workflow_fixtures import invoke

        closed = []
        real_close = LocalViewerServer.close

        def close(server):
            closed.append(server)
            real_close(server)

        with mock.patch.object(viewer_tool, "_open_channel", side_effect=RuntimeError("channel")), \
                mock.patch.object(LocalViewerServer, "close", close), \
                mock.patch.object(viewer_tool, "_wait_until_stopped") as waited:
            code, out, err = invoke(viewer_tool.main, [str(self.ws / "p.json"), "--embed", "--live", "--channel",
                                                       str(self.ws / "channel")])
        self.assertNotEqual(code, 0, out)
        self.assertEqual(waited.call_count, 0)
        self.assertFalse(self.descriptor_path.exists())
        self.assertTrue(closed)

    def test_ensure_reuses_one_process_and_a_restart_rotates_the_identity(self):
        first, record = self._start("--ensure")
        self.assertFalse(record["embed"]["reused"])
        old = self._descriptor()
        for _ in range(2):
            done = _view(self.ws, str(self.ws / "p.json"), "--no-open", "--embed", "--ensure")
            self.assertEqual(done.returncode, 0, done.stderr)
            again = json.loads(done.stdout)
            self.assertTrue(again["reused"])
            self.assertEqual((again["instance_id"], again["pid"], again["url"]),
                             (old["instance_id"], first.proc.pid, old["url"]))
            self.assertNotIn(old["secret"], done.stdout + done.stderr)
        self.assertEqual(self._descriptor(), old)
        nonce, old_proof = self._proof(old["port"], old["instance_id"])
        self.assertTrue(embed_auth.verify_descriptor_proof(old, nonce, old["origin"], old_proof))
        first.stop()
        self.assertFalse(self.descriptor_path.exists())

        # a restart on the same port: new instance id and secret, published together; the old proof is refused
        second, record = self._start("--ensure", "--port", str(old["port"]))
        new = self._descriptor()
        self.assertEqual(new["port"], old["port"])
        self.assertFalse(record["embed"]["reused"])
        self.assertNotEqual(new["instance_id"], old["instance_id"])
        self.assertNotEqual(new["secret"], old["secret"])
        self.assertFalse(embed_auth.verify_descriptor_proof(new, nonce, new["origin"], old_proof))
        status, _, _ = _get(new["port"], f"/api/embed/proof?nonce={nonce}&instance_id={old['instance_id']}")
        self.assertEqual(status, 409)  # a challenge for the old instance gets no proof
        nonce2, proof2 = self._proof(new["port"], new["instance_id"])
        self.assertFalse(embed_auth.verify_descriptor_proof(old, nonce2, old["origin"], proof2))  # stale descriptor
        self.assertTrue(embed_auth.verify_descriptor_proof(new, nonce2, new["origin"], proof2))

    def test_concurrent_ensure_starts_share_one_viewer(self):
        a, b = _Viewer(self.ws, "--ensure"), _Viewer(self.ws, "--ensure")
        self.viewers += [a, b]
        records = [a.ready(), b.ready()]
        self.assertEqual(sorted(bool(r.get("reused")) for r in records), [False, True])
        self.assertEqual(len({r["embed"]["instance_id"] for r in records}), 1)
        self.assertEqual(self._descriptor()["instance_id"], records[0]["embed"]["instance_id"])

    def test_ensure_replaces_a_stale_or_foreign_descriptor(self):
        # a descriptor whose port is now held by a process without the secret
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as squatter:
            squatter.bind(("127.0.0.1", 0))
            squatter.listen(8)
            port = squatter.getsockname()[1]
            endpoint.protect_dir(self.descriptor_path.parent, managed=True)
            instance_id, secret = endpoint.new_identity()
            stale = endpoint.build_descriptor(
                port=port, config=embed.EmbedConfig(instance_id=instance_id, workspace=str(self.ws), secret=secret),
                tree_root=None, channel=None, started_at=endpoint.utc_now())
            endpoint.publish(self.descriptor_path, stale)
            viewer, record = self._start("--ensure")
            self.assertFalse(record["embed"]["reused"])
            self.assertIsNone(record["embed"]["replaced"])  # a dead or foreign instance is not "replaced"
        doc = self._descriptor()
        self.assertNotEqual(doc["instance_id"], instance_id)
        self.assertNotEqual(doc["port"], port)
        self.assertEqual(doc["pid"], viewer.proc.pid)

    def test_ensure_compares_the_input_and_finds_the_workspace_from_path(self):
        first, record = self._start("--ensure")
        self.assertIsNone(record["embed"]["replaced"])
        old = self._descriptor()
        # the same input from another current directory: the workspace follows PATH, so the viewer is reused
        elsewhere = self.ws / "elsewhere"
        elsewhere.mkdir()
        done = _view(elsewhere, str(self.ws / "p.json"), "--no-open", "--embed", "--ensure")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout)["reused"])
        self.assertFalse((elsewhere / ".os-optics").exists())
        # another PATH in the same workspace: not reused, a new instance replaces the descriptor
        shutil.copyfile(PROJECT, self.ws / "q.json")
        second, record = self._start("--ensure", path=self.ws / "q.json")
        self.assertFalse(record["embed"]["reused"])
        new = self._descriptor()
        self.assertNotEqual(new["instance_id"], old["instance_id"])
        self.assertEqual(new["input"]["path"], str(self.ws / "q.json"))
        self.assertEqual(new["workspace"], old["workspace"])
        # the live instance whose descriptor this start replaced is named in its startup record
        self.assertEqual(record["embed"]["replaced"], {"pid": first.proc.pid, "instance_id": old["instance_id"]})
        first.stop()
        self.assertEqual(self._descriptor()["instance_id"], new["instance_id"])  # the later descriptor is kept

    def test_a_wildcard_parent_origin_warns_on_stderr(self):
        viewer, record = self._start("--parent-origin", "http://127.0.0.1:*")
        logs = viewer.stop()
        warnings = [json.loads(line)["warning"] for line in logs.splitlines() if line.startswith('{"warning"')]
        self.assertEqual([w["code"] for w in warnings], ["EMBED_PARENT_ORIGIN_WILDCARD"])
        self.assertEqual(warnings[0]["parent_origins"], ["http://127.0.0.1:*"])
        quiet, _ = self._start("--parent-origin", "http://127.0.0.1:5173")
        self.assertNotIn("EMBED_PARENT_ORIGIN_WILDCARD", quiet.stop())

    def test_embed_never_opens_a_browser(self):
        from os_optics_kit import viewer_tool
        from tests.workflow_fixtures import invoke

        with mock.patch.object(LocalViewerServer, "open_browser") as opened, \
                mock.patch.object(viewer_tool, "_wait_until_stopped"):
            code, out, err = invoke(viewer_tool.main, [str(self.ws / "p.json"), "--embed"])
        self.assertEqual(code, 0, err)
        self.assertEqual(opened.call_count, 0)
        self.assertFalse(out["embed"]["reused"])
        self.assertFalse(self.descriptor_path.exists())  # retracted on the clean stop

    def test_a_failed_ipv4_bind_exits_nonzero_before_any_descriptor(self):
        from os_optics_kit import viewer_tool
        from tests.workflow_fixtures import invoke

        # a descriptor left behind by a crashed viewer: the failed start retracts it under the lock
        endpoint.protect_dir(self.descriptor_path.parent, managed=True)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as gone:
            gone.bind(("127.0.0.1", 0))
            dead_port = gone.getsockname()[1]
        instance_id, secret = endpoint.new_identity()
        endpoint.publish(self.descriptor_path, endpoint.build_descriptor(
            port=dead_port, config=embed.EmbedConfig(instance_id=instance_id, workspace=str(self.ws), secret=secret),
            tree_root=None, channel=None, started_at=endpoint.utc_now()))
        unavailable = OSError(errno.EADDRNOTAVAIL, "Cannot assign requested address")
        cwd = os.getcwd()
        os.chdir(self.ws)
        try:
            with mock.patch.object(server_module._ViewerHTTPServer, "server_bind", side_effect=unavailable):
                code, out, err = invoke(viewer_tool.main, ["p.json", "--embed", "--no-open"])
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 4)
        self.assertIsNone(out)
        self.assertEqual(json.loads(err)["error"]["code"], "EMBED_BIND_FAILED")
        self.assertIn("IPv4 loopback", json.loads(err)["error"]["message"])
        self.assertFalse(self.descriptor_path.exists())

    def test_plain_view_publishes_nothing(self):
        viewer = _Viewer(self.ws, path=Path("p.json"), embedded=False)
        self.addCleanup(viewer.stop)
        record = viewer.ready()
        self.assertNotIn("embed", record)
        status, headers, _ = _get(record["port"], "/")
        self.assertEqual(headers["x-frame-options"], "SAMEORIGIN")
        self.assertEqual(_get(record["port"], "/api/embed/config")[0], 404)
        self.assertFalse((self.ws / ".os-optics").exists())


TREE_FIXTURE = ROOT / "docs" / "design-tree" / "fixture"


@requires_engine
class EmbedTreeCLITests(unittest.TestCase):
    """``view --embed --tree``: the descriptor sits in, and names, the design tree the viewer serves; ``--ensure``
    compares the tree."""

    def setUp(self):
        tmp = TempDir()
        self.tmp = tmp.__enter__()
        self.addCleanup(tmp.__exit__, None, None, None)
        self.tree_ws = (self.tmp / "tree-ws").resolve()
        shutil.copytree(TREE_FIXTURE, self.tree_ws)
        shutil.copyfile(PROJECT, self.tree_ws / "p.json")
        self.plain = (self.tmp / "plain").resolve()
        self.plain.mkdir()
        shutil.copyfile(PROJECT, self.plain / "p.json")
        self.viewers: list[_Viewer] = []
        self.addCleanup(lambda: [viewer.stop() for viewer in self.viewers])

    def _start(self, cwd: Path, path: Path, *args: str) -> tuple[_Viewer, dict]:
        viewer = _Viewer(cwd, *args, path=path)
        self.viewers.append(viewer)
        return viewer, viewer.ready()

    @staticmethod
    def _descriptor_at(workspace: Path) -> dict | None:
        return endpoint.read_descriptor(workspace / ".os-optics" / "run" / "viewer.json")

    def test_a_bare_tree_found_from_the_current_directory_holds_the_descriptor(self):
        """PATH outside any tree, the current directory inside one: a bare --tree serves the current directory's
        tree, so the descriptor is published there (not beside PATH) and names it as tree_root."""
        viewer, record = self._start(self.tree_ws, self.plain / "p.json", "--tree")
        self.assertEqual(record["tree"]["workspace"], self.tree_ws.as_posix())
        self.assertEqual(record["embed"]["endpoint_file"],
                         (self.tree_ws / ".os-optics" / "run" / "viewer.json").as_posix())
        doc = self._descriptor_at(self.tree_ws)
        self.assertIsNotNone(doc)
        self.assertEqual((doc["workspace"], doc["tree_root"]), (str(self.tree_ws), str(self.tree_ws)))
        self.assertEqual(doc["input"]["path"], str(self.plain / "p.json"))
        self.assertFalse((self.plain / ".os-optics").exists())
        viewer.stop()
        self.assertIsNone(self._descriptor_at(self.tree_ws))

    def test_an_explicit_tree_dir_holds_the_descriptor(self):
        viewer, record = self._start(self.plain, self.plain / "p.json", f"--tree={self.tree_ws}")
        doc = self._descriptor_at(self.tree_ws)
        self.assertIsNotNone(doc)
        self.assertEqual((doc["workspace"], doc["tree_root"], doc["pid"]),
                         (str(self.tree_ws), str(self.tree_ws), viewer.proc.pid))
        self.assertFalse((self.plain / ".os-optics").exists())

    def test_without_tree_the_descriptor_has_no_tree_root(self):
        viewer, record = self._start(self.tmp, self.tree_ws / "p.json")
        doc = self._descriptor_at(self.tree_ws)  # PATH's workspace, which holds a tree that is not served
        self.assertEqual((doc["workspace"], doc["tree_root"]), (str(self.tree_ws), None))
        self.assertNotIn("tree", record)

    def test_ensure_never_crosses_tree_and_tree_less_instances(self):
        path = self.tree_ws / "p.json"
        plain, record = self._start(self.tmp, path, "--ensure")
        plain_doc = self._descriptor_at(self.tree_ws)
        self.assertIsNone(plain_doc["tree_root"])
        # a --tree request: the tree-less instance is not reused; the new one replaces its descriptor
        treed, record = self._start(self.tmp, path, "--ensure", "--tree")
        self.assertFalse(record["embed"]["reused"])
        self.assertEqual(record["embed"]["replaced"], {"pid": plain.proc.pid, "instance_id": plain_doc["instance_id"]})
        tree_doc = self._descriptor_at(self.tree_ws)
        self.assertEqual(tree_doc["tree_root"], str(self.tree_ws))
        # the same --tree request again: reused
        done = _view(self.tmp, str(path), "--no-open", "--embed", "--ensure", "--tree")
        self.assertEqual(done.returncode, 0, done.stderr)
        again = json.loads(done.stdout)
        self.assertTrue(again["reused"])
        self.assertEqual((again["instance_id"], again["pid"]), (tree_doc["instance_id"], treed.proc.pid))
        # a tree-less request: the tree instance is not reused
        third, record = self._start(self.tmp, path, "--ensure")
        self.assertFalse(record["embed"]["reused"])
        self.assertEqual(record["embed"]["replaced"], {"pid": treed.proc.pid, "instance_id": tree_doc["instance_id"]})
        self.assertIsNone(self._descriptor_at(self.tree_ws)["tree_root"])



# --------------------------------------------------------------------------------------------- bundled examples

def _tree_state(root: Path) -> dict[str, str]:
    """Every file and folder under ``root``: relative path -> content hash ('dir' for a folder)."""
    return {p.relative_to(root).as_posix(): "dir" if p.is_dir() else hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*"))}


def _catalog_free_cases() -> set[str]:
    """What the case index says can be shown with no catalog download: catalog null and a Project JSON."""
    index = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
    return {c["name"] for c in index["cases"]
            if "catalog" in c and c["catalog"] is None and (ROOT / "cases" / c["name"] / "project.json").is_file()}


@requires_engine
class ExampleRouteTests(unittest.TestCase):
    """The Viewer's bundled examples (examples.py; the workbench's "See an example" through os-optics.example.show):
    the catalog-free cases the Kit ships, computed by the Viewer server without a model, never from or into the
    workspace. The page side (bridge acceptance, the stage's pixels, Back) is in test_viewer_browser.py."""

    def setUp(self):
        tmp = TempDir()
        self.ws = tmp.__enter__()
        self.addCleanup(tmp.__exit__, None, None, None)
        shutil.copyfile(PROJECT, self.ws / "p.json")
        private = TempDir()
        self.tmpdir = private.__enter__()
        self.addCleanup(private.__exit__, None, None, None)

    def _viewer(self) -> tuple[_Viewer, int]:
        # the launcher's shape: view <workspace project> --live --embed, run in the workspace, with its own TMPDIR
        with mock.patch.dict(ENV, {"TMPDIR": str(self.tmpdir), "TEMP": str(self.tmpdir), "TMP": str(self.tmpdir)}):
            viewer = _Viewer(self.ws, "--live", "--port", "0")
        self.addCleanup(viewer.stop)
        record = viewer.ready()
        return viewer, int(record["port"])

    def test_the_examples_are_the_catalog_free_bundled_cases(self):
        _viewer, port = self._viewer()
        status, headers, body = _get(port, "/api/examples")
        self.assertEqual((status, headers["content-type"]), (200, "application/json; charset=utf-8"), body)
        listing = json.loads(body)
        names = [e["name"] for e in listing["examples"]]
        self.assertEqual(set(names), _catalog_free_cases())
        self.assertIn(listing["default"], names)
        for entry in listing["examples"]:
            self.assertTrue(entry["title"] and entry["title_zh"], entry)
        # a case that needs a catalog, a name outside the grammar, an encoded path and other shapes are not examples
        index = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
        with_catalog = next(c["name"] for c in index["cases"] if c.get("catalog") is not None)
        for path, code in ((f"/api/examples/{with_catalog}", "EXAMPLE_NOT_FOUND"),
                           ("/api/examples/no-such-case", "EXAMPLE_NOT_FOUND"),
                           ("/api/examples/..%2Fcases.json", "EXAMPLE_NOT_FOUND"),
                           ("/api/examples/Ideal-Lens-Focus", "EXAMPLE_NOT_FOUND"),
                           (f"/api/examples/{listing['default']}/project", "NOT_FOUND"),
                           (f"/api/examples/{listing['default']}/scene/x", "NOT_FOUND")):
            status, _, body = _get(port, path)
            self.assertEqual((status, json.loads(body)["error"]["code"]), (404, code), path)

    def test_the_default_example_is_computed_without_a_model_and_writes_nothing_into_the_workspace(self):
        viewer, port = self._viewer()
        before = _tree_state(self.ws)   # after the start: the endpoint descriptor is the Viewer's own
        listing = json.loads(_get(port, "/api/examples")[2])
        name = listing["default"]
        status, _, body = _get(port, f"/api/examples/{name}")
        self.assertEqual(status, 200, body)
        summary = json.loads(body)
        entry = next(e for e in listing["examples"] if e["name"] == name)
        self.assertEqual({k: summary[k] for k in ("name", "title", "title_zh")}, entry)
        self.assertTrue(summary["targets"] and summary["requirement_outcome"], summary)
        status, _, scene_body = _get(port, f"/api/examples/{name}/scene")
        self.assertEqual(status, 200, scene_body)
        scene = json.loads(scene_body)
        # real geometry and traced light: parts, and beams with traced runs
        self.assertTrue(scene["parts"], scene.keys())
        self.assertTrue(any(b.get("runs") for b in scene["beams"]), [b.keys() for b in scene["beams"]])
        # computed once: a second request is the same document
        self.assertEqual(_get(port, f"/api/examples/{name}/scene")[2], scene_body)
        self.assertEqual(_get(port, f"/api/examples/{name}")[2], body)
        headers = _head(port, f"/api/examples/{name}/scene")
        self.assertEqual(headers["content-type"], "application/json; charset=utf-8")
        # no local path reaches the page: neither the workspace's, the Kit's nor the private evaluation folder's
        for text in (body, scene_body):
            for local in (str(self.ws), str(self.tmpdir), str(ROOT)):
                self.assertNotIn(local.encode(), text)
        self.assertEqual(_tree_state(self.ws), before)
        self.assertEqual(sorted(p.name for p in self.tmpdir.iterdir() if p.name.startswith("os-optics-kit-example")),
                         [])
        logs = viewer.stop()
        self.assertNotIn("Traceback", logs)


@requires_engine
@unittest.skipUnless(os.environ.get("OS_OPTICS_KIT_TEST_NO_ACL_DIR") and not POSIX,
                     "no Windows drive without access control on this machine")
class DriveWithoutAccessControlTests(unittest.TestCase):
    """kit#197 item 4, end to end: an embedded Viewer for a workspace on a drive that keeps no ACL (exFAT) is refused
    with the way round in its message, and starts with --endpoint-file in a new folder on NTFS."""

    def test_endpoint_file_on_ntfs_is_the_way_round(self):
        drive = Path(os.environ["OS_OPTICS_KIT_TEST_NO_ACL_DIR"])
        ws = drive / f"ws-{secrets.token_hex(4)}"
        ws.mkdir()
        shutil.copyfile(PROJECT, ws / "p.json")
        done = _view(ws, str(ws / "p.json"), "--no-open", "--embed")
        self.assertEqual(done.returncode, 4, done.stderr)
        error = json.loads(done.stderr)["error"]
        self.assertEqual(error["code"], "EMBED_ENDPOINT_UNPROTECTED")
        self.assertIn("--endpoint-file", error["message"])
        with TempDir() as tmp:
            descriptor = tmp / "endpoint" / "viewer.json"  # a new folder: created and protected by the Viewer
            viewer = _Viewer(ws, "--endpoint-file", str(descriptor), path=ws / "p.json")
            try:
                record = viewer.ready()
                self.assertEqual(record["embed"]["endpoint_file"], descriptor.as_posix())
                doc = endpoint.read_descriptor(descriptor)
                self.assertIsNotNone(doc)
                assert doc is not None
                self.assertEqual((doc["workspace"], doc["instance_id"]), (str(ws), record["embed"]["instance_id"]))
                status, _, _ = _get(doc["port"], "/api/health")
                self.assertEqual(status, 200)
            finally:
                viewer.stop()


if __name__ == "__main__":
    unittest.main()

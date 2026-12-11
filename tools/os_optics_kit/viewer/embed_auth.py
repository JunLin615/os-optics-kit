"""The embedded Viewer's identity proof (v1) and its reference verifier. Standard library only.

A workbench that frames the Viewer sends ``os-optics.auth.challenge`` ``{v: 1, nonce, instance_id}``; the Viewer
answers ``os-optics.auth.proof`` ``{v: 1, nonce, instance_id, proof}``, where ``proof`` is the HMAC-SHA-256, keyed with
the decoded per-instance secret of the endpoint descriptor, of the UTF-8 bytes of the compact JSON array
``["os-optics.viewer-auth.v1", nonce, instance_id, viewer_origin]``. ``nonce``, the secret and ``proof`` are unpadded
base64url. ``viewer_origin`` is the published origin of the Viewer, ``http://127.0.0.1:<port>``.

``verify_descriptor_proof(descriptor, nonce, origin, proof)`` is the reference check a workbench (or a test) runs. It
compares in constant time and refuses a short or malformed nonce; replay and freshness are the caller's: accept a
proof once, for the nonce it just sent, before its timeout.

The health proof (``HEALTH_DOMAIN``) is the same construction over ``["os-optics.viewer-health.v1", nonce,
instance_id, viewer_origin, workspace_sha256, pid]``, where ``workspace_sha256`` is the lowercase hex SHA-256 of the
workspace path's file-system bytes (``os.fsencode``, so a path that is not valid UTF-8 still has one spelling);
``view --embed --ensure`` uses it to verify a running Viewer before reusing it. The health response carries only
``v``, ``nonce``, ``instance_id`` and ``proof``: the workspace and pid are checked through the MAC against the
descriptor, never sent. The two domains never verify each other's MACs.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
from typing import Any, Mapping

PROTOCOL_VERSION = 1
AUTH_DOMAIN = "os-optics.viewer-auth.v1"
HEALTH_DOMAIN = "os-optics.viewer-health.v1"
#: Bytes of randomness in a nonce and in a secret (at least).
MIN_NONCE_BYTES = 32
MIN_SECRET_BYTES = 32
#: A nonce longer than this many bytes is refused (bounds what a request can make the Viewer sign).
MAX_NONCE_BYTES = 256
_B64U = re.compile(r"[A-Za-z0-9_-]+")


def b64u_encode(data: bytes) -> str:
    """Unpadded base64url."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    """Decode unpadded base64url; ``ValueError`` for padding, other alphabets or a non-canonical encoding."""
    if not isinstance(text, str) or not _B64U.fullmatch(text) or len(text) % 4 == 1:
        raise ValueError("not unpadded base64url")
    try:
        data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        raise ValueError("not unpadded base64url") from None
    if b64u_encode(data) != text:  # trailing bits set: two spellings of one value
        raise ValueError("non-canonical base64url")
    return data


def nonce_ok(nonce: Any) -> bool:
    """``nonce`` is unpadded base64url of MIN_NONCE_BYTES..MAX_NONCE_BYTES bytes."""
    try:
        size = len(b64u_decode(nonce))
    except ValueError:
        return False
    return MIN_NONCE_BYTES <= size <= MAX_NONCE_BYTES


def _message(items: list[Any]) -> bytes:
    return json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _mac(secret: bytes, items: list[Any]) -> str:
    return b64u_encode(hmac.new(secret, _message(items), hashlib.sha256).digest())


def compute_proof(secret: bytes, nonce: str, instance_id: str, viewer_origin: str) -> str:
    """The ``os-optics.auth.proof`` value (module docstring)."""
    return _mac(secret, [AUTH_DOMAIN, nonce, instance_id, viewer_origin])


def workspace_digest(workspace: str | os.PathLike[str]) -> str:
    """The hex SHA-256 of the workspace path's file-system bytes (``os.fsencode``; surrogate escapes included)."""
    return hashlib.sha256(os.fsencode(workspace)).hexdigest()


def compute_health_proof(secret: bytes, nonce: str, instance_id: str, viewer_origin: str, workspace: str,
                         pid: int) -> str:
    """The ``--ensure`` health proof (module docstring)."""
    return _mac(secret, [HEALTH_DOMAIN, nonce, instance_id, viewer_origin, workspace_digest(workspace), pid])


def _equal(expected: str, proof: Any) -> bool:
    if not isinstance(proof, str):
        return False
    return hmac.compare_digest(expected.encode("ascii"), proof.encode("utf-8", "replace"))


def verify_proof(secret: bytes, nonce: str, instance_id: str, viewer_origin: str, proof: Any) -> bool:
    """Constant-time check of a proof; False for a malformed nonce or a short secret."""
    if len(secret) < MIN_SECRET_BYTES or not nonce_ok(nonce) or not isinstance(instance_id, str):
        return False
    return _equal(compute_proof(secret, nonce, instance_id, viewer_origin), proof)


def descriptor_secret(descriptor: Mapping[str, Any]) -> bytes:
    """The decoded secret of an endpoint descriptor; ``ValueError`` when missing, malformed or too short."""
    secret = b64u_decode(descriptor.get("secret"))  # type: ignore[arg-type]
    if len(secret) < MIN_SECRET_BYTES:
        raise ValueError("secret shorter than 32 bytes")
    return secret


def verify_descriptor_proof(descriptor: Mapping[str, Any], nonce: str, origin: str, proof: Any) -> bool:
    """Reference verifier: does ``proof`` answer the challenge ``nonce`` for the Viewer this descriptor names?

    ``origin`` is the Viewer origin the caller framed and received the proof from; it must equal the descriptor's
    published origin. The instance is the descriptor's ``instance_id``."""
    try:
        secret = descriptor_secret(descriptor)
    except (ValueError, TypeError):
        return False
    instance_id = descriptor.get("instance_id")
    if not isinstance(instance_id, str) or origin != descriptor.get("origin"):
        return False
    return verify_proof(secret, nonce, instance_id, origin, proof)


def verify_health(descriptor: Mapping[str, Any], nonce: str, answer: Mapping[str, Any]) -> bool:
    """Does the health ``answer`` of a Viewer prove the instance, origin, workspace and pid of ``descriptor``?"""
    try:
        secret = descriptor_secret(descriptor)
    except (ValueError, TypeError):
        return False
    if answer.get("instance_id") != descriptor.get("instance_id") or answer.get("nonce") != nonce:
        return False
    if not nonce_ok(nonce) or not isinstance(descriptor.get("pid"), int) or \
            not isinstance(descriptor.get("workspace"), str) or not isinstance(descriptor.get("origin"), str):
        return False
    expected = compute_health_proof(secret, nonce, str(descriptor["instance_id"]), str(descriptor["origin"]),
                                    str(descriptor["workspace"]), int(descriptor["pid"]))
    return _equal(expected, answer.get("proof"))

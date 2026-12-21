"""Signature and hash verification for updates.

This is the security boundary for the updater.  Two independent checks must
both pass before anything is installed:

  1. **Ed25519 signature** over the exact manifest bytes, against the public
     key baked into the build.  This proves the manifest came from us.
  2. **SHA-256** of the downloaded file, against the hash inside the *verified*
     manifest.  This proves the download matches what we signed.

Every failure is fatal.  There is no "install anyway" path and no fallback to
plain HTTP or an unsigned manifest: a build that cannot verify an update simply
does not update.
"""

from __future__ import annotations

import base64
import hashlib
import os

from updates import update_config

# Read in chunks so a large file is never held in memory.
_CHUNK = 1024 * 1024


class VerificationError(Exception):
    """Raised when an update fails verification.  Always fatal."""


def _load_public_key(raw: str):
    """Load a raw 32-byte Ed25519 public key from hex or base64."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    text = (raw or "").strip()
    if not text:
        raise VerificationError("no public key configured")

    try:
        data = bytes.fromhex(text)
    except ValueError:
        try:
            data = base64.b64decode(text.encode("ascii"), validate=True)
        except Exception:
            data = b""
    if len(data) != 32:
        raise VerificationError("public key is not a 32-byte Ed25519 key")
    return Ed25519PublicKey.from_public_bytes(data)


def _decode_signature(sig: str) -> bytes:
    """Decode a hex (preferred) or base64 signature into exactly 64 bytes."""
    text = (sig or "").strip()
    if not text:
        raise VerificationError("manifest has no signature")

    for decode in (bytes.fromhex, _b64decode):
        try:
            data = decode(text)
        except Exception:
            continue
        if len(data) == 64:
            return data
    raise VerificationError("signature is malformed")


def _b64decode(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def canonical_bytes(document: dict) -> bytes:
    """Stable serialisation of the signed fields.

    The ``sig`` field itself is excluded, so signing and verification cannot
    disagree over field ordering or spacing.  ``tools/sign_update.py`` imports
    this function — the two must never drift apart.
    """
    import json

    payload = {k: v for k, v in document.items() if k != "sig"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def content_package_bytes(package) -> bytes:
    """Signing input for an on-demand content package.

    Each package is signed *individually* over its own descriptor, so a tampered
    content manifest cannot point us at a different archive or a different hash
    — the per-package signature covers both the URL and the digest.
    """
    import json

    document = {
        "id": package.id,
        "title": package.title,
        "url": package.url,
        "size": package.size,
        "sha256": package.sha256,
        "description": package.description,
    }
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")


def verify_content_package(package, public_key: str | None = None) -> None:
    """Verify a content package's own signature.

    Mandatory: an unsigned content package is never installed.  Without this the
    SHA-256 check is self-referential, since both the URL and the hash come from
    the same untrusted manifest.
    """
    from cryptography.exceptions import InvalidSignature

    key = _load_public_key(public_key if public_key is not None else update_config.public_key())
    signature = _decode_signature(getattr(package, "sig", "") or "")
    try:
        key.verify(signature, content_package_bytes(package))
    except InvalidSignature as exc:
        raise VerificationError("content package signature is invalid") from exc


def verify_manifest(raw: bytes, public_key: str | None = None) -> None:
    """Verify the Ed25519 signature over a manifest document.

    ``raw`` is the response body.  The signature covers the canonical form of
    the manifest's fields, so re-serialisation on the server cannot break a
    valid manifest.  Raises ``VerificationError`` on any problem.
    """
    import json

    from cryptography.exceptions import InvalidSignature

    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise VerificationError("manifest is not valid JSON") from exc
    if not isinstance(document, dict):
        raise VerificationError("manifest is not a JSON object")

    key = _load_public_key(public_key if public_key is not None else update_config.public_key())
    signature = _decode_signature(str(document.get("sig") or ""))
    try:
        key.verify(signature, canonical_bytes(document))
    except InvalidSignature as exc:
        raise VerificationError("manifest signature is invalid") from exc


def sha256_file(path: str) -> str:
    """Stream a file through SHA-256 and return the hex digest."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(_CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError as exc:
        raise VerificationError(f"cannot read downloaded file: {exc}") from exc
    return digest.hexdigest()


def verify_file(path: str, expected_sha256: str) -> None:
    """Verify a downloaded file's SHA-256. Raises on mismatch.

    Called only after the manifest itself has been signature-verified, so this
    is the second of the two required checks.
    """
    expected = (expected_sha256 or "").strip().lower()
    if len(expected) != 64:
        raise VerificationError("manifest has no valid sha256")
    if not os.path.isfile(path):
        raise VerificationError("downloaded file is missing")
    if sha256_file(path) != expected:
        raise VerificationError("downloaded file does not match the signed hash")

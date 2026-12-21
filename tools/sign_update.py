"""Dev-time key management and manifest signing.

This script runs on the build machine and is never bundled into the app.  The
private key it creates is gitignored and must stay off the release machine
except for signing.

Usage:
    python tools/sign_update.py keygen
    python tools/sign_update.py sign <file.zip> --version 1.4.0 --url <url> --out manifest.json
    python tools/sign_update.py verify manifest.json

The signature covers the exact bytes of the manifest document with the ``sig``
field omitted, so a build can verify the bytes it downloaded without trusting
any field inside them.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from cryptography.hazmat.primitives.asymmetric.ed25519 import (  # noqa: E402
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (  # noqa: E402
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

PRIVATE_KEY_PATH = os.path.join(ROOT, "update_signing.key")
PUBLIC_KEY_PATH = os.path.join(ROOT, "update_signing.key.pub")


def cmd_keygen(_args) -> int:
    if os.path.exists(PRIVATE_KEY_PATH):
        print(f"refusing to overwrite existing key: {PRIVATE_KEY_PATH}")
        return 1
    key = Ed25519PrivateKey.generate()
    with open(PRIVATE_KEY_PATH, "wb") as handle:
        handle.write(
            key.private_bytes(
                Encoding.Raw, PrivateFormat.Raw, NoEncryption()
            )
        )
    public_hex = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    with open(PUBLIC_KEY_PATH, "w", encoding="utf-8") as handle:
        handle.write(public_hex + "\n")

    try:
        os.chmod(PRIVATE_KEY_PATH, 0o600)
    except OSError:
        pass

    print(f"private key -> {PRIVATE_KEY_PATH}  (gitignored, keep it safe)")
    print(f"public key  -> {PUBLIC_KEY_PATH}")
    print(public_hex)
    return 0


def _load_private_key() -> Ed25519PrivateKey:
    if not os.path.isfile(PRIVATE_KEY_PATH):
        print(f"no signing key at {PRIVATE_KEY_PATH} — run `keygen` first")
        raise SystemExit(1)
    with open(PRIVATE_KEY_PATH, "rb") as handle:
        raw = handle.read()
    try:
        raw = base64.b64decode(raw, validate=True)
    except Exception:
        pass
    if len(raw) != 32:
        print("signing key is not a 32-byte Ed25519 key")
        raise SystemExit(1)
    return Ed25519PrivateKey.from_private_bytes(raw)


def public_key_hex() -> str:
    with open(PUBLIC_KEY_PATH, "r", encoding="utf-8") as handle:
        return handle.read().strip()


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_bytes(document: dict) -> bytes:
    """Signing input — delegates to the app's shared definition.

    Defined once in ``update_verify`` so the signer and the verifier can never
    disagree about what was signed.
    """
    from updates.update_verify import canonical_bytes as _canonical

    return _canonical(document)


def cmd_sign(args) -> int:
    key = _load_private_key()
    document = {
        "version": args.version,
        "channel": args.channel,
        "url": args.url,
        "size": args.size or os.path.getsize(args.file),
        "sha256": _file_sha256(args.file),
        "notes": args.notes or "",
        "published_at": args.published_at or "",
        "mandatory": bool(args.mandatory),
    }
    signature = key.sign(canonical_bytes(document))
    document["sig"] = signature.hex()

    out = args.out or "manifest.json"
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    print(f"signed {out}")
    print(f"  version : {document['version']}")
    print(f"  size    : {document['size']} bytes")
    print(f"  sha256  : {document['sha256']}")
    print(f"  key     : {public_key_hex()}")
    return 0


def cmd_verify(args) -> int:
    from cryptography.exceptions import InvalidSignature

    with open(args.manifest, "r", encoding="utf-8") as handle:
        document = json.load(handle)

    key_path = args.public_key or PUBLIC_KEY_PATH
    with open(key_path, "r", encoding="utf-8") as handle:
        raw = handle.read().strip()
    try:
        raw_bytes = bytes.fromhex(raw)
    except ValueError:
        raw_bytes = base64.b64decode(raw)
    public = Ed25519PublicKey.from_public_bytes(raw_bytes)

    try:
        public.verify(bytes.fromhex(document["sig"]), canonical_bytes(document))
    except InvalidSignature:
        print("FAIL: signature does not match")
        return 1
    print("OK: signature valid")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Sign update manifests.")
    sub = parser.add_subparsers(dest="command", required=True)

    keygen = sub.add_parser("keygen", help="generate a new Ed25519 signing keypair")
    keygen.set_defaults(func=cmd_keygen)

    sign = sub.add_parser("sign", help="sign an update archive into a manifest")
    sign.add_argument("file")
    sign.add_argument("--version", required=True)
    sign.add_argument("--url", required=True)
    sign.add_argument("--size", type=int, default=0)
    sign.add_argument("--notes", default="")
    sign.add_argument("--channel", default="stable")
    sign.add_argument("--published-at", dest="published_at", default="")
    sign.add_argument("--mandatory", action="store_true")
    sign.add_argument("--out", default="manifest.json")
    sign.set_defaults(func=cmd_sign)

    verify = sub.add_parser("verify", help="verify a manifest against the public key")
    verify.add_argument("manifest")
    verify.add_argument("--public-key", dest="public_key", default=None)
    verify.set_defaults(func=cmd_verify)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

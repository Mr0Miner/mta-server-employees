"""Fetch and interpret the update manifest.

The manifest is a small JSON document served from a public HTTP endpoint
(e.g. ``https://YourDomain.com/updates/manifest.json``).  It is *untrusted
input*: every field is treated as attacker-controlled until :mod:`update_verify`
has checked the signature.  Nothing in this module writes to disk or executes
anything.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

import requests

from updates import update_config

TIMEOUT = 15

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+](.+))?$")
# A pre-release suffix is compared numerically when both halves are numbers
# ("beta10" > "beta2"), and lexically otherwise.  A plain string compare would
# sort beta10 *before* beta2 and silently withhold a newer build.
_PRERELEASE_PART_RE = re.compile(r"(\d+)|([A-Za-z]+)")


def parse_version(value: str) -> tuple[int, int, int, str]:
    """Parse ``1.4.0`` / ``v1.4.0`` / ``1.4.0-beta2`` into a comparable tuple.

    Raises ``ValueError`` on anything malformed — an unparseable version is
    treated as invalid input, never silently coerced to 0.0.0.
    """
    match = _VERSION_RE.match(str(value or "").strip())
    if not match:
        raise ValueError(f"invalid version: {value!r}")
    major, minor, patch, suffix = match.groups()
    return int(major), int(minor), int(patch), suffix or ""


def _compare_prerelease(a: str, b: str) -> int:
    """Compare two pre-release suffixes: ``-1`` / ``0`` / ``1``.

    Mixed alphanumeric parts are compared segment by segment so ``beta10``
    outranks ``beta2`` instead of losing to it in a plain string compare.
    """
    if a == b:
        return 0
    left = _PRERELEASE_PART_RE.findall(a)
    right = _PRERELEASE_PART_RE.findall(b)
    for (num_a, alpha_a), (num_b, alpha_b) in zip(left, right):
        if num_a and num_b:
            if int(num_a) != int(num_b):
                return 1 if int(num_a) > int(num_b) else -1
        elif alpha_a and alpha_b:
            if alpha_a != alpha_b:
                return 1 if alpha_a > alpha_b else -1
        elif num_a:
            # numeric sorts above alphabetic ("beta2" > "beta")
            return 1
        else:
            return -1
    if len(left) == len(right):
        return 0
    return 1 if len(left) > len(right) else -1


def compare_versions(candidate: str, current: str) -> int:
    """``-1`` / ``0`` / ``1`` for older / equal / newer.

    A pre-release (``1.5.0-beta``) sorts *below* the matching final release, so
    a beta is only offered to a user already running a beta of the same number.
    Raises ``ValueError`` on a malformed version rather than coercing it.
    """
    cand = parse_version(candidate)
    cur = parse_version(current)
    if cand[:3] != cur[:3]:
        return 1 if cand[:3] > cur[:3] else -1
    if not cand[3] and cur[3]:
        return 1    # 1.5.0 beats 1.5.0-beta
    if cand[3] and not cur[3]:
        return -1
    return _compare_prerelease(cand[3], cur[3])


def is_newer(candidate: str, current: str) -> bool:
    """True when ``candidate`` is strictly newer than ``current``."""
    try:
        return compare_versions(candidate, current) > 0
    except ValueError:
        return False


@dataclass
class UpdateInfo:
    """A parsed, unverified manifest entry."""

    version: str
    url: str
    size: int
    sha256: str
    sig: str
    notes: str = ""
    published_at: str = ""
    mandatory: bool = False
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def size_mb(self) -> float:
        return self.size / (1024 * 1024) if self.size > 0 else 0.0


@dataclass
class ContentPackage:
    """A downloadable, non-essential payload (e.g. the Playwright browser).

    Content packages are never auto-updated and never required to start; they
    are installed on demand when a feature that needs them is first used.
    """

    id: str
    title: str
    url: str
    size: int
    sha256: str
    sig: str = ""
    description: str = ""

    @property
    def size_mb(self) -> float:
        return self.size / (1024 * 1024) if self.size > 0 else 0.0


def _parse_update(data: dict) -> Optional[UpdateInfo]:
    """Build an UpdateInfo from manifest JSON, or None if it is unusable."""
    if not isinstance(data, dict):
        return None
    version = str(data.get("version") or "").strip()
    url = str(data.get("url") or "").strip()
    sha256 = str(data.get("sha256") or "").strip().lower()
    sig = str(data.get("sig") or "").strip()
    if not (version and url and sha256 and sig):
        return None
    try:
        parse_version(version)
    except ValueError:
        return None
    # The digest is the only thing standing between the download and the
    # installer, so a malformed value must reject the manifest outright rather
    # than being compared against later.
    if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
        return None
    try:
        size = int(data.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return UpdateInfo(
        version=version,
        url=url,
        size=max(0, size),
        sha256=sha256,
        sig=sig,
        notes=str(data.get("notes") or ""),
        published_at=_parse_published_at(data.get("published_at")),
        mandatory=bool(data.get("mandatory")),
        raw=data,
    )


_PUBLISHED_AT_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:?\d{2})?)?$"
)


def _parse_published_at(value) -> str:
    """Normalise ``published_at`` to a comparable string, or ``""`` if unusable.

    The value is only used for replay protection.  An unparseable timestamp is
    preserved as-is so a manifest that omits it is not silently treated as
    brand new; callers compare it with :func:`is_stale`.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    return text if _PUBLISHED_AT_RE.match(text) else ""


def is_stale(info: "UpdateInfo", last_seen: str) -> bool:
    """True when ``info`` was already published when we last looked.

    A signed manifest can be re-served indefinitely.  Recording the newest
    ``published_at`` we have acted on lets the app refuse to install the same
    release (or an older one) twice, which is what makes a re-served manifest a
    no-op instead of a downgrade.
    """
    published = getattr(info, "published_at", "") or ""
    if not published or not last_seen:
        # Nothing trustworthy to compare against; not stale.
        return False
    return published <= last_seen


def _parse_content(data: dict) -> list[ContentPackage]:
    """Build the list of content packages from content manifest JSON."""
    packages: list[ContentPackage] = []
    entries = data.get("packages") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return packages
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        pid = str(entry.get("id") or "").strip()
        url = str(entry.get("url") or "").strip()
        sha256 = str(entry.get("sha256") or "").strip().lower()
        sig = str(entry.get("sig") or "").strip()
        # A package without its own signature is unusable — the hash would
        # otherwise be verified against an untrusted manifest.  Drop it here so
        # the user is never offered something that cannot be installed.
        if not (pid and url and sha256 and sig):
            continue
        try:
            size = int(entry.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        packages.append(
            ContentPackage(
                id=pid,
                title=str(entry.get("title") or pid),
                url=url,
                size=max(0, size),
                sha256=sha256,
                sig=sig,
                description=str(entry.get("description") or ""),
            )
        )
    return packages


def _fetch_json(url: str) -> dict:
    resp = requests.get(url, timeout=TIMEOUT, headers={"Cache-Control": "no-cache"})
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError("manifest is not a JSON object")
    return data


def _fetch_raw(url: str) -> bytes:
    """Fetch the exact bytes served, for signature verification.

    The signature covers the *bytes*, not a re-serialisation, so the raw body is
    what gets verified.
    """
    resp = requests.get(url, timeout=TIMEOUT, headers={"Cache-Control": "no-cache"})
    resp.raise_for_status()
    return resp.content


def fetch_latest() -> tuple[Optional[UpdateInfo], bytes, str]:
    """Fetch the manifest.

    Returns ``(info, raw_bytes, error)``.  ``info`` is None unless the manifest
    parsed *and* parsed into a usable descriptor; the caller still has to verify
    the signature over ``raw_bytes`` before trusting it.  On any network or
    parse failure ``error`` explains why and is safe to show to the user.
    """
    url = update_config.manifest_url()
    if not url:
        return None, b"", "not_configured"
    try:
        raw = _fetch_raw(url)
    except requests.RequestException as exc:
        return None, b"", f"network: {exc}"
    except Exception as exc:
        return None, b"", f"error: {exc}"
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, raw, f"invalid JSON: {exc}"
    info = _parse_update(data)
    if info is None:
        return None, raw, "manifest missing required fields"
    return info, raw, ""


def fetch_content_packages() -> tuple[list[ContentPackage], str]:
    """Fetch the optional content manifest. Returns ``(packages, error)``."""
    url = update_config.content_manifest_url()
    if not url:
        return [], "not_configured"
    try:
        data = _fetch_json(url)
    except requests.RequestException as exc:
        return [], f"network: {exc}"
    except Exception as exc:
        return [], f"error: {exc}"
    return _parse_content(data), ""

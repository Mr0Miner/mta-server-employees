"""On-demand content packages.

The core build ships without Playwright (its bundled ``node.exe`` alone is
~89 MB).  Auto-Sync needs it, so it is offered as a downloadable content
package the first time the user reaches for that feature.

Packages are installed into the directory the Playwright driver already looks
in, so :mod:`auto_sync_service` keeps working without modification.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable, Optional

from updates import update_apply
from updates import update_download
from updates import update_manifest
from updates import update_verify

# Where the Playwright driver expects browsers.  auto_sync_service resolves the
# same location, so anything installed here is picked up with no further wiring.
PLAYWRIGHT_BROWSERS_DIRNAME = "ms-playwright"

# Marker written after a successful install so we do not re-download every time.
_STAMP_SUFFIX = ".mta-installed"


def content_dir(package_id: str) -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "MTA Employees", "content", package_id)


def playwright_browsers_dir() -> str:
    """The path PLAYWRIGHT_BROWSERS_PATH should point at once installed."""
    return os.path.join(content_dir("playwright"), PLAYWRIGHT_BROWSERS_DIRNAME)


def _stamp_path(package_id: str) -> str:
    return os.path.join(content_dir(package_id), _STAMP_SUFFIX)


def is_installed(package_id: str) -> bool:
    """True when the package is present and its marker exists."""
    stamp = _stamp_path(package_id)
    if not os.path.isfile(stamp):
        return False
    return os.path.isdir(content_dir(package_id))


def playwright_available() -> bool:
    """True when a browser the Auto-Sync feature can drive is usable.

    Checks the system Chrome/Edge channels first, because the app drives those
    directly and they need no download at all.
    """
    if os.path.isdir(playwright_browsers_dir()):
        return True
    return _system_browser_installed()


def _system_browser_installed() -> bool:
    """True when Chrome or Edge is present — Playwright can drive those."""
    candidates = [
        # Edge
        os.path.join(
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            "Microsoft", "Edge", "Application", "msedge.exe",
        ),
        os.path.join(
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            "Microsoft", "Edge", "Application", "msedge.exe",
        ),
        # Chrome
        os.path.join(
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            "Google", "Chrome", "Application", "chrome.exe",
        ),
        os.path.join(
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            "Google", "Chrome", "Application", "chrome.exe",
        ),
        os.path.join(
            os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"
        ),
    ]
    return any(path and os.path.isfile(path) for path in candidates)


def activate_playwright_path() -> None:
    """Point Playwright at the installed package, if we have one.

    Safe to call unconditionally: a no-op when the package is absent or a system
    browser will be used instead.
    """
    directory = playwright_browsers_dir()
    if os.path.isdir(directory) and not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = directory


@dataclass
class InstallResult:
    ok: bool
    error: str = ""


def install_package(
    package: update_manifest.ContentPackage,
    on_progress: Optional[Callable[[int, int], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> InstallResult:
    """Download, verify and install a content package.

    Verification is fail-closed and happens in two steps.  The package's own
    signature is checked *before* anything is downloaded, because the content
    manifest is untrusted input — a hash from it would otherwise be checked
    against itself.  The downloaded file is then hashed against the digest that
    signature covered.
    """
    try:
        update_verify.verify_content_package(package)
    except update_verify.VerificationError as exc:
        return InstallResult(ok=False, error=str(exc))

    try:
        archive = update_download.download(
            package.url,
            filename=f"{package.id}.zip",
            on_progress=on_progress,
            should_cancel=should_cancel,
            expected_size=package.size,
        )
    except update_download.DownloadError as exc:
        return InstallResult(ok=False, error=str(exc))

    try:
        update_verify.verify_file(archive, package.sha256)
    except update_verify.VerificationError as exc:
        _remove_quietly(archive)
        return InstallResult(ok=False, error=str(exc))

    dest = content_dir(package.id)
    try:
        update_apply.install_content_package(archive, dest)
    except update_apply.ApplyError as exc:
        return InstallResult(ok=False, error=str(exc))
    finally:
        _remove_quietly(archive)

    try:
        with open(_stamp_path(package.id), "w", encoding="utf-8") as handle:
            handle.write("1\n")
    except OSError:
        pass

    if package.id == "playwright":
        activate_playwright_path()
    return InstallResult(ok=True)


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass

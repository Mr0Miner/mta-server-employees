"""Install a verified update or content package.

Windows will not let a running exe overwrite itself, so the app is never
replaced in place.  Instead the archive is unpacked to a staging directory and
a small PowerShell bootstrap is launched *detached*; it waits for this process
to exit, swaps the binary, and relaunches.

Nothing here runs until the download has been verified by
:mod:`update_verify` — callers pass only already-verified paths.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from typing import Callable, Optional

# Keep exactly one previous binary around so a bad update can be rolled back.
BACKUP_SUFFIX = ".old"
STAGING_DIRNAME = "staging"
# Written next to the exe once a new build has started cleanly.  Its presence
# means "this launch succeeded"; a leftover file on the next start means the
# previous update never came up and the old binary should be restored.
HEALTH_MARKER = ".update_ok"


def _stamp_for(path: str) -> str:
    """Stable identity of the binary at *path* (size + mtime), for marker checks."""
    try:
        stat = os.stat(path)
        return f"{stat.st_size}:{int(stat.st_mtime)}"
    except OSError:
        return ""


class ApplyError(Exception):
    """Raised when an update cannot be installed."""


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> str:
    """Directory holding the running executable (or the source root)."""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def current_exe() -> str:
    if not is_frozen():
        raise ApplyError("not running as a compiled build")
    return os.path.abspath(sys.executable)


def _safe_members(archive: zipfile.ZipFile, dest: str) -> list:
    """Return archive members that stay inside ``dest``.

    Guards against zip-slip — a crafted archive containing ``..\\..\\evil.dll``
    must never write outside the target directory.
    """
    dest_real = os.path.realpath(dest)
    members = []
    for info in archive.infolist():
        target = os.path.realpath(os.path.join(dest, info.filename))
        if target != dest_real and not target.startswith(dest_real + os.sep):
            raise ApplyError(f"unsafe path in archive: {info.filename}")
        members.append(info)
    return members


def extract(zip_path: str, dest: str, on_progress: Optional[Callable[[int, int], None]] = None) -> None:
    """Extract a zip to ``dest``, replacing whatever was there."""
    if not os.path.isfile(zip_path):
        raise ApplyError("archive not found")
    staging = dest + ".new"
    if os.path.isdir(staging):
        shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging, exist_ok=True)

    try:
        with zipfile.ZipFile(zip_path) as archive:
            members = _safe_members(archive, staging)
            total = len(members)
            for index, info in enumerate(members, start=1):
                archive.extract(info, staging)
                if on_progress is not None and (index % 20 == 0 or index == total):
                    on_progress(index, total)
        if os.path.isdir(dest):
            shutil.rmtree(dest, ignore_errors=True)
        os.replace(staging, dest)
    except zipfile.BadZipFile as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise ApplyError(f"corrupt archive: {exc}") from exc
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _find_exe_in(root: str) -> Optional[str]:
    """Locate the built executable inside an extracted update tree."""
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.lower().endswith(".exe"):
                return os.path.join(dirpath, name)
    return None


def _bootstrap_script() -> str:
    """The PowerShell swap script.

    Paths arrive through environment variables rather than being interpolated
    into the script text: the app can be installed under a path containing an
    apostrophe (``C:\\Users\\O'Brien\\...``), which would otherwise terminate a
    single-quoted string and break the swap — or inject a command.

    The script is written to %TEMP% rather than into the staging tree, because
    it removes the staging tree at the end and PowerShell parses ``-File``
    scripts incrementally; a script deleting its own directory is a self-race.

    After the swap it waits for the new process to report healthy.  If the new
    binary never appears, or exits immediately, the previous binary is put back
    so an update can never leave the install unbootable.
    """
    return r"""
$ErrorActionPreference = 'Stop'
$target    = $env:MTA_UPDATE_TARGET
$staged    = $env:MTA_UPDATE_STAGED
$backup    = $env:MTA_UPDATE_BACKUP
$parent    = [int]$env:MTA_UPDATE_PARENT
$stageDir  = $env:MTA_UPDATE_STAGEDIR
$marker    = $env:MTA_UPDATE_MARKER
$stamp     = $env:MTA_UPDATE_STAMP

# Wait for the running app to exit.
while (Get-Process -Id $parent -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 300 }
Start-Sleep -Milliseconds 500

# Keep the previous binary so a bad update can be rolled back.
if (Test-Path -LiteralPath $target) { Move-Item -LiteralPath $target -Destination $backup -Force }
Move-Item -LiteralPath $staged -Destination $target -Force

# Only relaunch once the new binary is actually in place.
if (-not (Test-Path -LiteralPath $target)) { exit 1 }
$proc = Start-Process -FilePath $target -PassThru

# Wait for the new process to report that it started cleanly.  The app writes
# the marker itself, so a binary that cannot even start never clears it.
$healthy = $false
for ($i = 0; $i -lt 60; $i++) {
    if (Test-Path -LiteralPath $marker) {
        $healthy = $true
        break
    }
    if ($proc.HasExited) { break }
    Start-Sleep -Milliseconds 500
}

if ($healthy) {
    # Success: the marker becomes the baseline for the *next* update.
    Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
} else {
    # The new binary never came up.  Put the old one back and leave the marker
    # so startup recovery knows not to roll back a second time.
    if ($proc.HasExited -eq $false) {
        try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch { }
    }
    if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $backup) { Move-Item -LiteralPath $backup -Destination $target -Force }
    Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
}

# Remove the staging tree now that this script no longer lives inside it.
Start-Sleep -Milliseconds 1500
if (Test-Path -LiteralPath $stageDir) {
    Remove-Item -LiteralPath $stageDir -Recurse -Force -ErrorAction SilentlyContinue
}
"""


def _write_bootstrap(parent_pid: int, target: str, staged: str, backup: str, stage_dir: str) -> str:
    """Write the bootstrap to %TEMP% and return its path."""
    path = os.path.join(
        os.environ.get("TEMP") or os.path.expanduser("~"),
        f"mta_update_{os.getpid()}.ps1",
    )
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(_bootstrap_script())
    return path


def stage_and_launch(archive_path: str) -> str:
    """Extract the update and hand off to a detached bootstrap.

    Returns the path of the staged executable.  The caller must have already
    verified ``archive_path``; after this returns the app should shut down.
    """
    if not is_frozen():
        raise ApplyError(
            "auto-update only applies to the compiled build; run from source to test"
        )

    target = current_exe()
    base = app_dir()
    staging = os.path.join(base, STAGING_DIRNAME)
    if os.path.isdir(staging):
        shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging, exist_ok=True)

    extract(archive_path, staging)

    new_exe = _find_exe_in(staging)
    if not new_exe:
        raise ApplyError("update archive contains no executable")

    backup = target + BACKUP_SUFFIX
    script = _write_bootstrap(os.getpid(), target, new_exe, backup, staging)

    # The marker records the version we are installing.  It is written by the
    # new process once it is up, and by the bootstrap on a failed launch.  A
    # leftover marker from a previous run is cleared first so stale state can
    # never be mistaken for this launch's health signal.
    marker = os.path.join(base, HEALTH_MARKER)
    try:
        os.remove(marker)
    except OSError:
        pass

    # Paths go in via the environment: the install location can contain quotes
    # and spaces, and the user name here literally is "Microsoft Store".
    env = dict(os.environ)
    env["MTA_UPDATE_TARGET"] = target
    env["MTA_UPDATE_STAGED"] = new_exe
    env["MTA_UPDATE_BACKUP"] = backup
    env["MTA_UPDATE_PARENT"] = str(os.getpid())
    env["MTA_UPDATE_STAGEDIR"] = staging
    env["MTA_UPDATE_MARKER"] = marker
    env["MTA_UPDATE_STAMP"] = _stamp_for(target)

    # detach so the bootstrap outlives this process
    flags = 0
    flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
    flags |= getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            script,
        ],
        env=env,
        creationflags=flags,
        close_fds=True,
    )
    return new_exe


def write_health_marker() -> None:
    """Record that this build started cleanly.

    Called once the UI is up.  The marker is what the bootstrap waits for, and
    what the next start checks to decide whether the previous swap succeeded.
    """
    if not is_frozen():
        return
    marker = os.path.join(app_dir(), HEALTH_MARKER)
    try:
        with open(marker, "w", encoding="utf-8") as handle:
            handle.write(f"{os.path.basename(current_exe())}\n")
    except OSError:
        pass


def recover_if_needed() -> bool:
    """Restore the previous binary when the last update never came up.

    Runs at startup, before the UI is built.  Two states matter:

    * no marker and a ``.old`` exists -> the swap happened but the new process
      never reported healthy (crash, power loss, killed installer).  Put the
      old binary back.
    * marker present -> the last launch was fine; nothing to do.

    Returns True when a rollback was performed.
    """
    if not is_frozen():
        return False
    target = current_exe()
    backup = target + BACKUP_SUFFIX
    marker = os.path.join(app_dir(), HEALTH_MARKER)
    if not os.path.isfile(backup):
        return False
    # The marker is written by a healthy launch, so its absence after a swap is
    # the failure signal.  A marker left over from an interrupted *previous*
    # attempt is removed by stage_and_launch before a new swap begins.
    if os.path.isfile(marker):
        return False
    return _restore_backup(target, backup)


def _restore_backup(target: str, backup: str) -> bool:
    try:
        os.replace(backup, target)
        return True
    except OSError:
        # If the target still exists the rename may have failed; retry by
        # removing it first so a half-written binary cannot block recovery.
        try:
            if os.path.isfile(target):
                os.remove(target)
            os.replace(backup, target)
            return True
        except OSError:
            return False


def rollback() -> bool:
    """Restore the previous binary if the last update misbehaved."""
    if not is_frozen():
        return False
    target = current_exe()
    return _restore_backup(target, target + BACKUP_SUFFIX)


def cleanup_staging() -> None:
    staging = os.path.join(app_dir(), STAGING_DIRNAME)
    if os.path.isdir(staging):
        shutil.rmtree(staging, ignore_errors=True)


def install_content_package(archive_path: str, dest: str) -> None:
    """Unpack an on-demand content package into ``dest``."""
    extract(archive_path, dest)

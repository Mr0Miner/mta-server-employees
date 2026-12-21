"""Resumable download of update and content payloads.

Downloads stream to a ``.part`` file so an interrupted transfer can be resumed
with a Range request instead of starting over.  The ``.part`` file is only
renamed into place once the transfer completes, so a partial file is never
mistaken for a finished one.

Progress is reported through a callback invoked from the worker thread; the UI
is responsible for marshalling to the Tk thread.
"""

from __future__ import annotations

import os
import time
from typing import Callable, Optional

import requests

from updates import update_config

CHUNK = 256 * 1024
MAX_RETRIES = 3
TIMEOUT = 30
RETRY_BACKOFF_S = 2.0


class DownloadError(Exception):
    """Raised when a download cannot be completed."""


class DownloadCancelled(DownloadError):
    """Raised when the user cancels a download in progress."""


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _content_range_start(response: requests.Response) -> Optional[int]:
    """Parse the start offset out of a ``Content-Range: bytes N-M/L`` header."""
    header = (response.headers.get("Content-Range") or "").strip()
    if not header.lower().startswith("bytes"):
        return None
    spec = header[len("bytes"):].strip()
    # spec looks like "2359296-4194303/4194304"
    span = spec.split("/", 1)[0].strip()
    start = span.split("-", 1)[0].strip()
    try:
        return int(start)
    except ValueError:
        return None


def download_dir() -> str:
    """Directory for in-progress and completed downloads."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "MTA Employees", "downloads")
    os.makedirs(path, exist_ok=True)
    return path


def _target_path(url: str, filename: str | None = None) -> str:
    if filename:
        safe = os.path.basename(filename)
    else:
        safe = os.path.basename(url.split("?")[0]) or "download.bin"
    return os.path.join(download_dir(), safe)


def _existing_partial(path: str) -> tuple[Optional[dict], int]:
    """Return (headers, already_downloaded) for resuming, given the .part path.

    A cached ETag/Last-Modified is echoed back as If-Range so the server
    restarts the transfer if the remote object changed underneath us.
    """
    meta = path + ".meta"
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        if os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass
        return None, 0
    done = os.path.getsize(path)
    headers = {"Range": f"bytes={done}-"}
    try:
        with open(meta, "r", encoding="utf-8") as handle:
            saved = handle.read().strip()
        if saved:
            headers["If-Range"] = saved
    except OSError:
        pass
    return headers, done


def _write_meta(part_path: str, response: requests.Response) -> None:
    """Persist the validator used to resume later."""
    validator = response.headers.get("ETag") or response.headers.get("Last-Modified") or ""
    if not validator:
        return
    try:
        with open(part_path + ".meta", "w", encoding="utf-8") as handle:
            handle.write(validator)
    except OSError:
        pass


def download(
    url: str,
    filename: str | None = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
    expected_size: int = 0,
) -> str:
    """Download ``url`` to disk, resuming if possible. Returns the final path.

    ``on_progress(done, total)`` is called with byte counts.  ``should_cancel``
    is polled between chunks; raising from it aborts and cleans up the partial
    file only if nothing was previously downloaded.
    """
    if not url or not url.lower().startswith(("http://", "https://")):
        raise DownloadError("invalid download URL")

    path = _target_path(url, filename)
    part = path + ".part"

    last_error: Optional[Exception] = None
    for attempt in range(1, MAX_RETRIES + 1):
        if should_cancel is not None and should_cancel():
            raise DownloadCancelled("cancelled")
        try:
            headers, already = _existing_partial(part)
            with requests.get(
                url, headers=headers or {}, stream=True, timeout=TIMEOUT
            ) as response:
                if headers and response.status_code == 200:
                    # Server ignored the Range header — start over.
                    already = 0
                elif headers and response.status_code == 416:
                    # Range not satisfiable: we already hold at least the whole
                    # object.  Trust the local file only when it matches the size
                    # we were promised, otherwise the part is junk — drop it.
                    if os.path.isfile(part) and os.path.getsize(part) == expected_size and expected_size:
                        os.replace(part, path)
                        return path
                    try:
                        os.remove(part)
                    except OSError:
                        pass
                    _remove_quietly(part + ".meta")
                    continue
                elif response.status_code not in (200, 206):
                    raise DownloadError(f"server returned HTTP {response.status_code}")

                # A 206 must actually resume at the offset we asked for.  If it
                # starts at 0 the body is a full copy and appending would
                # corrupt the file.
                if already and response.status_code == 206:
                    start = _content_range_start(response)
                    if start is None or start != already:
                        already = 0
                        headers = None

                mode = "ab" if already else "wb"
                if not already:
                    _write_meta(part, response)

                total = expected_size or int(
                    response.headers.get("Content-Length") or 0
                ) + already

                with open(part, mode) as handle:
                    for chunk in response.iter_content(chunk_size=CHUNK):
                        if not chunk:
                            continue
                        if should_cancel is not None and should_cancel():
                            raise DownloadCancelled("cancelled")
                        handle.write(chunk)
                        already += len(chunk)
                        if on_progress is not None:
                            on_progress(already, total or 0)

            os.replace(part, path)
            _remove_quietly(part + ".meta")
            return path
        except DownloadCancelled:
            raise
        except DownloadError:
            raise
        except (requests.RequestException, OSError) as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_BACKOFF_S * attempt)

    raise DownloadError(f"download failed after {MAX_RETRIES} attempts: {last_error}")

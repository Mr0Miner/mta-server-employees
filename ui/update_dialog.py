"""Dialogs for checking, downloading and installing updates.

Follows the conventions used elsewhere in this app: ``tk.Toplevel`` with
``transient(parent)`` / ``grab_set()``, centred on first map, and every worker
thread result marshalled back onto the Tk thread with ``after(0, ...)``.
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from typing import Callable, Optional

import ttkbootstrap as ttk
from ttkbootstrap.constants import PRIMARY, SECONDARY, SUCCESS

from updates import content_packages
from updates import update_apply
from updates import update_config
from updates import update_download
from updates import update_manifest
from updates import update_verify
from core.i18n import I18n


def _center(window, width: int, height: int) -> None:
    window.update_idletasks()
    parent = window.master
    try:
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
    except Exception:
        px = py = 0
        pw = ph = 800
    x = px + max(0, (pw - width) // 2)
    y = py + max(0, (ph - height) // 2)
    window.geometry(f"{width}x{height}+{x}+{y}")


class UpdateDialog(tk.Toplevel):
    """Check for updates and drive the download/install flow."""

    def __init__(self, parent, i18n: I18n, on_exit_and_restart: Callable[[], None]):
        super().__init__(parent)
        self.i18n = i18n
        self.on_exit_and_restart = on_exit_and_restart
        self.info: Optional[update_manifest.UpdateInfo] = None
        self._archive: Optional[str] = None
        self._worker: Optional[threading.Thread] = None
        self._cancelled = False
        self._verified = False
        self._downloading = False
        self._destroyed = False

        self.title(self.i18n.t("update.title"))
        self.geometry("520x380")
        self.minsize(460, 340)
        self.transient(parent)
        self.grab_set()
        self.bind("<Map>", self._on_first_map)
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self._mandatory = False
        self._build()
        self.after(60, self._check)

    def _on_first_map(self, _event=None) -> None:
        self.unbind("<Map>")
        _center(self, 520, 380)

    def _settings(self):
        """App settings, or None when they cannot be loaded."""
        try:
            from core.app_settings import AppSettings

            return AppSettings()
        except Exception:
            return None

    def _on_cancel(self) -> None:
        """Close the dialog, unless the release is flagged mandatory.

        A mandatory release is a security/compatibility fix the app should not
        keep running without, so dismissing it is refused rather than silently
        allowed.
        """
        if getattr(self, "_mandatory", False):
            self._set_status(self.i18n.t("update.mandatory"))
            return
        self._cancelled = True
        try:
            self.destroy()
        except tk.TclError:
            pass

    # -- UI ----------------------------------------------------------------

    def _build(self) -> None:
        body = ttk.Frame(self, padding=18)
        body.pack(fill="both", expand=True)

        self.status_label = ttk.Label(
            body, text=self.i18n.t("update.checking"), font=("Segoe UI", 11)
        )
        self.status_label.pack(anchor="w")

        self.notes_label = ttk.Label(body, text="", wraplength=460, justify="left")
        self.notes_label.pack(anchor="w", pady=(10, 0))

        self.progress = ttk.Progressbar(body, mode="determinate", length=460)
        self.progress.pack(fill="x", pady=(16, 0))

        self.detail_label = ttk.Label(body, text="", font=("Segoe UI", 9))
        self.detail_label.pack(anchor="w", pady=(4, 0))

        self.spinner = ttk.Progressbar(body, mode="indeterminate", length=460)
        self.spinner.pack(fill="x", pady=(8, 0))
        self.spinner.pack_forget()

        self.buttons = ttk.Frame(body)
        self.buttons.pack(fill="x", side="bottom", pady=(16, 0))

        self.cancel_btn = ttk.Button(
            self.buttons, text=self.i18n.t("btn.close"), command=self._on_cancel
        )
        self.cancel_btn.pack(side="right")

        self.install_btn = ttk.Button(
            self.buttons,
            text=self.i18n.t("update.install_now"),
            command=self._on_install,
            state="disabled",
        )
        self.install_btn.pack(side="right", padx=(0, 8))

    def _post(self, fn) -> None:
        """Run ``fn`` on the Tk thread, dropping it if the dialog is gone.

        ``after()`` itself does not raise when a widget is destroyed — the
        callback raises later, on the Tk thread.  Checking the liveness flag
        here is what actually prevents a crash after the user closes the window.
        """
        if getattr(self, "_destroyed", False):
            return
        try:
            self.after(0, fn)
        except tk.TclError:
            pass

    def _set_status(self, text: str) -> None:
        self._post(lambda: self.status_label.configure(text=text))

    def _set_detail(self, text: str) -> None:
        self._post(lambda: self.detail_label.configure(text=text))

    def _set_notes(self, text: str) -> None:
        self._post(lambda: self.notes_label.configure(text=text))

    def _set_progress(self, value: float) -> None:
        self._post(lambda: self.progress.__setitem__("value", value))

    def _set_install_enabled(self, enabled: bool) -> None:
        self._post(
            lambda: self.install_btn.configure(
                state="normal" if enabled else "disabled"
            )
        )

    def _spin(self, on: bool) -> None:
        def _do():
            if on:
                self.spinner.pack(fill="x", pady=(8, 0))
                self.spinner.start(12)
            else:
                self.spinner.stop()
                self.spinner.pack_forget()

        self._post(_do)

    # -- Check -------------------------------------------------------------

    def _check(self) -> None:
        if not update_config.is_configured():
            self._set_status(self.i18n.t("update.not_configured"))
            return
        self._spin(True)
        threading.Thread(target=self._check_worker, daemon=True).start()

    def _check_worker(self) -> None:
        info, raw, error = update_manifest.fetch_latest()
        if error or info is None:
            self._spin(False)
            self._set_status(
                self.i18n.t("update.check_failed", error=error or "unknown")
            )
            return

        # Trust boundary: nothing is offered until the signature verifies.
        try:
            update_verify.verify_manifest(raw)
        except update_verify.VerificationError as exc:
            self._spin(False)
            self._set_status(self.i18n.t("update.verify_failed", error=str(exc)))
            return

        if not update_manifest.is_newer(info.version, update_config.current_version()):
            self._spin(False)
            self._set_status(
                self.i18n.t("update.up_to_date", version=update_config.current_version())
            )
            return

        # Replay protection: a signed manifest can be re-served at any time, so
        # refuse a release we have already acted on.  Without this an old,
        # already-installed build could be re-offered (and re-installed).
        settings = self._settings()
        if settings is not None and update_manifest.is_stale(
            info, settings.last_update_published_at
        ):
            self._spin(False)
            self._set_status(
                self.i18n.t("update.up_to_date", version=update_config.current_version())
            )
            return

        self._spin(False)
        self.info = info
        self._mandatory = bool(info.mandatory)
        self._set_status(self.i18n.t("update.available", version=info.version))
        if info.notes:
            self._set_notes(info.notes)
        # The download starts on its own; the button stays disabled until the
        # file is verified and ready, so a second worker can never race the
        # first one onto the same .part file.
        self._set_install_enabled(False)
        self._start_download(info)

    # -- Download ----------------------------------------------------------

    def _on_install(self) -> None:
        if self.info is None or self._downloading:
            return
        self._set_install_enabled(False)
        self._start_download(self.info)

    def _should_cancel(self) -> bool:
        return self._cancelled

    def _on_progress(self, done: int, total: int) -> None:
        pct = (done / total * 100.0) if total else 0.0
        self._set_progress(pct)
        if total:
            self._set_detail(
                self.i18n.t(
                    "update.progress",
                    mb=f"{done / (1024 * 1024):.1f}",
                    total=f"{total / (1024 * 1024):.1f}",
                )
            )

    def _start_download(self, info: update_manifest.UpdateInfo) -> None:
        if self._downloading:
            return
        self._downloading = True
        self._set_status(self.i18n.t("update.downloading"))
        self._set_install_enabled(False)
        self._cancelled = False
        self._worker = threading.Thread(
            target=self._download_worker, args=(info,), daemon=True
        )
        self._worker.start()

    def _download_worker(self, info: update_manifest.UpdateInfo) -> None:
        try:
            archive = update_download.download(
                info.url,
                filename="update.zip",
                on_progress=self._on_progress,
                should_cancel=self._should_cancel,
                expected_size=info.size,
            )
        except update_download.DownloadCancelled:
            self._downloading = False
            self._set_status(self.i18n.t("update.cancelled"))
            self._set_install_enabled(True)
            return
        except update_download.DownloadError as exc:
            self._downloading = False
            self._set_status(self.i18n.t("update.download_failed", error=str(exc)))
            self._set_install_enabled(True)
            return
        finally:
            if self._cancelled:
                self._downloading = False

        # Second half of the trust boundary: the bytes must match the hash we
        # signed.  A failure here leaves the installed build untouched.
        self._set_status(self.i18n.t("update.verifying"))
        self._set_progress(100)
        try:
            update_verify.verify_file(archive, info.sha256)
        except update_verify.VerificationError as exc:
            self._downloading = False
            self._cleanup(archive)
            self._set_status(self.i18n.t("update.verify_failed", error=str(exc)))
            self._set_install_enabled(True)
            return

        self._downloading = False
        self._archive = archive
        self._verified = True
        self._set_status(self.i18n.t("update.ready_to_install", version=info.version))
        self._prompt_install()

    def _cleanup(self, path: str) -> None:
        try:
            os.remove(path)
        except OSError:
            pass

    def _prompt_install(self) -> None:
        from ui.notification import ask_confirm

        def _ask():
            try:
                if not self.winfo_exists():
                    return
            except tk.TclError:
                return
            ok = ask_confirm(
                self,
                self.i18n.t("update.install_title"),
                self.i18n.t("update.install_confirm", version=self.info.version),
            )
            if ok:
                self._install_now()
            else:
                self._set_status(self.i18n.t("update.downloaded_later"))

        self.after(0, _ask)

    def _install_now(self) -> None:
        """Hand off to the bootstrap, then close the app cleanly."""
        archive = self._archive
        if not archive:
            self._set_status(self.i18n.t("update.install_failed", error="no archive"))
            return
        # Re-hash right before handing over.  The file sits in a user-writable
        # directory between the download-time check and this moment, so a local
        # swap in that window would otherwise be installed on the strength of
        # the earlier verification.
        try:
            update_verify.verify_file(archive, self.info.sha256)
        except update_verify.VerificationError as exc:
            self._cleanup(archive)
            self._archive = None
            self._set_status(self.i18n.t("update.verify_failed", error=str(exc)))
            return
        try:
            update_apply.stage_and_launch(archive)
        except update_apply.ApplyError as exc:
            self._set_status(self.i18n.t("update.install_failed", error=str(exc)))
            return
        # Record the release we are installing.  The new build reads this on its
        # next start, which is what stops a re-served manifest from being offered
        # (and installed) again.  Written before shutdown so a crash during the
        # swap still counts as "seen".
        settings = self._settings()
        if settings is not None:
            try:
                settings.last_update_version = self.info.version
                settings.last_update_published_at = self.info.published_at
            except Exception:
                pass
        self._cancelled = True
        self.on_exit_and_restart()

    def destroy(self) -> None:
        # Stop the worker before the widgets go away: the download polls
        # _cancelled between chunks, so it unwinds instead of calling after()
        # on a dead window for the rest of the transfer.
        self._cancelled = True
        self._destroyed = True
        try:
            super().destroy()
        except tk.TclError:
            pass


class ContentPackageDialog(tk.Toplevel):
    """Offer an on-demand content package (e.g. the Playwright browser)."""

    def __init__(
        self,
        parent,
        i18n: I18n,
        package: update_manifest.ContentPackage,
        on_done: Optional[Callable[[bool], None]] = None,
    ):
        super().__init__(parent)
        self.i18n = i18n
        self.package = package
        self.on_done = on_done
        self._cancelled = False
        self._closed = False
        self._destroyed = False
        self._download_started = False

        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.title(self.i18n.t("content.title"))
        self.geometry("480x260")
        self.resizable=(False, False)
        self.transient(parent)
        self.grab_set()
        self.bind("<Map>", self._on_first_map)
        self._build()
        self.after(80, self._start)

    def _on_first_map(self, _event=None) -> None:
        self.unbind("<Map>")
        _center(self, 480, 260)

    def _build(self) -> None:
        body = ttk.Frame(self, padding=18)
        body.pack(fill="both", expand=True)

        ttk.Label(
            body,
            text=self.i18n.t("content.need", title=self.package.title),
            wraplength=440,
            justify="left",
        ).pack(anchor="w")
        ttk.Label(
            body,
            text=self.i18n.t("content.size", size=f"{self.package.size_mb:.0f}"),
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(8, 0))

        self.progress = ttk.Progressbar(body, mode="determinate", length=440)
        self.progress.pack(fill="x", pady=(14, 0))

        self.status = ttk.Label(body, text=self.i18n.t("content.preparing"))
        self.status.pack(anchor="w", pady=(8, 0))

        btn_row = ttk.Frame(body)
        btn_row.pack(fill="x", side="bottom", pady=(14, 0))
        ttk.Button(
            btn_row, text=self.i18n.t("btn.cancel"), command=self._on_cancel
        ).pack(side="right")

    def _post(self, fn) -> None:
        if self._destroyed:
            return
        try:
            self.after(0, fn)
        except tk.TclError:
            pass

    def _set_status(self, text: str) -> None:
        self._post(lambda: self.status.configure(text=text))

    def _set_progress(self, value: float) -> None:
        self._post(lambda: self.progress.__setitem__("value", value))

    def _start(self) -> None:
        self._download_started = True
        threading.Thread(target=self._worker, daemon=True).start()

    def _on_progress(self, done: int, total: int) -> None:
        if total:
            self._set_progress(done / total * 100.0)

    def _worker(self) -> None:
        self._set_status(self.i18n.t("content.downloading"))
        result = content_packages.install_package(
            self.package,
            on_progress=self._on_progress,
            should_cancel=lambda: self._cancelled,
        )
        if result.ok:
            self._set_status(self.i18n.t("content.done"))
        else:
            self._set_status(
                self.i18n.t("content.failed", error=result.error)
                if not self._cancelled
                else self.i18n.t("content.cancelled")
            )

        def _finish():
            if self._closed or self._destroyed:
                return
            self._closed = True
            if self.on_done is not None:
                self.on_done(result.ok)
            self._destroyed = True
            try:
                self.destroy()
            except tk.TclError:
                pass

        self._post(_finish)

    def _on_cancel(self) -> None:
        """Cancel button or window close — both must stop the download."""
        if self._closed:
            return
        self._cancelled = True
        self._set_status(self.i18n.t("content.cancelling"))
        if not self._download_started:
            # Nothing is running, so close straight away.
            self._closed = True
            if self.on_done is not None:
                self.on_done(False)
            self._destroyed = True
            try:
                self.destroy()
            except tk.TclError:
                pass


def ensure_package_installed(parent, i18n: I18n, package_id: str) -> bool:
    """Ensure a content package is present, prompting the user if needed.

    Returns True when the package is available (already installed, or the user
    just installed it) and the calling feature may proceed.
    """
    if package_id == "playwright" and content_packages.playwright_available():
        content_packages.activate_playwright_path()
        return True
    if content_packages.is_installed(package_id):
        return True

    # Fetch the manifest on a worker thread behind a small progress window:
    # doing the request on the Tk thread would freeze the app for the length of
    # the network timeout on every Auto-Sync press.
    holder: dict = {"package": None, "installed": False}
    done = threading.Event()

    def _fetch() -> None:
        packages, _error = update_manifest.fetch_content_packages()
        holder["package"] = next((p for p in packages if p.id == package_id), None)
        done.set()

    threading.Thread(target=_fetch, daemon=True).start()

    progress = _PendingDownloadDialog(parent, i18n)

    def _poll() -> None:
        if not done.is_set():
            parent.after(120, _poll)
            return
        progress.destroy()
        package = holder["package"]
        if package is not None:
            # The install runs only once the manifest fetch completes, so the
            # install result has to come back through the same holder — the
            # function's return value used to be dropped, which made this always
            # report False and blocked Auto-Sync on machines with no system
            # browser even after a successful download.
            holder["installed"] = _run_content_dialog(parent, i18n, package)

    parent.after(120, _poll)
    parent.wait_window(progress)
    if holder.get("installed"):
        # The marker is written by install_package; re-activate the path so the
        # feature that follows finds the freshly installed component.
        try:
            content_packages.activate_playwright_path()
        except Exception:
            pass
    return bool(holder.get("installed"))


def _run_content_dialog(parent, i18n: I18n, package) -> bool:
    """Open the install dialog and block until the user finishes with it."""
    result: dict = {"ok": False}

    def _on_done(ok: bool) -> None:
        result["ok"] = ok

    dialog = ContentPackageDialog(parent, i18n, package, on_done=_on_done)
    parent.wait_window(dialog)
    return bool(result["ok"])


class _PendingDownloadDialog(tk.Toplevel):
    """Small 'contacting server' window shown while the manifest is fetched."""

    def __init__(self, parent, i18n: I18n):
        super().__init__(parent)
        self.withdraw()
        self._fetching = True
        self.title(i18n.t("content.title"))
        ttk.Label(self, text=i18n.t("content.preparing")).pack(padx=20, pady=20)
        ttk.Progressbar(self, mode="indeterminate", length=220).pack(padx=20, pady=(0, 20))
        self.after(150, self._tick)

    def _tick(self) -> None:
        if not self._fetching:
            return
        try:
            for child in self.winfo_children():
                if isinstance(child, ttk.Progressbar):
                    child.start(12)
            self.update_idletasks()
        except tk.TclError:
            return
        self.after(150, self._tick)

    def destroy(self) -> None:
        self._fetching = False
        try:
            super().destroy()
        except tk.TclError:
            pass

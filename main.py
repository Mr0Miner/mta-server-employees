"""Employee Management System - Entry point.

Usage:
  python main.py
"""

from dotenv import load_dotenv

load_dotenv()

from ui.app import EmployeeManagementApp


def _check_for_updates(app=None):
    """Silently check for a newer release in the background.

    Never blocks startup and never installs anything on its own — it only
    surfaces a notification so the user can choose in Settings → Updates.
    Any failure is swallowed: update checking must not break the app.
    """
    import threading

    def _worker() -> None:
        try:
            from updates import update_config
            from updates import update_manifest
            from updates import update_verify

            if not update_config.is_configured():
                return
            info, raw, error = update_manifest.fetch_latest()
            if error or info is None:
                return
            # Fail closed: an unverified manifest is never advertised.
            update_verify.verify_manifest(raw)
            if not update_manifest.is_newer(info.version, update_config.current_version()):
                return
            _notify_update_available(app, info.version)
        except Exception:
            return

    threading.Thread(target=_worker, daemon=True).start()


def _notify_update_available(app, version: str) -> None:
    """Surface an available update via the in-app toast, on the Tk thread."""
    def _show() -> None:
        try:
            from ui.notification import show_notification

            show_notification(
                "info",
                title="MTA Employees",
                message=f"Version {version} is available — see Settings → Updates.",
            )
        except Exception:
            pass

    try:
        if app is not None and getattr(app, "root", None) is not None:
            app.root.after(0, _show)
        else:
            _show()
    except Exception:
        pass


def main():
    app = EmployeeManagementApp()

    # Silent background update check — never blocks startup, never self-installs.
    _check_for_updates(app)

    app.run()


if __name__ == "__main__":
    main()

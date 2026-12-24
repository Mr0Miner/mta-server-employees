import ttkbootstrap as ttk

from core.app_settings import AppSettings
from services.backup_service import BackupService
from services.payroll_service import PayrollService
from core.database import Database
from services.employee_service import EmployeeService
from core.i18n import I18n
from services.shift_service import ShiftService
from core.theme_manager import ThemeManager
from ui.dashboard_tab import DashboardTab
from ui.employees_tab import EmployeesTab
from ui.logs_tab import LogsTab
from ui.messages_tab import MessagesTab
from ui.payroll_tab import PayrollTab
from ui.notification import init_notifications
from ui.settings_tab import SettingsTab
from ui.shift_tab import ShiftTab

try:
    from mobile.mobile_shift_service import MobileShiftService
    from mobile.mobile_shift_server import MobileShiftServer
except Exception:
    MobileShiftService = None  # type: ignore
    MobileShiftServer = None  # type: ignore


class EmployeeManagementApp:
    TAB_KEYS = ["tab.dashboard", "tab.employees", "tab.shifts", "tab.payroll", "tab.logs", "tab.messages", "tab.settings"]

    def __init__(self):
        self.settings = AppSettings()
        self.i18n = I18n(self.settings)

        self.root = ttk.Window(
            title=self.i18n.t("app.title"),
            themename="litera",
            size=(1100, 720),
            resizable=(True, True),
        )
        try:
            import pathlib as _pl
            import tkinter as _tk
            _here = _pl.Path(__file__).resolve().parents[1] / "assets"
            _ico = _here / "icon.ico"
            _png = _here / "icon.png"
            if _ico.exists():
                try:
                    self.root.iconbitmap(str(_ico))
                except Exception:
                    pass
            if _png.exists():
                try:
                    _img = _tk.PhotoImage(file=str(_png))
                    self.root.iconphoto(True, _img)
                    self._app_icon_img = _img
                except Exception:
                    pass
            elif _ico.exists():
                try:
                    _img2 = _tk.PhotoImage(file=str(_ico))
                    self.root.iconphoto(True, _img2)
                    self._app_icon_img = _img2
                except Exception:
                    pass
        except Exception:
            pass

        self.db = Database()
        self.service = EmployeeService(self.db)
        self.shift_service = ShiftService(self.db)
        self.payroll_service = PayrollService(self.db, self.settings)

        # Initialize custom locations from settings
        from core.constants import set_custom_locations
        set_custom_locations(self.settings.custom_locations)
        # Load custom rank names for dashboard rename feature
        try:
            from core.constants import set_custom_rank_names as _set_ranks
            _set_ranks(self.settings.custom_rank_names)
        except Exception:
            pass
        self.backup_service = BackupService(self.db)
        self.theme_manager = ThemeManager(self.root.style, self.settings, self.i18n)
        self.theme_manager.apply_theme()

        # Clipboard fix: ensure Ctrl+V/C/X/A + right-click Paste work everywhere
        # (some Tk/ttkbootstrap builds miss Entry class bindings on Settings fields).
        try:
            from ui.paste_fix import install_global_paste_bindings
            install_global_paste_bindings(self.root)
        except Exception:
            pass

        # Central notification system (overlay on the main window).
        self.notification_manager = init_notifications(self.root, self.i18n)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=8)

        self.frames = {}
        for key in self.TAB_KEYS:
            frame = ttk.Frame(self.notebook)
            self.notebook.add(frame, text=self.i18n.t(key))
            self.frames[key] = frame

        self.dashboard_tab = DashboardTab(self.frames["tab.dashboard"], self.service, self.i18n, settings=self.settings)
        self.employees_tab = EmployeesTab(
            self.frames["tab.employees"],
            self.service,
            self.i18n,
            self.refresh_all,
        )
        self.shift_tab = ShiftTab(
            self.frames["tab.shifts"],
            self.service,
            self.shift_service,
            self.i18n,
            self.refresh_all,
            settings=self.settings,
            root=self.root,
        )
        self.payroll_tab = PayrollTab(
            self.frames["tab.payroll"],
            self.payroll_service,
            self.i18n,
            settings=self.settings,
            root=self.root,
        )
        self.messages_tab = MessagesTab(
            self.frames["tab.messages"],
            self.i18n,
            self.refresh_all,
            settings=self.settings,
            root=self.root,
        )

        # Mobile Shift Management — HTTP server + lock service (best-effort)
        self.mobile_service = None
        self.mobile_server = None
        self.mobile_url: str = ""
        if MobileShiftService is not None and MobileShiftServer is not None:
            try:
                self.mobile_service = MobileShiftService(self.db)
                self.mobile_server = MobileShiftServer(
                    self.db, self.service, self.shift_service, self.mobile_service, port=8765
                )
                # No explicit bind_host: the server picks the LAN IP so phones on
                # the same Wi-Fi can reach it, falling back to loopback.
                self.mobile_url = self.mobile_server.start()
                # Inject into ShiftTab so it can lock/unlock + show links
                try:
                    self.shift_tab.attach_mobile_services(self.mobile_service, self.mobile_server)
                except Exception:
                    pass
            except Exception as exc:
                print(f"[mobile] Failed to start mobile server: {exc}")
                self.mobile_service = None
                self.mobile_server = None
        self.logs_tab = LogsTab(self.frames["tab.logs"], self.service, self.i18n)
        self.settings_tab = SettingsTab(
            self.frames["tab.settings"],
            self.theme_manager,
            self.i18n,
            self.backup_service,
            self.refresh_all,
            settings=self.settings,
        )

        self.i18n.on_change(self.apply_language)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Show onboarding tutorial if this is first launch.  Defer until the
        # root window is actually visible (after the event loop starts) so the
        # dim overlay and tutorial card realize correctly instead of showing a
        # black ghost screen that only fixes itself on minimize/restore.
        self.root.after_idle(self._show_onboarding_if_needed)

    def _show_onboarding_if_needed(self) -> None:
        """Check if onboarding should be shown and display tutorial."""
        try:
            from ui.onboarding_dialog import OnboardingDialog
            settings = self.settings

            if not settings.onboarding_completed:
                # First launch: ask for the language before showing the tour.
                if settings.language not in ("en", "fa"):
                    self._prompt_language()
                dialog = OnboardingDialog(
                    parent=self.root,
                    i18n=self.i18n,
                    on_complete=self._onboarding_completed,
                    settings=settings,
                )
                dialog.show()
        except Exception:
            pass

    def _prompt_language(self) -> None:
        """Ask the user to choose the application language (en/fa)."""
        import tkinter as tk
        from ttkbootstrap import ttk as tbttk

        title = self.i18n.t("lang.prompt")
        result = {"choice": None}

        dlg = tk.Toplevel(self.root)
        dlg.title(title)
        dlg.geometry("360x110")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()

        outer = tk.Frame(dlg, padx=20, pady=14)
        outer.pack()
        tk.Label(outer, text=title, font=("Segoe UI", 12, "bold")).pack()
        tk.Label(outer, text=self.i18n.t("lang.prompt_hint"), font=("Segoe UI", 10)).pack(pady=4)

        btns = tk.Frame(outer)
        btns.pack(pady=10)
        for lang in ("en", "fa"):
            def make_choice(l):
                return lambda: (result.__setitem__("choice", l), dlg.destroy())
            tbttk.Button(btns, text=self.i18n.t(f"lang.{l}"), command=make_choice(l)).pack(side="left", padx=10)

        self.root.wait_window(dlg)

        choice = result["choice"]
        if choice is not None:
            try:
                self.i18n.set_language(choice)
            except Exception:
                pass

    def _onboarding_completed(self) -> None:
        """Callback when user finishes onboarding."""
        try:
            settings = self.settings
            settings.onboarding_completed = True
            # Ask if the user wants to open Settings (e.g., to rename tabs).
            from ui.notification import ask_confirm
            want_settings = ask_confirm(
                self.root,
                self.i18n.t("settings.prompt"),
                self.i18n.t("settings.prompt_hint"),
            )
            if want_settings:
                # Navigate to the settings tab.
                try:
                    self.notebook.select(self.frames["tab.settings"])
                except Exception:
                    pass
        except Exception:
            pass

    def apply_language(self) -> None:
        self.root.title(self.i18n.t("app.title"))
        for key in self.TAB_KEYS:
            self.notebook.tab(self.frames[key], text=self.i18n.t(key))
        self.dashboard_tab.apply_language()
        self.employees_tab.apply_language()
        self.shift_tab.apply_language()
        self.logs_tab.apply_language()
        self.payroll_tab.apply_language()
        self.messages_tab.apply_language()
        self.settings_tab.apply_language()

    def refresh_all(self) -> None:
        self.dashboard_tab.refresh()
        self.employees_tab.refresh_list()
        self.shift_tab.refresh()
        self.logs_tab.refresh()
        self.payroll_tab.refresh()

    def _on_close(self) -> None:
        try:
            self.shift_tab.destroy()
        except Exception:
            pass
        try:
            if getattr(self, "mobile_server", None) is not None:
                self.mobile_server.stop()
        except Exception:
            pass
        try:
            self.db.close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        # Before building anything: if the previous update swapped the binary but
        # the new process never reported healthy, put the old build back so the
        # install cannot be left unbootable.
        try:
            from updates import update_apply

            if update_apply.recover_if_needed():
                try:
                    from ui.notification import show_notification

                    show_notification(
                        "warning",
                        title=self.i18n.t("app.title"),
                        message="The last update did not start correctly and was rolled back.",
                    )
                except Exception:
                    pass
        except Exception:
            pass
        self.root.mainloop()
        # The UI came up and the event loop ran to completion, so this build is
        # healthy.  Recorded after the loop so a crash during startup still
        # leaves the marker absent and the next launch rolls back.
        try:
            from updates import update_apply

            update_apply.write_health_marker()
        except Exception:
            pass

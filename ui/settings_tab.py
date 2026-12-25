from typing import Callable, Optional

import tkinter as tk
import ttkbootstrap as ttk
from ttkbootstrap.constants import DANGER, INFO, PRIMARY, SECONDARY, SUCCESS, WARNING

from services.backup_service import BackupError, BackupService
from core.i18n import I18n
from core.theme_manager import ThemeManager
from ui.notification import show_notification
from ui.notification import get_manager as _get_notification_manager
from ui.notification import refresh_notification_backend
from ui.widgets import label_frame

from updates import update_config

# SettingsTab needs the persisted automation config; it is injected by app.py.
try:  # imported lazily to avoid a hard dependency cycle at module load.
    from core.app_settings import AppSettings
except Exception:  # pragma: no cover
    AppSettings = None  # type: ignore


class SettingsTab:
    def __init__(
        self,
        parent,
        theme_manager: ThemeManager,
        i18n: I18n,
        backup_service: BackupService,
        on_change: Callable[[], None],
        *,
        settings=None,
        focus_shift_tab: Optional[Callable[[], None]] = None,
    ):
        self.parent = parent
        self.theme_manager = theme_manager
        self.i18n = i18n
        self.backup_service = backup_service
        self.on_change = on_change
        self.settings = settings
        self.focus_shift_tab = focus_shift_tab
        self.lang_var = None
        self._target_entry_var = None
        self._target_status_id = None
        self._build()

    def _build(self) -> None:
        for widget in self.parent.winfo_children():
            widget.destroy()

        # Make the settings page scrollable
        canvas = tk.Canvas(self.parent)
        scrollbar = ttk.Scrollbar(
            self.parent, orient="vertical", command=canvas.yview
        )
        scrollable_frame = ttk.Frame(canvas)

        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
        )

        self._canvas_window = canvas.create_window(
            (0, 0), window=scrollable_frame, anchor="nw"
        )
        canvas.configure(yscrollcommand=scrollbar.set)

        # Make the inner frame resize horizontally with the canvas
        canvas.bind(
            "<Configure>",
            lambda e: canvas.itemconfig(self._canvas_window, width=e.width),
        )

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.title_label = ttk.Label(
            scrollable_frame, text=self.i18n.t("label.settings"), font=("Segoe UI", 16, "bold")
        )
        self.title_label.pack(anchor="w", pady=(0, 20))

        lang_frame, lang_body = label_frame(scrollable_frame, self.i18n.t("label.language"), pad=15)
        lang_frame.pack(fill="x", pady=(0, 15))
        ttk.Label(lang_body, text=self.i18n.t("settings.lang_hint")).pack(anchor="w", pady=(0, 8))

        self.lang_var = ttk.StringVar(value=self.i18n.language)
        lang_row = ttk.Frame(lang_body)
        lang_row.pack(anchor="w")
        ttk.Radiobutton(
            lang_row,
            text=self.i18n.t("lang.en"),
            variable=self.lang_var,
            value="en",
            command=self._change_language,
        ).pack(side="left", padx=(0, 20))
        ttk.Radiobutton(
            lang_row,
            text=self.i18n.t("lang.fa"),
            variable=self.lang_var,
            value="fa",
            command=self._change_language,
        ).pack(side="left")

        theme_frame, theme_body = label_frame(scrollable_frame, self.i18n.t("label.appearance"), pad=15)
        theme_frame.pack(fill="x", pady=(0, 15))

        self.theme_status = ttk.StringVar(value=self.theme_manager.theme_label())
        ttk.Label(theme_body, textvariable=self.theme_status).pack(anchor="w", pady=(0, 8))
        self.theme_btn = ttk.Button(
            theme_body,
            text=self.theme_manager.toggle_button_text(),
            bootstyle=PRIMARY,
            command=self._toggle_theme,
        )
        self.theme_btn.pack(anchor="w")

        # --- Notification backend --------------------------------------
        notif_frame, notif_body = label_frame(
            scrollable_frame, self.i18n.t("label.notifications"), pad=15
        )
        notif_frame.pack(fill="x", pady=(0, 15))
        ttk.Label(notif_body, text=self.i18n.t("settings.notifications_hint")).pack(
            anchor="w", pady=(0, 8)
        )

        self.notify_var = ttk.StringVar(
            value=self.settings.notification_type if self.settings else "app"
        )
        ttk.Radiobutton(
            notif_body,
            text=self.i18n.t("notify.app"),
            variable=self.notify_var,
            value="app",
            command=self._change_notification_type,
        ).pack(anchor="w", pady=2)
        ttk.Radiobutton(
            notif_body,
            text=self.i18n.t("notify.windows"),
            variable=self.notify_var,
            value="windows",
            command=self._change_notification_type,
        ).pack(anchor="w", pady=2)

        backup_frame, backup_body = label_frame(scrollable_frame, self.i18n.t("label.backup"), pad=15)
        backup_frame.pack(fill="x", pady=(0, 15))
        ttk.Label(backup_body, text=self.i18n.t("settings.backup_hint")).pack(
            anchor="w", pady=(0, 8)
        )
        self.backup_btn = ttk.Button(
            backup_body,
            text=self.i18n.t("btn.create_backup"),
            bootstyle=WARNING,
            command=self._backup,
        )
        self.backup_btn.pack(anchor="w")

        # --- Database type selection ---------------------------------
        db_frame, db_body = label_frame(
            scrollable_frame, self.i18n.t("settings.db_type"), pad=15
        )
        db_frame.pack(fill="x", pady=(0, 15))

        self.db_type_var = ttk.StringVar(
            value=self.settings.db_type if self.settings else "internal"
        )

        ttk.Radiobutton(
            db_body,
            text=self.i18n.t("settings.db_internal"),
            variable=self.db_type_var,
            value="internal",
            command=self._on_db_type_change,
        ).pack(anchor="w", pady=2)
        ttk.Radiobutton(
            db_body,
            text=self.i18n.t("settings.db_online"),
            variable=self.db_type_var,
            value="online",
            command=self._on_db_type_change,
        ).pack(anchor="w", pady=2)

        # Online DB config panel — visibility follows saved db_type
        self.online_config_frame, self.online_config_body = label_frame(
            scrollable_frame, self.i18n.t("settings.online_db_config"), pad=15
        )
        self.online_config_frame.pack(fill="x", pady=(0, 15))
        # Start hidden; _sync_online_config_visibility() will show it if needed

        # Config fields
        ttk.Label(self.online_config_body, text=self.i18n.t("settings.host")).pack(
            anchor="w", pady=(0, 4)
        )
        self.host_var = ttk.StringVar(
            value=self.settings.online_db_config.get("host", "") if self.settings else ""
        )
        ttk.Entry(self.online_config_body, textvariable=self.host_var).pack(
            fill="x", pady=(0, 8)
        )

        ttk.Label(self.online_config_body, text=self.i18n.t("settings.port")).pack(
            anchor="w", pady=(0, 4)
        )
        self.port_var = ttk.StringVar(
            value=self.settings.online_db_config.get("port", "5432") if self.settings else "5432"
        )
        ttk.Entry(self.online_config_body, textvariable=self.port_var).pack(
            fill="x", pady=(0, 8)
        )

        ttk.Label(self.online_config_body, text=self.i18n.t("settings.database")).pack(
            anchor="w", pady=(0, 4)
        )
        self.dbname_var = ttk.StringVar(
            value=self.settings.online_db_config.get("database", "") if self.settings else ""
        )
        ttk.Entry(self.online_config_body, textvariable=self.dbname_var).pack(
            fill="x", pady=(0, 8)
        )

        ttk.Label(self.online_config_body, text=self.i18n.t("settings.user")).pack(
            anchor="w", pady=(0, 4)
        )
        self.user_var = ttk.StringVar(
            value=self.settings.online_db_config.get("user", "") if self.settings else ""
        )
        ttk.Entry(self.online_config_body, textvariable=self.user_var).pack(
            fill="x", pady=(0, 8)
        )

        ttk.Label(self.online_config_body, text=self.i18n.t("settings.password")).pack(
            anchor="w", pady=(0, 4)
        )
        self.pass_var = ttk.StringVar(
            value=self.settings.online_db_config.get("password", "") if self.settings else ""
        )
        ttk.Entry(
            self.online_config_body, textvariable=self.pass_var, show="*"
        ).pack(fill="x", pady=(0, 8))

        self.apply_btn = ttk.Button(
            self.online_config_body,
            text=self.i18n.t("btn.apply"),
            bootstyle=SUCCESS,
            command=self._apply_online_config,
            state="disabled",
        )
        self.apply_btn.pack(anchor="w", pady=(8, 0))

        # --- Rank Names (moved from Dashboard) ----------------------------
        self._build_rank_names(scrollable_frame)

        # --- Custom locations ---------------------------------
        self._build_custom_locations(scrollable_frame)

        # --- Automation (shift auto-paste) ---------------------------------
        if self.settings is not None:
            self._build_automation(scrollable_frame)

        # --- Payroll amounts (حقوق) ----------------------------------------
        if self.settings is not None:
            self._build_payroll(scrollable_frame)

        # --- Onboarding Tutorial -------------------------------------------
        self._build_onboarding_tutorial(scrollable_frame)

        # Restore correct visibility of the Online DB panel based on saved
        # db_type (without overwriting the value or clearing fields).  This
        # fixes the bug where visiting Settings after login always showed the
        # panel hidden until the user toggled Internal -> Online manually.
        self._sync_online_config_visibility()

    def _build_onboarding_tutorial(self, container: ttk.Frame) -> None:
        """Add a section for managing the guided tour."""
        onboarding_frame, onboarding_body = label_frame(
            container, self.i18n.t("tour.section"), pad=15
        )
        onboarding_frame.pack(fill="x", pady=(0, 15))

        ttk.Label(
            onboarding_body,
            text=self.i18n.t("tour.settings_hint"),
            wraplength=560,
        ).pack(anchor="w", pady=(0, 8))

        self.replay_onboarding_btn = ttk.Button(
            onboarding_body,
            text=self.i18n.t("tour.replay"),
            bootstyle=INFO,
            command=self._replay_onboarding,
        )
        self.replay_onboarding_btn.pack(anchor="w")

    def _replay_onboarding(self) -> None:
        """Replay the guided tour."""
        try:
            from ui.onboarding_dialog import OnboardingDialog

            OnboardingDialog(
                parent=self.parent,
                i18n=self.i18n,
                on_complete=self._onboarding_completed,
                settings=self.settings,
            ).show()
        except Exception as exc:
            show_notification(
                "error", title=self.i18n.t("tour.error_title"), message=str(exc)
            )

    def _onboarding_completed(self) -> None:
        """Callback when user finishes onboarding."""
        try:
            if self.settings is not None:
                self.settings.onboarding_completed = True
        except Exception:
            pass

    def _exit_for_update(self) -> None:
        """Close the app so the bootstrap can swap the binary in."""
        try:
            root = self.parent.winfo_toplevel()
            root.destroy()
        except tk.TclError:
            pass

    def _build_custom_locations(self, container: ttk.Frame) -> None:
        """Add a section for managing custom shift locations."""
        from core.constants import get_all_locations

        loc_frame, loc_body = label_frame(
            container, self.i18n.t("settings.custom_locations"), pad=15
        )
        loc_frame.pack(fill="x", pady=(0, 15))

        ttk.Label(
            loc_body,
            text=self.i18n.t("settings.custom_locations_hint"),
            wraplength=560,
        ).pack(anchor="w", pady=(0, 8))

        entry_row = ttk.Frame(loc_body)
        entry_row.pack(fill="x", pady=(0, 8))

        self._new_loc_var = tk.StringVar()
        ttk.Entry(
            entry_row, textvariable=self._new_loc_var, width=30
        ).pack(side="left", fill="x", expand=True, padx=(0, 8))

        ttk.Button(
            entry_row,
            text=self.i18n.t("btn.add"),
            bootstyle=PRIMARY,
            width=10,
            command=self._add_custom_location,
        ).pack(side="left")

        # List of custom locations
        self.loc_listbox_frame = ttk.Frame(loc_body)
        self.loc_listbox_frame.pack(fill="x", pady=(8, 0))

        self.loc_listbox = tk.Listbox(
            self.loc_listbox_frame, height=5, exportselection=False
        )
        scroll = ttk.Scrollbar(
            self.loc_listbox_frame, orient="vertical", command=self.loc_listbox.yview
        )
        self.loc_listbox.configure(yscrollcommand=scroll.set)
        self.loc_listbox.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        # Load existing custom locations
        if self.settings is not None:
            for loc in self.settings.custom_locations:
                self.loc_listbox.insert("end", loc)

        # Remove button
        ttk.Button(
            loc_body,
            text=self.i18n.t("btn.remove"),
            bootstyle=WARNING,
            command=self._remove_custom_location,
        ).pack(anchor="w", pady=(8, 0))

    def _save_target_window(self) -> None:
        """Persist the configured target window title."""
        if self.settings is None:
            return
        title = self._target_entry_var.get().strip()
        self.settings.target_window = title
        self.target_status.configure(
            text=self.i18n.t("settings.target_window_saved")
        )
        # A short confirmation that clears itself.
        if self._target_status_id is not None:
            try:
                self.parent.after_cancel(self._target_status_id)
            except tk.TclError:
                pass
        self._target_status_id = self.parent.after(
            2500, lambda: self.target_status.configure(text="")
        )
        self.on_change()

    def _change_language(self) -> None:
        selected = self.lang_var.get()
        if selected != self.i18n.language:
            self.i18n.set_language(selected)

    def _change_notification_type(self) -> None:
        if self.settings is None:
            return
        self.settings.notification_type = self.notify_var.get()
        refresh_notification_backend()

    def _toggle_theme(self) -> None:
        self.theme_manager.toggle_theme()
        self.theme_status.set(self.theme_manager.theme_label())
        self.theme_btn.configure(text=self.theme_manager.toggle_button_text())
        # Recolour any live toasts so they match the new theme.
        mgr = _get_notification_manager()
        if mgr is not None:
            mgr.recolor()

    def _backup(self) -> None:
        try:
            path = self.backup_service.create_backup()
            show_notification(
                "success",
                title=self.i18n.t("title.backup_complete"),
                message=self.i18n.t("msg.backup_ok", path=path),
            )
            self.on_change()
        except (FileNotFoundError, OSError, BackupError) as exc:
            show_notification(
                "error", title=self.i18n.t("title.backup_failed"), message=str(exc)
            )

    def _sync_online_config_visibility(self) -> None:
        """Show/hide the Online DB panel to match the saved db_type.

        Called from _build() so the panel reflects the persisted choice on
        first visit to Settings after login — no toggle needed.
        """
        is_online = (self.db_type_var.get() == "online")
        if is_online:
            # pack() is idempotent — safe even if already packed
            self.online_config_frame.pack(fill="x", pady=(0, 15))
            self.apply_btn.configure(state="normal")
        else:
            self.online_config_frame.pack_forget()
            self.apply_btn.configure(state="disabled")

    def _on_db_type_change(self) -> None:
        """Handle database type toggle change."""
        selected = self.db_type_var.get()
        self.settings.db_type = selected
        self._sync_online_config_visibility()
        if selected != "online":
            # Clear online config when switching back to internal
            self.host_var.set("")
            self.port_var.set("5432")
            self.dbname_var.set("")
            self.user_var.set("")
            self.pass_var.set("")

    def _apply_online_config(self) -> None:
        """Test the online DB connection and save config if successful."""
        if self.settings is None:
            return
        config = {
            "host": self.host_var.get().strip(),
            "port": self.port_var.get().strip() or "5432",
            "database": self.dbname_var.get().strip(),
            "user": self.user_var.get().strip(),
            "password": self.pass_var.get().strip(),
        }
        self.apply_btn.configure(state="disabled")
        self.apply_btn.configure(text=self.i18n.t("btn.applying"))

        # Run connection test in background
        import threading

        def test_and_save() -> None:
            try:
                if not config["host"] or not config["database"]:
                    raise ValueError(self.i18n.t("err.host_required"))
                # The app's Database layer is SQLite-only, so an online target
                # cannot actually be reached. Reporting "success" here used to
                # mark broken credentials as saved; the config must not be
                # persisted as verified when the feature is unavailable.
                raise RuntimeError(self.i18n.t("err.online_db_unavailable"))
            except Exception as e:
                self.parent.after(
                    0, lambda: self._on_config_failed(str(e))
                )

        threading.Thread(target=test_and_save, daemon=True).start()

    def _on_config_success(self, config: dict) -> None:
        """Handle successful connection test."""
        self.settings.online_db_config = config
        self.apply_btn.configure(
            text=self.i18n.t("btn.apply"), state="normal"
        )
        show_notification(
            "success",
            title=self.i18n.t("title.success"),
            message=self.i18n.t("content.done"),
        )
        self.on_change()

    def _on_config_failed(self, error: str) -> None:
        """Handle failed connection test."""
        self.apply_btn.configure(
            text=self.i18n.t("btn.apply"), state="normal"
        )
        show_notification(
            "error",
            title=self.i18n.t("title.database"),
            message=error,
        )

    def _build_automation(self, container: ttk.Frame) -> None:
        """Add the Shift auto-paste configuration section."""
        auto_frame, auto_body = label_frame(
            container, self.i18n.t("settings.automation"), pad=15
        )
        auto_frame.pack(fill="x", pady=(0, 15))

        ttk.Label(
            auto_body,
            text=self.i18n.t("settings.target_window_hint"),
            wraplength=560,
        ).pack(anchor="w", pady=(0, 8))

        entry_row = ttk.Frame(auto_body)
        entry_row.pack(fill="x", pady=(0, 8))

        self._target_entry_var = ttk.StringVar(
            value=self.settings.target_window
        )
        self.target_entry = ttk.Entry(
            entry_row, textvariable=self._target_entry_var,
        )
        self.target_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(
            entry_row,
            text=self.i18n.t("btn.save"),
            bootstyle=PRIMARY,
            width=10,
            command=self._save_target_window,
        ).pack(side="left")

        ttk.Label(
            auto_body,
            text=self.i18n.t("shift.auto_paste_hint"),
            wraplength=560,
            bootstyle=SECONDARY,
        ).pack(anchor="w", pady=(0, 8))

        self.target_status = ttk.Label(auto_body, text="", bootstyle=INFO)
        self.target_status.pack(anchor="w")

    # Weekday choices for the activity period, Saturday first (Persian week).
    _PERIOD_WEEKDAYS = (5, 6, 0, 1, 2, 3, 4)

    def _build_payroll(self, container: ttk.Frame) -> None:
        """Payroll amounts: per-unit rates, FW reduction, period end, fixed salary per rank."""
        from core.payroll import PAYABLE_RANKS, PERIOD_END_KEY

        frame, body = label_frame(container, self.i18n.t("settings.payroll"), pad=15)
        frame.pack(fill="x", pady=(0, 15))
        ttk.Label(body, text=self.i18n.t("settings.payroll_hint"), wraplength=560,
                  bootstyle=SECONDARY).pack(anchor="w", pady=(0, 8))

        current = self.settings.payroll
        self._payroll_vars: dict = {}
        rate_rows = (
            ("shift_revive_amount", "settings.payroll_shift_revive"),
            ("shift_paziresh_amount", "settings.payroll_shift_paziresh"),
            ("shift_havaee_amount", "settings.payroll_shift_havaee"),
            ("shift_lv_amount", "settings.payroll_shift_lv"),
            ("rp_15_amount", "settings.payroll_rp15"),
            ("rp_30_amount", "settings.payroll_rp30"),
            ("rp_60_amount", "settings.payroll_rp60"),
            ("mini_rp_15_amount", "settings.payroll_mini_rp15"),
            ("mini_rp_30_amount", "settings.payroll_mini_rp30"),
            ("gst_amount", "settings.payroll_gst"),
            ("fw_percent", "settings.payroll_fw_percent"),
        )
        rates = ttk.Frame(body)
        rates.pack(fill="x")
        for row, (key, label_key) in enumerate(rate_rows):
            ttk.Label(rates, text=self.i18n.t(label_key)).grid(row=row, column=0, sticky="w", pady=3)
            var = ttk.StringVar(value=str(current[key]))
            self._payroll_vars[key] = var
            ttk.Entry(rates, textvariable=var, width=20).grid(row=row, column=1, sticky="w", padx=(10, 0), pady=3)

        # Activity period end (default Tuesday).
        period_row = len(rate_rows)
        ttk.Label(rates, text=self.i18n.t("settings.payroll_period_end")).grid(
            row=period_row, column=0, sticky="w", pady=3)
        names = [self.i18n.t(f"payroll.weekday_{wd}") for wd in self._PERIOD_WEEKDAYS]
        self._period_combo = ttk.Combobox(rates, values=names, state="readonly", width=18)
        current_wd = int(current[PERIOD_END_KEY])
        self._period_combo.current(self._PERIOD_WEEKDAYS.index(current_wd)
                                   if current_wd in self._PERIOD_WEEKDAYS else 3)
        self._period_combo.grid(row=period_row, column=1, sticky="w", padx=(10, 0), pady=3)
        ttk.Label(body, text=self.i18n.t("settings.payroll_period_hint"), wraplength=560,
                  bootstyle=SECONDARY).pack(anchor="w", pady=(2, 0))

        # Price of each activity-panel column (per point).
        from core.payroll import ACTIVITY_KEYS, ACTIVITY_LABELS, ACTIVITY_PRICES_KEY

        ttk.Separator(body).pack(fill="x", pady=10)
        ttk.Label(body, text=self.i18n.t("settings.payroll_activity"),
                  font=("Segoe UI", 10, "bold")).pack(anchor="w")
        ttk.Label(body, text=self.i18n.t("settings.payroll_activity_hint"), wraplength=560,
                  bootstyle=SECONDARY).pack(anchor="w", pady=(0, 6))
        activity_grid = ttk.Frame(body)
        activity_grid.pack(fill="x")
        prices = current.get(ACTIVITY_PRICES_KEY, {})
        for index, key in enumerate(ACTIVITY_KEYS):
            col = (index % 2) * 2
            row = index // 2
            ttk.Label(activity_grid, text=ACTIVITY_LABELS[key]).grid(
                row=row, column=col, sticky="w", pady=3, padx=(0, 6))
            var = ttk.StringVar(value=str(prices.get(key, 0)))
            self._payroll_vars[f"activity_{key}"] = var
            ttk.Entry(activity_grid, textvariable=var, width=16).grid(
                row=row, column=col + 1, sticky="w", padx=(0, 24), pady=3)

        ttk.Separator(body).pack(fill="x", pady=10)
        ttk.Label(body, text=self.i18n.t("settings.payroll_fixed"), font=("Segoe UI", 10, "bold")).pack(anchor="w")
        ttk.Label(body, text=self.i18n.t("settings.payroll_fixed_hint"), wraplength=560,
                  bootstyle=SECONDARY).pack(anchor="w", pady=(0, 6))
        fixed_grid = ttk.Frame(body)
        fixed_grid.pack(fill="x")
        for index, rank in enumerate(PAYABLE_RANKS):
            col = (index % 2) * 2
            row = index // 2
            ttk.Label(fixed_grid, text=self.i18n.job_label(rank)).grid(
                row=row, column=col, sticky="w", pady=3, padx=(0, 6))
            var = ttk.StringVar(value=str(current["fixed_salaries"].get(str(rank), 0)))
            self._payroll_vars[f"fixed_{rank}"] = var
            ttk.Entry(fixed_grid, textvariable=var, width=16).grid(
                row=row, column=col + 1, sticky="w", padx=(0, 24), pady=3)

        ttk.Frame(body).pack(pady=(0, 4))

        self.payroll_status = ttk.Label(body, text="", bootstyle=INFO)
        self.payroll_status.pack(anchor="w", pady=(0, 6))
        ttk.Button(body, text=self.i18n.t("settings.payroll_save"), bootstyle=PRIMARY,
                   command=self._save_payroll).pack(anchor="w")

    def _save_payroll(self) -> None:
        """Validate every amount as a whole number, then persist them all at once."""
        from core.payroll import (
            ACTIVITY_KEYS,
            ACTIVITY_PRICES_KEY,
            FW_PERCENT_KEY,
            PAYABLE_RANKS,
            PERIOD_END_KEY,
            RATE_KEYS,
            parse_count,
        )

        t = self.i18n.t
        labels = {
            "shift_revive_amount": t("settings.payroll_shift_revive"),
            "shift_paziresh_amount": t("settings.payroll_shift_paziresh"),
            "shift_havaee_amount": t("settings.payroll_shift_havaee"),
            "shift_lv_amount": t("settings.payroll_shift_lv"),
            "rp_15_amount": t("settings.payroll_rp15"),
            "rp_30_amount": t("settings.payroll_rp30"),
            "rp_60_amount": t("settings.payroll_rp60"),
            "mini_rp_15_amount": t("settings.payroll_mini_rp15"),
            "mini_rp_30_amount": t("settings.payroll_mini_rp30"),
            "gst_amount": t("settings.payroll_gst"),
            FW_PERCENT_KEY: t("settings.payroll_fw_percent"),
        }
        data: dict = {"fixed_salaries": {}}
        try:
            for key in RATE_KEYS:
                data[key] = parse_count(self._payroll_vars[key].get())
            data[FW_PERCENT_KEY] = parse_count(self._payroll_vars[FW_PERCENT_KEY].get())
            data[ACTIVITY_PRICES_KEY] = {}
            for key in ACTIVITY_KEYS:
                text = self._payroll_vars[f"activity_{key}"].get().strip() or "0"
                data[ACTIVITY_PRICES_KEY][key] = parse_count(text)
            for rank in PAYABLE_RANKS:
                value = self._payroll_vars[f"fixed_{rank}"].get().strip() or "0"
                data["fixed_salaries"][str(rank)] = parse_count(value)
        except ValueError:
            bad_label = next(
                (labels[k] for k in labels if not self._is_whole(self._payroll_vars[k].get())),
                next((t("settings.payroll_activity") for k in ACTIVITY_KEYS
                      if not self._is_whole(self._payroll_vars[f"activity_{k}"].get())),
                     t("settings.payroll_fixed")),
            )
            self.payroll_status.configure(
                text=t("settings.payroll_err_number", field=bad_label), bootstyle=DANGER)
            return
        if data[FW_PERCENT_KEY] > 100:
            self.payroll_status.configure(
                text=t("settings.payroll_err_percent", field=labels[FW_PERCENT_KEY]), bootstyle=DANGER)
            return

        index = self._period_combo.current()
        data[PERIOD_END_KEY] = self._PERIOD_WEEKDAYS[index] if index >= 0 else 1
        self.settings.payroll = data
        self.payroll_status.configure(text=t("settings.payroll_saved"), bootstyle=SUCCESS)
        self.parent.after(2500, lambda: self.payroll_status.configure(text=""))
        self.on_change()

    @staticmethod
    def _is_whole(text: str) -> bool:
        from core.payroll import parse_count
        try:
            parse_count(text)
            return True
        except ValueError:
            return False

    def _add_custom_location(self) -> None:
        """Add a new custom location to the list."""
        if self.settings is None:
            return
        name = self._new_loc_var.get().strip()
        if not name:
            show_notification(
                "error",
                title=self.i18n.t("title.validation"),
                message=self.i18n.t("settings.err_location_name"),
            )
            return
        # Check for duplicates
        existing = self.settings.custom_locations
        if name in existing:
            show_notification(
                "error",
                title=self.i18n.t("title.validation"),
                message=self.i18n.t("settings.err_location_exists"),
            )
            return
        existing.append(name)
        self.settings.custom_locations = existing
        self.loc_listbox.insert("end", name)
        self._new_loc_var.set("")
        # Update the shift service with the new locations
        from core.constants import set_custom_locations
        set_custom_locations(self.settings.custom_locations)
        self.on_change()

    def _remove_custom_location(self) -> None:
        """Remove the selected custom location from the list."""
        if self.settings is None:
            return
        selected = self.loc_listbox.curselection()
        if not selected:
            show_notification(
                "warning",
                title=self.i18n.t("title.validation"),
                message=self.i18n.t("settings.err_location_select"),
            )
            return
        index = selected[0]
        name = self.loc_listbox.get(index)
        existing = self.settings.custom_locations
        if name in existing:
            existing.remove(name)
            self.settings.custom_locations = existing
        self.loc_listbox.delete(index)
        # Update the shift service with the new locations
        from core.constants import set_custom_locations
        set_custom_locations(self.settings.custom_locations)
        self.on_change()

    def _build_rank_names(self, container: ttk.Frame) -> None:
        """Editable rank list — replaces the old Dashboard right-click rename."""
        rank_frame, rank_body = label_frame(container, self.i18n.t("settings.rank_names"), pad=15)
        rank_frame.pack(fill="x", pady=(0, 15))
        ttk.Label(rank_body, text=self.i18n.t("settings.rank_names.hint"), bootstyle=SECONDARY, font=("Segoe UI", 8)).pack(anchor="w", pady=(0, 6))
        cols = ("id", "default", "custom")
        self.rank_tree = ttk.Treeview(rank_body, columns=cols, show="headings", height=9)
        self.rank_tree.heading("id", text=self.i18n.t("settings.rank_names.col_id"))
        self.rank_tree.heading("default", text=self.i18n.t("settings.rank_names.col_default"))
        self.rank_tree.heading("custom", text=self.i18n.t("settings.rank_names.col_custom"))
        self.rank_tree.column("id", width=40, anchor="center", stretch=False)
        self.rank_tree.column("default", width=160)
        self.rank_tree.column("custom", width=200)
        vsb = ttk.Scrollbar(rank_body, orient="vertical", command=self.rank_tree.yview)
        self.rank_tree.configure(yscrollcommand=vsb.set)
        self.rank_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.rank_tree.bind("<Double-1>", lambda _e: self._edit_rank_name())
        # Buttons row
        btn_row = ttk.Frame(rank_body)
        btn_row.pack(fill="x", pady=(6, 0))
        ttk.Button(btn_row, text=self.i18n.t("settings.rank_names.edit"), width=10, command=self._edit_rank_name).pack(side="left", padx=(0, 6))
        ttk.Button(btn_row, text=self.i18n.t("settings.rank_names.reset"), width=10, command=self._reset_rank_name).pack(side="left")
        self._populate_rank_names()

    def _populate_rank_names(self) -> None:
        """Fill rank_tree from DB (or constants fallback)."""
        if not hasattr(self, "rank_tree"):
            return
        for iid in self.rank_tree.get_children():
            self.rank_tree.delete(iid)
        rows: list[tuple[int, str, str]] = []
        try:
            from core.database import Database
            _db = Database()
            rows = _db.get_all_ranks()
            _db.close()
        except Exception:
            try:
                from core.constants import JOB_POSITIONS
                rows = [(rid, JOB_POSITIONS.get(rid, f"Rank {rid}"), JOB_POSITIONS.get(rid, f"Rank {rid}")) for rid in range(1, 10)]
            except Exception:
                rows = [(i, f"Rank {i}", f"Rank {i}") for i in range(1, 10)]
        for rid, default, custom in rows:
            self.rank_tree.insert("", "end", iid=str(rid), values=(rid, default, custom if custom != default else ""))

    def _edit_rank_name(self) -> None:
        sel = self.rank_tree.selection()
        if not sel:
            sel = self.rank_tree.focus()
            if not sel:
                return
            sel = (sel,)
        try:
            rid = int(sel[0])
        except Exception:
            return
        # current custom value
        vals = self.rank_tree.item(sel[0], "values")
        current = vals[2] if len(vals) > 2 else ""
        default = vals[1] if len(vals) > 1 else ""
        # Use simple dialog
        dlg = tk.Toplevel(self.parent)
        dlg.title(f"{self.i18n.t('settings.rank_names.edit')} #{rid}")
        dlg.geometry("380x160")
        dlg.resizable(False, False)
        dlg.transient(self.parent)
        dlg.grab_set()
        from ui.dialog import center_on_parent
        center_on_parent(dlg, self.parent, default=(380, 160))
        frm = ttk.Frame(dlg, padding=16)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=self.i18n.t("settings.rank_names.hint"), bootstyle=SECONDARY, font=("Segoe UI", 8)).pack(anchor="w", pady=(0, 6))
        ttk.Label(frm, text=f"#{rid} — {default}").pack(anchor="w", pady=(0, 4))
        var = tk.StringVar(value=current)
        ent = ttk.Entry(frm, textvariable=var)
        ent.pack(fill="x", pady=(0, 10))
        ent.focus_set()
        ent.selection_range(0, "end")
        result: dict = {"name": None}
        def _ok():
            result["name"] = var.get().strip()
            dlg.destroy()
        def _cancel():
            dlg.destroy()
        btns = ttk.Frame(frm)
        btns.pack(fill="x")
        ttk.Button(btns, text=self.i18n.t("settings.rank_names.save"), width=10, command=_ok).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text=self.i18n.t("settings.rank_names.cancel"), width=10, command=_cancel).pack(side="right")
        dlg.bind("<Return>", lambda _e: _ok())
        dlg.bind("<Escape>", lambda _e: _cancel())
        dlg.wait_window()
        if result["name"] is None:
            return
        new_name = result["name"]
        if new_name and len(new_name) > 60:
            show_notification("error", title=self.i18n.t("title.validation"), message=self.i18n.t("settings.rank_names.err_long"))
            return
        try:
            from core.database import Database
            _db = Database()
            _db.update_rank_name(rid, new_name)
            _db.close()
            self._populate_rank_names()
            self.on_change()
            msg = self.i18n.t("settings.rank_names.updated", id=rid, name=new_name) if new_name else self.i18n.t("settings.rank_names.reset_done", id=rid)
            show_notification("success", title=self.i18n.t("title.success"), message=msg)
        except Exception as exc:
            show_notification("error", title=self.i18n.t("title.database"), message=str(exc))

    def _reset_rank_name(self) -> None:
        sel = self.rank_tree.selection()
        if not sel:
            sel = self.rank_tree.focus()
            if not sel:
                return
            sel = (sel,)
        try:
            rid = int(sel[0])
        except Exception:
            return
        try:
            from core.database import Database
            _db = Database()
            _db.update_rank_name(rid, "")
            _db.close()
            self._populate_rank_names()
            self.on_change()
            show_notification("success", title=self.i18n.t("title.success"), message=self.i18n.t("settings.rank_names.reset_done", id=rid))
        except Exception as exc:
            show_notification("error", title=self.i18n.t("title.database"), message=str(exc))

    def apply_language(self) -> None:
        current_lang = self.i18n.language
        self._build()
        self.lang_var.set(current_lang)
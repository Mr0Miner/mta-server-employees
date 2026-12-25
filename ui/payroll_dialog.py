"""Payroll windows: the per-member entry window and the final list window."""

from __future__ import annotations

import threading
import tkinter as tk
from datetime import date, timedelta
from typing import Callable, Dict, List, Optional, Tuple

import ttkbootstrap as ttk
from ttkbootstrap.constants import DANGER, INFO, PRIMARY, SECONDARY, SUCCESS, WARNING

from core.jalali import format_jalali, format_jalali_input, parse_site_date
from core.models import Employee
from core.payroll import (
    ACTIVITY_KEYS,
    ACTIVITY_LABELS,
    COUNT_FIELDS,
    FW_FIELD,
    FW_MAX,
    PayrollInput,
    PayrollResult,
    PayrollRow,
    fixed_salary_for,
    format_activity_summary,
    format_amount,
    format_shift_summary,
    make_activity,
    parse_count,
    period_for,
    period_payload,
    top_members,
)
from services.payroll_fetch_service import ActivityFetch, fetch_activity_panel
from services.payroll_service import PayrollService, PayrollValidationError
from ui.dialog import center_on_parent
from ui.notification import show_notification
from ui.widgets import label_frame, scrollable_area

_FIELD_LABEL_KEY = {
    "shifts_revive": "payroll.short_revive",
    "shifts_paziresh": "payroll.short_paziresh",
    "shifts_havaee": "payroll.short_havaee",
    "shifts_lv": "payroll.short_lv",
    "rp_15": "payroll.field_rp15",
    "rp_30": "payroll.field_rp30",
    "rp_60": "payroll.field_rp60",
    "mini_rp_15": "payroll.field_mini_rp15",
    "mini_rp_30": "payroll.field_mini_rp30",
    "gst": "payroll.field_gst",
    "fw": "payroll.field_fw",
}
_FIELD_NAME_KEY = {
    "shifts_revive": "payroll.field_name_shift_revive",
    "shifts_paziresh": "payroll.field_name_shift_paziresh",
    "shifts_havaee": "payroll.field_name_shift_havaee",
    "shifts_lv": "payroll.field_name_shift_lv",
    "rp_15": "payroll.field_name_rp15",
    "rp_30": "payroll.field_name_rp30",
    "rp_60": "payroll.field_name_rp60",
    "mini_rp_15": "payroll.field_name_mini_rp15",
    "mini_rp_30": "payroll.field_name_mini_rp30",
    "gst": "payroll.field_name_gst",
    "fw": "payroll.field_name_fw",
}
# Entry layout of the counts form: rows of (field, field, field) label/entry pairs.
_FORM_ROWS = (
    ("shifts_revive", "shifts_paziresh", "shifts_havaee", "shifts_lv"),
    ("rp_15", "rp_30", "rp_60", None),
    ("mini_rp_15", "mini_rp_30", "gst", "fw"),
)
# (label key, attribute). Pay rows read ``pays``; the last three read totals.
_RESULT_ROWS = (
    ("payroll.res_shift_revive", "shifts_revive"),
    ("payroll.res_shift_paziresh", "shifts_paziresh"),
    ("payroll.res_shift_havaee", "shifts_havaee"),
    ("payroll.res_shift_lv", "shifts_lv"),
    ("payroll.res_rp15", "rp_15"),
    ("payroll.res_rp30", "rp_30"),
    ("payroll.res_rp60", "rp_60"),
    ("payroll.res_mini_rp15", "mini_rp_15"),
    ("payroll.res_mini_rp30", "mini_rp_30"),
    ("payroll.res_gst", "gst"),
    ("payroll.res_fw", "fw"),
    ("payroll.res_activity", "activity"),
    ("payroll.res_calculated", "calculated"),
    ("payroll.res_fixed", "fixed"),
    ("payroll.res_total", "total"),
)
_RESULT_TOTALS = ("calculated", "fixed", "total")
_FETCH_ERROR_KEY = {
    "not_found": "payroll.fetch_err_not_found",
    "no_button": "payroll.fetch_err_no_button",
    "no_table": "payroll.fetch_err_no_table",
    "login": "payroll.fetch_err_login",
    "browser": "payroll.fetch_err_browser",
    "cancelled": "payroll.fetch_err_cancelled",
}

_BOLD = ("Segoe UI", 11, "bold")
_NORMAL = ("Segoe UI", 11)

MEDAL_COLORS = {1: "#FFE08A", 2: "#E4E7EB", 3: "#F2C9A0"}
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
PLACE_KEYS = {1: "payroll.place_1", 2: "payroll.place_2", 3: "payroll.place_3"}

def _is_digits(text: str) -> bool:
    """Typing check: only digits (Persian digits too) while the user types."""
    return text == "" or all(ch.isdigit() for ch in text)


def _is_fw(text: str) -> bool:
    """Typing check for FW: digits, and never more than ``FW_MAX``."""
    if not _is_digits(text):
        return False
    if text == "":
        return True
    try:
        return int(parse_count(text)) <= FW_MAX
    except ValueError:
        return False


def _select_all_on_focus(entry: ttk.Entry) -> None:
    def _select(_event=None) -> None:
        try:
            entry.selection_range(0, "end")
        except tk.TclError:
            pass

    entry.bind("<FocusIn>", _select)


class PayrollDayEditor(tk.Toplevel):
    """Add or edit one manual activity day: a Persian date and the six categories."""

    def __init__(self, parent, i18n, on_ok: Callable[[Dict], None],
                 record: Optional[Dict] = None, default_day: Optional[date] = None,
                 taken: Optional[set] = None):
        super().__init__(parent)
        self.i18n = i18n
        self.on_ok = on_ok
        self.taken = taken or set()
        self.editing_key = record.get("date") if record else None
        t = i18n.t

        self.title(t("payroll.act_editor_title"))
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Return>", lambda _e: self._ok())

        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=t("payroll.act_editor_date")).grid(row=0, column=0, sticky="w", pady=3)
        start_day = None
        if record and record.get("date"):
            start_day = parse_site_date(record["date"])
        self.date_var = tk.StringVar(
            value=format_jalali_input(start_day or default_day or date.today()))
        date_entry = ttk.Entry(body, textvariable=self.date_var, width=16)
        date_entry.grid(row=0, column=1, sticky="w", padx=(10, 0), pady=3)
        _select_all_on_focus(date_entry)

        self._vars: Dict[str, tk.StringVar] = {}
        for index, key in enumerate(ACTIVITY_KEYS, start=1):
            ttk.Label(body, text=ACTIVITY_LABELS[key]).grid(row=index, column=0, sticky="w", pady=3)
            value = str(record.get(key, 0)) if record else "0"
            var = tk.StringVar(value=value)
            self._vars[key] = var
            entry = ttk.Entry(body, textvariable=var, width=12, validate="key",
                              validatecommand=(self.register(_is_digits), "%P"))
            entry.grid(row=index, column=1, sticky="w", padx=(10, 0), pady=3)
            _select_all_on_focus(entry)

        self.error = ttk.Label(body, text="", bootstyle=DANGER, wraplength=320, justify="left")
        self.error.grid(row=len(ACTIVITY_KEYS) + 1, column=0, columnspan=2, sticky="w", pady=(6, 0))

        buttons = ttk.Frame(body)
        buttons.grid(row=len(ACTIVITY_KEYS) + 2, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(buttons, text=t("btn.cancel"), bootstyle=SECONDARY, width=10,
                   command=self.destroy).pack(side="right")
        ttk.Button(buttons, text=t("btn.save"), bootstyle=SUCCESS, width=10,
                   command=self._ok).pack(side="right", padx=(0, 8))
        date_entry.focus_set()

    def destroy(self) -> None:
        super().destroy()
        # Give the modal grab back to the member window that opened this editor.
        try:
            self.master.grab_set()
        except tk.TclError:
            pass

    def _ok(self) -> None:
        t = self.i18n.t
        day = parse_site_date(self.date_var.get())
        if day is None:
            self.error.configure(text=t("payroll.act_editor_bad_date"))
            return
        if day.isoformat() in self.taken and day.isoformat() != self.editing_key:
            self.error.configure(text=t("payroll.act_editor_dup"))
            return
        record: Dict = {"date": day.isoformat()}
        for key in ACTIVITY_KEYS:
            text = self._vars[key].get().strip() or "0"
            try:
                record[key] = parse_count(text)
            except ValueError:
                self.error.configure(text=t("payroll.act_editor_bad_number", field=ACTIVITY_LABELS[key]))
                return
        self.on_ok(record)
        self.destroy()


class PayrollMemberDialog(tk.Toplevel):
    """Window for one member: counts, activity panel (auto or manual), then calculate & save."""

    def __init__(
        self,
        parent,
        i18n,
        service: PayrollService,
        settings,
        employee: Employee,
        on_saved: Optional[Callable[[], None]] = None,
    ):
        super().__init__(parent)
        self.i18n = i18n
        self.service = service
        self.settings = settings
        self.employee = employee
        self.on_saved = on_saved
        self._fetching = False
        # Activity state.
        self._mode = "auto"
        self._fetched: List[Dict] = []        # rows read from the site
        self._manual_days: List[Dict] = []    # rows typed by the user
        self._period: Tuple[date, date] = period_for(date.today(), self._end_weekday())

        t = i18n.t
        self.title(t("payroll.dlg_title", name=employee.name))
        self.geometry("860x780")
        self.minsize(760, 560)
        self.transient(parent)
        self.grab_set()
        center_on_parent(self, parent, default=(860, 780))
        self.bind("<Escape>", lambda _e: self.destroy())

        # Footer first, so the buttons stay visible while the body scrolls.
        footer = ttk.Frame(self, padding=(16, 8, 16, 14))
        footer.pack(side="bottom", fill="x")
        ttk.Button(footer, text=t("btn.close"), bootstyle=SECONDARY, width=12,
                   command=self.destroy).pack(side="right")
        ttk.Button(footer, text=t("payroll.btn_calc_save"), bootstyle=SUCCESS, width=20,
                   command=self._on_save).pack(side="right", padx=(0, 8))

        outer, body = scrollable_area(self)
        outer.pack(fill="both", expand=True)
        body.configure(padding=(16, 16, 16, 8))

        ttk.Label(body, text=employee.name, font=("Segoe UI", 15, "bold")).pack(anchor="w")
        ttk.Label(
            body,
            text=t("payroll.dlg_rank", rank=i18n.job_label(int(employee.job_role)))
            + f"    ·    {employee.referral}",
            bootstyle=SECONDARY,
        ).pack(anchor="w", pady=(0, 10))

        # --- Payroll counts -----------------------------------------------------
        form_frame, form = label_frame(body, t("payroll.title"), pad=12)
        form_frame.pack(fill="x")
        self._vars: Dict[str, tk.StringVar] = {}  # one entry per count field
        for row, fields in enumerate(_FORM_ROWS):
            for pair, field in enumerate(fields):
                if field is None:
                    continue
                col = pair * 2
                ttk.Label(form, text=t(_FIELD_LABEL_KEY[field])).grid(
                    row=row, column=col, sticky="w", pady=3, padx=(0 if pair == 0 else 18, 6))
                var = tk.StringVar(value="0")
                self._vars[field] = var
                validate = self.register(_is_fw) if field == FW_FIELD else self.register(_is_digits)
                entry = ttk.Entry(form, textvariable=var, width=9, validate="key",
                                  validatecommand=(validate, "%P"), justify="right")
                entry.grid(row=row, column=col + 1, sticky="w", pady=3)
                _select_all_on_focus(entry)
        form.columnconfigure(7, weight=1)

        fixed = fixed_salary_for(service.current_settings(), int(employee.job_role))
        ttk.Label(
            form,
            text=t("payroll.fixed_salary", amount=format_amount(fixed)),
            bootstyle=INFO,
        ).grid(row=len(_FORM_ROWS), column=0, columnspan=8, sticky="w", pady=(8, 0))

        # --- Activity panel -----------------------------------------------------
        act_frame, act = label_frame(body, t("payroll.act_title"), pad=12)
        act_frame.pack(fill="x", pady=(10, 0))

        tools = ttk.Frame(act)
        tools.pack(fill="x", pady=(0, 4))
        self._mode_var = tk.StringVar(value="auto")
        ttk.Radiobutton(tools, text=t("payroll.act_mode_auto"), value="auto",
                        variable=self._mode_var, command=self._on_mode_change,
                        bootstyle=INFO).pack(side="left")
        ttk.Radiobutton(tools, text=t("payroll.act_mode_manual"), value="manual",
                        variable=self._mode_var, command=self._on_mode_change,
                        bootstyle=INFO).pack(side="left", padx=(12, 0))
        self.fetch_btn = ttk.Button(
            tools, text=t("payroll.act_btn_fetch"), bootstyle=PRIMARY, command=self._on_fetch
        )
        self.fetch_btn.pack(side="right")

        self.period_label = ttk.Label(act, text="", bootstyle=SECONDARY, wraplength=760, justify="left")
        self.period_label.pack(fill="x", pady=(0, 6))

        self.manual_tools = ttk.Frame(act)
        ttk.Button(self.manual_tools, text=t("payroll.act_add_day"), bootstyle=SUCCESS,
                   command=self._add_day).pack(side="left")
        ttk.Button(self.manual_tools, text=t("payroll.act_edit_day"), bootstyle=INFO,
                   command=self._edit_selected).pack(side="left", padx=(8, 0))
        ttk.Button(self.manual_tools, text=t("payroll.act_remove_day"), bootstyle=DANGER,
                   command=self._remove_selected).pack(side="left", padx=(8, 0))

        table_wrap = ttk.Frame(act)
        table_wrap.pack(fill="both", expand=True)
        columns = ("date",) + ACTIVITY_KEYS
        self.act_tree = ttk.Treeview(table_wrap, columns=columns, show="headings", height=7,
                                     selectmode="browse")
        self.act_tree.heading("date", text=t("payroll.act_col_date"))
        self.act_tree.column("date", width=150, anchor="w", stretch=True)
        for key in ACTIVITY_KEYS:
            self.act_tree.heading(key, text=ACTIVITY_LABELS[key])
            self.act_tree.column(key, width=105, anchor="e")
        act_scroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.act_tree.yview)
        self.act_tree.configure(yscrollcommand=act_scroll.set)
        self.act_tree.pack(side="left", fill="both", expand=True)
        act_scroll.pack(side="right", fill="y")
        self.act_tree.tag_configure("total", font=_BOLD, background="#EEF2F7", foreground="#111111")
        self.act_tree.bind("<Double-1>", lambda _e: self._edit_selected())

        self.act_status = ttk.Label(act, text="", bootstyle=SECONDARY, wraplength=760, justify="left")
        self.act_status.pack(fill="x", pady=(6, 0))

        self.status = ttk.Label(body, text="", wraplength=760, justify="left")
        self.status.pack(fill="x", pady=(8, 4))

        # --- Result (shown after calculate & save, at the end of the window) ----
        self.result_frame, result_body = label_frame(body, t("payroll.result_title"), pad=12)
        self._result_labels: Dict[str, ttk.Label] = {}
        for row, (label_key, attr) in enumerate(_RESULT_ROWS):
            is_total = attr == "total"
            ttk.Label(result_body, text=t(label_key),
                      font=_BOLD if is_total else _NORMAL).grid(row=row, column=0, sticky="w", pady=2)
            value_label = ttk.Label(result_body, text="\u2014",
                                    font=_BOLD if is_total else _NORMAL,
                                    bootstyle=SUCCESS if is_total else SECONDARY)
            value_label.grid(row=row, column=1, sticky="e", padx=(24, 0), pady=2)
            self._result_labels[attr] = value_label
        result_body.columnconfigure(1, weight=1)
        self.result_frame.pack(fill="x", pady=(10, 0))

        self._load_existing()
        self.bind("<Return>", lambda _e: self._on_save())

    # ------------------------------------------------------------------ helpers
    def _end_weekday(self) -> int:
        from core.payroll import PERIOD_END_KEY, DEFAULT_PERIOD_END_WEEKDAY

        try:
            return int(self.service.current_settings().get(PERIOD_END_KEY, DEFAULT_PERIOD_END_WEEKDAY))
        except (TypeError, ValueError):
            return DEFAULT_PERIOD_END_WEEKDAY

    def _auto_rows(self) -> List[Dict]:
        """Fetched rows inside the current period, oldest first."""
        start, end = self._period
        rows = []
        for record in self._fetched:
            try:
                day = date.fromisoformat(str(record.get("date", "")))
            except ValueError:
                continue
            if start <= day <= end:
                rows.append(record)
        return sorted(rows, key=lambda r: r["date"])

    def _visible_rows(self) -> List[Dict]:
        if self._mode == "manual":
            return list(self._manual_days)
        return self._auto_rows()

    # ------------------------------------------------------------------ state
    def _load_existing(self) -> None:
        existing: Optional[PayrollInput] = self.service.get_entry(int(self.employee.id))
        if existing is None:
            self._render_activity()
            return
        for field in COUNT_FIELDS:
            if field in self._vars:
                self._vars[field].set(str(existing.count(field)))
        activity = existing.activity or {}
        self._mode = "manual" if activity.get("mode") == "manual" else "auto"
        self._mode_var.set(self._mode)
        self._fetched = [dict(r) for r in (activity.get("days") or []) if isinstance(r, dict)]
        self._manual_days = sorted(
            [dict(r) for r in (activity.get("manual_days") or []) if isinstance(r, dict)],
            key=lambda r: str(r.get("date", "")),
        )
        saved = activity.get("period")
        if isinstance(saved, dict):
            try:
                self._period = (date.fromisoformat(saved["start"]), date.fromisoformat(saved["end"]))
            except (KeyError, TypeError, ValueError):
                self._period = period_for(date.today(), self._end_weekday())
        self._render_activity()
        self._show_result(self.service.calculate_for(self.employee, existing))

    def _render_activity(self) -> None:
        """Show the rows for the current mode, the period line and the totals row."""
        t = self.i18n.t
        if self._mode == "manual":
            self.manual_tools.pack(fill="x", pady=(0, 6), before=self.act_tree.master)
            self.period_label.configure(text=t("payroll.act_period_manual"))
        else:
            self.manual_tools.pack_forget()
            start, end = self._period
            self.period_label.configure(text=t(
                "payroll.act_period", start=format_jalali(start), end=format_jalali(end)))

        rows = self._visible_rows()
        self.act_tree.delete(*self.act_tree.get_children())
        for index, record in enumerate(rows):
            day = None
            try:
                day = date.fromisoformat(str(record.get("date", "")))
            except ValueError:
                day = parse_site_date(str(record.get("date", "")))
            label = format_jalali(day) if day else str(record.get("date", ""))
            self.act_tree.insert(
                "", "end", iid=f"row{index}",
                values=(label,) + tuple(format_amount(record.get(key, 0)) for key in ACTIVITY_KEYS),
            )
        if rows:
            totals = {key: sum(int(r.get(key, 0) or 0) for r in rows) for key in ACTIVITY_KEYS}
            self.act_tree.insert(
                "", "end", iid="totals",
                values=(t("payroll.act_total"),) + tuple(format_amount(totals[k]) for k in ACTIVITY_KEYS),
                tags=("total",),
            )
            self.act_status.configure(text=t("payroll.act_loaded", count=len(rows)), bootstyle=SECONDARY)
        elif self._mode == "manual":
            self.act_status.configure(text=t("payroll.act_none"), bootstyle=SECONDARY)
        elif self._fetched:
            self.act_status.configure(text=t("payroll.act_none_window"), bootstyle=WARNING)
        else:
            self.act_status.configure(text=t("payroll.act_none"), bootstyle=SECONDARY)

    def _set_status(self, text: str, bootstyle=None) -> None:
        self.status.configure(text=text, bootstyle=bootstyle or SECONDARY)

    def _show_result(self, result: PayrollResult) -> None:
        for _label_key, attr in _RESULT_ROWS:
            value = getattr(result, attr) if attr in _RESULT_TOTALS else result.pays[attr]
            self._result_labels[attr].configure(text=format_amount(value))

    # ------------------------------------------------------------------ mode & manual days
    def _on_mode_change(self) -> None:
        new_mode = self._mode_var.get()
        if new_mode == "manual" and not self._manual_days:
            # Start the manual list from the rows the user is looking at now.
            self._manual_days = [dict(r) for r in self._auto_rows()]
        self._mode = new_mode
        self._render_activity()

    def _selected_manual_index(self) -> Optional[int]:
        if self._mode != "manual":
            return None
        selection = self.act_tree.selection()
        if not selection or not selection[0].startswith("row"):
            return None
        index = int(selection[0][3:])
        return index if 0 <= index < len(self._manual_days) else None

    def _taken_days(self, skip_index: Optional[int] = None) -> set:
        return {r["date"] for i, r in enumerate(self._manual_days) if i != skip_index}

    def _store_manual(self, record: Dict, index: Optional[int]) -> None:
        if index is None:
            self._manual_days.append(record)
        else:
            self._manual_days[index] = record
        self._manual_days.sort(key=lambda r: r["date"])
        self._render_activity()
        self._set_status(self.i18n.t("payroll.act_fetch_ok"), SUCCESS)

    def _default_new_day(self) -> date:
        if self._manual_days:
            try:
                return date.fromisoformat(self._manual_days[-1]["date"]) + timedelta(days=1)
            except ValueError:
                pass
        return self._period[1]

    def _add_day(self) -> None:
        PayrollDayEditor(
            self, self.i18n,
            on_ok=lambda record: self._store_manual(record, None),
            default_day=self._default_new_day(),
            taken=self._taken_days(),
        )

    def _edit_selected(self) -> None:
        index = self._selected_manual_index()
        if index is None:
            if self._mode == "manual":
                self._set_status(self.i18n.t("payroll.act_select_day"), WARNING)
            return
        PayrollDayEditor(
            self, self.i18n,
            on_ok=lambda record: self._store_manual(record, index),
            record=self._manual_days[index],
            taken=self._taken_days(skip_index=index),
        )

    def _remove_selected(self) -> None:
        index = self._selected_manual_index()
        if index is None:
            self._set_status(self.i18n.t("payroll.act_select_day"), WARNING)
            return
        del self._manual_days[index]
        self._render_activity()

    # ------------------------------------------------------------------ fetch
    def _on_fetch(self) -> None:
        if self._fetching:
            return
        self._fetching = True
        self.fetch_btn.configure(state="disabled")
        self.act_status.configure(text=self.i18n.t("payroll.act_fetching"), bootstyle=INFO)
        referral = self.employee.referral

        def worker() -> None:
            try:
                result = fetch_activity_panel(referral)
            except Exception:
                result = ActivityFetch(error="browser")
            try:
                self.after(0, lambda: self._apply_fetch(result))
            except tk.TclError:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _apply_fetch(self, result: ActivityFetch) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        self._fetching = False
        self.fetch_btn.configure(state="normal")
        t = self.i18n.t

        if result.error:
            key = _FETCH_ERROR_KEY.get(result.error, "payroll.fetch_err_browser")
            self.act_status.configure(text=t(key), bootstyle=DANGER)
            self._set_status(t("payroll.act_keep_manual"), WARNING)
            return

        # A fresh fetch starts a new window (the current 7 days) in automatic mode.
        self._fetched = list(result.days)
        self._period = period_for(date.today(), self._end_weekday())
        self._mode = "auto"
        self._mode_var.set("auto")
        self._render_activity()
        if self._auto_rows():
            self._set_status(t("payroll.act_fetch_ok"), SUCCESS)
        else:
            self._set_status(t("payroll.act_none_window"), WARNING)

    # ------------------------------------------------------------------ save
    def _on_save(self) -> None:
        t = self.i18n.t
        # Blank counts are zero (the form starts at 0).
        raw = {field: (self._vars[field].get().strip() or "0") for field in self._vars}
        try:
            period = None
            if self._mode == "auto":
                period = period_payload(*self._period)
            activity = make_activity(
                days=self._fetched,
                manual_days=self._manual_days,
                mode=self._mode,
                period=period,
            )
            result = self.service.save_entry(self.employee, raw, activity=activity)
        except PayrollValidationError as exc:
            label = t(_FIELD_NAME_KEY[exc.field]) if exc.field in _FIELD_NAME_KEY else exc.field
            if exc.reason == "empty":
                key, kwargs = "payroll.err_field_empty", {"field": label}
            elif exc.reason == "too_many":
                key, kwargs = "payroll.err_field_too_many", {"field": label, "max": FW_MAX}
            else:
                key, kwargs = "payroll.err_field_invalid", {"field": label}
            self._set_status(t(key, **kwargs), DANGER)
            return
        except PermissionError:
            self._set_status(t("payroll.err_leader"), DANGER)
            return
        except Exception as exc:
            show_notification("error", title=t("title.database"), message=str(exc))
            return

        self._show_result(result)
        self._set_status(t("payroll.saved", name=self.employee.name), SUCCESS)
        if self.on_saved is not None:
            try:
                self.on_saved()
            except Exception:
                pass


class PayrollResultDialog(tk.Toplevel):
    """Final list: every calculated member, with the top three highlighted."""

    def __init__(self, parent, i18n, rows: List[PayrollRow], pending: int):
        super().__init__(parent)
        self.i18n = i18n
        self.rows = rows
        t = i18n.t

        self.title(t("payroll.final_title"))
        self.geometry("1400x680")
        self.minsize(1000, 480)
        self.transient(parent)
        self.grab_set()
        center_on_parent(self, parent, default=(1400, 680))
        self.bind("<Escape>", lambda _e: self.destroy())

        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=t("payroll.final_title"), font=("Segoe UI", 16, "bold")).pack(anchor="w")

        top = top_members(rows)
        self._top_ids = {r.employee_id: place for place, r in enumerate(top, start=1)}

        # --- Top three ---------------------------------------------------------
        top_frame, top_body = label_frame(body, t("payroll.top3"), pad=10)
        top_frame.pack(fill="x", pady=(10, 10))
        if top:
            for place, row in enumerate(top, start=1):
                ttk.Label(
                    top_body,
                    text=f"{MEDALS[place]}  {t(PLACE_KEYS[place])}: {row.name} — "
                         f"{format_amount(row.result.total)}",
                    font=("Segoe UI", 12, "bold"),
                ).pack(anchor="w", pady=2)
        else:
            ttk.Label(top_body, text=t("payroll.final_empty"), bootstyle=SECONDARY).pack(anchor="w")

        if pending > 0:
            ttk.Label(body, text=t("payroll.final_missing", count=pending),
                      bootstyle=WARNING, wraplength=1200).pack(anchor="w", pady=(0, 6))

        # --- Table -------------------------------------------------------------
        columns = ("no", "name", "rank", "activity", "shifts", "rp_15", "rp_30", "rp_60",
                   "mini_rp_15", "mini_rp_30", "gst", "fw", "fixed", "calculated", "total")
        headings = {
            "no": t("payroll.col_no"),
            "name": t("payroll.col_name"),
            "rank": t("payroll.col_rank"),
            "activity": t("payroll.col_activity"),
            "shifts": t("payroll.col_shifts"),
            "rp_15": t("payroll.col_rp15"),
            "rp_30": t("payroll.col_rp30"),
            "rp_60": t("payroll.col_rp60"),
            "mini_rp_15": t("payroll.col_mini_rp15"),
            "mini_rp_30": t("payroll.col_mini_rp30"),
            "gst": t("payroll.col_gst"),
            "fw": t("payroll.col_fw"),
            "fixed": t("payroll.col_fixed"),
            "calculated": t("payroll.col_calculated"),
            "total": t("payroll.col_total"),
        }
        widths = {
            "no": 40, "name": 150, "rank": 110, "activity": 330, "shifts": 200, "rp_15": 75,
            "rp_30": 75, "rp_60": 75, "mini_rp_15": 80, "mini_rp_30": 80, "gst": 75, "fw": 60,
            "fixed": 100, "calculated": 120, "total": 120,
        }
        table_frame = ttk.Frame(body)
        table_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=14)
        for col in columns:
            self.tree.heading(col, text=headings[col])
            if col == "no":
                anchor = "center"
            elif col in ("name", "rank", "activity"):
                anchor = "w"
            else:
                anchor = "e"
            self.tree.column(col, width=widths[col], anchor=anchor, stretch=col == "name")
        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(table_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)

        for place, color in MEDAL_COLORS.items():
            self.tree.tag_configure(f"medal{place}", background=color, foreground="#111111")

        for index, row in enumerate(rows, start=1):
            res = row.result
            place = self._top_ids.get(row.employee_id)
            name = f"{MEDALS[place]} {row.name}" if place else row.name
            self.tree.insert(
                "", "end",
                values=(
                    index,
                    name,
                    i18n.job_label(row.rank),
                    format_activity_summary(res.activity),
                    format_shift_summary(res.counts),
                    format_amount(res.counts["rp_15"]),
                    format_amount(res.counts["rp_30"]),
                    format_amount(res.counts["rp_60"]),
                    format_amount(res.counts["mini_rp_15"]),
                    format_amount(res.counts["mini_rp_30"]),
                    format_amount(res.counts["gst"]),
                    format_amount(res.counts[FW_FIELD]),
                    format_amount(res.fixed),
                    format_amount(res.calculated),
                    format_amount(res.total),
                ),
                tags=(f"medal{place}",) if place else (),
            )

        # --- Footer ------------------------------------------------------------
        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(10, 0))
        ttk.Button(footer, text=t("btn.close"), bootstyle=SECONDARY, width=12,
                   command=self.destroy).pack(side="right")
        ttk.Button(footer, text=t("payroll.btn_copy"), bootstyle=PRIMARY,
                   command=self._copy).pack(side="right", padx=(0, 8))

    def _copy(self) -> None:
        t = self.i18n.t
        lines = [t("payroll.final_title"), ""]
        for place, row in enumerate(top_members(self.rows), start=1):
            lines.append(f"{t(PLACE_KEYS[place])}: {row.name} — {format_amount(row.result.total)}")
        lines.append("")
        for index, row in enumerate(self.rows, start=1):
            res = row.result
            lines.append(
                f"{index}. {row.name} | {self.i18n.job_label(row.rank)} | "
                f"{t('payroll.col_activity')}: {format_activity_summary(res.activity)} | "
                f"{t('payroll.col_shifts')}: {format_shift_summary(res.counts)} | "
                f"{t('payroll.col_rp15')}: {format_amount(res.counts['rp_15'])} | "
                f"{t('payroll.col_rp30')}: {format_amount(res.counts['rp_30'])} | "
                f"{t('payroll.col_rp60')}: {format_amount(res.counts['rp_60'])} | "
                f"{t('payroll.col_mini_rp15')}: {format_amount(res.counts['mini_rp_15'])} | "
                f"{t('payroll.col_mini_rp30')}: {format_amount(res.counts['mini_rp_30'])} | "
                f"{t('payroll.col_gst')}: {format_amount(res.counts['gst'])} | "
                f"{t('payroll.col_fw')}: {format_amount(res.counts[FW_FIELD])} | "
                f"{t('payroll.col_fixed')}: {format_amount(res.fixed)} | "
                f"{t('payroll.col_calculated')}: {format_amount(res.calculated)} | "
                f"{t('payroll.col_total')}: {format_amount(res.total)}"
            )
        try:
            self.clipboard_clear()
            self.clipboard_append("\n".join(lines))
        except tk.TclError:
            return
        show_notification("success", title=t("title.success"), message=t("payroll.copied"))

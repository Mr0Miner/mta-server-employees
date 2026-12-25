"""Payroll windows: the per-member entry window and the final list window."""

from __future__ import annotations

import threading
import tkinter as tk
from typing import Callable, Dict, List, Optional

import ttkbootstrap as ttk
from ttkbootstrap.constants import DANGER, INFO, PRIMARY, SECONDARY, SUCCESS, WARNING

from core.models import Employee
from core.payroll import (
    ACTIVITY_KEYS,
    ACTIVITY_LABELS,
    COUNT_FIELDS,
    PayrollInput,
    PayrollResult,
    PayrollRow,
    activity_totals,
    fixed_salary_for,
    format_activity_summary,
    format_amount,
    format_shift_summary,
    make_activity,
    parse_count,
    top_members,
)
from services.payroll_fetch_service import ActivityFetch, fetch_activity_panel
from services.payroll_service import PayrollService, PayrollValidationError
from ui.dialog import center_on_parent
from ui.notification import show_notification
from ui.widgets import label_frame

_FIELD_LABEL_KEY = {
    "shifts_revive": "payroll.field_shift_revive",
    "shifts_paziresh": "payroll.field_shift_paziresh",
    "shifts_havaee": "payroll.field_shift_havaee",
    "mini_rp": "payroll.field_mini_rp",
    "rp": "payroll.field_rp",
    "gst": "payroll.field_gst",
    "fw": "payroll.field_fw",
}
_FIELD_NAME_KEY = {
    "shifts_revive": "payroll.field_name_shift_revive",
    "shifts_paziresh": "payroll.field_name_shift_paziresh",
    "shifts_havaee": "payroll.field_name_shift_havaee",
    "mini_rp": "payroll.field_name_mini_rp",
    "rp": "payroll.field_name_rp",
    "gst": "payroll.field_name_gst",
    "fw": "payroll.field_name_fw",
}
# (label key, attribute). Count/pay rows read ``pays``; the last three read totals.
_RESULT_ROWS = (
    ("payroll.res_shift_revive", "shifts_revive"),
    ("payroll.res_shift_paziresh", "shifts_paziresh"),
    ("payroll.res_shift_havaee", "shifts_havaee"),
    ("payroll.res_mini_rp", "mini_rp"),
    ("payroll.res_rp", "rp"),
    ("payroll.res_gst", "gst"),
    ("payroll.res_fw", "fw"),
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


class PayrollMemberDialog(tk.Toplevel):
    """Window for one member: counts, activity panel (fetch or manual), then calculate & save."""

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
        # Activity state: daily rows currently shown (fetched or previously saved).
        self._days: List[Dict] = []

        t = i18n.t
        self.title(t("payroll.dlg_title", name=employee.name))
        self.geometry("820x860")
        self.minsize(760, 640)
        self.transient(parent)
        self.grab_set()
        center_on_parent(self, parent, default=(820, 860))
        self.bind("<Escape>", lambda _e: self.destroy())

        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)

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
        self._vars: Dict[str, tk.StringVar] = {}
        for row, field in enumerate(COUNT_FIELDS):
            ttk.Label(form, text=t(_FIELD_LABEL_KEY[field])).grid(row=row, column=0, sticky="w", pady=3)
            var = tk.StringVar()
            self._vars[field] = var
            ttk.Entry(form, textvariable=var, width=22).grid(
                row=row, column=1, sticky="ew", padx=(10, 10), pady=3
            )
            ttk.Label(form, text=t("payroll.field_hint"), bootstyle=SECONDARY,
                      font=("Segoe UI", 8)).grid(row=row, column=2, sticky="w", pady=3)
        form.columnconfigure(1, weight=1)

        fixed = fixed_salary_for(service.current_settings(), int(employee.job_role))
        ttk.Label(
            form,
            text=t("payroll.fixed_salary", amount=format_amount(fixed)),
            bootstyle=INFO,
        ).grid(row=len(COUNT_FIELDS), column=0, columnspan=3, sticky="w", pady=(8, 0))

        # --- Activity panel -----------------------------------------------------
        act_frame, act = label_frame(body, t("payroll.act_title"), pad=12)
        act_frame.pack(fill="both", expand=True, pady=(10, 0))

        tools = ttk.Frame(act)
        tools.pack(fill="x", pady=(0, 6))
        self.fetch_btn = ttk.Button(
            tools, text=t("payroll.act_btn_fetch"), bootstyle=INFO, command=self._on_fetch
        )
        self.fetch_btn.pack(side="left")
        self.act_status = ttk.Label(tools, text="", bootstyle=SECONDARY)
        self.act_status.pack(side="left", padx=(10, 0))

        columns = ("date",) + ACTIVITY_KEYS
        table_wrap = ttk.Frame(act)
        table_wrap.pack(fill="both", expand=True)
        self.act_tree = ttk.Treeview(table_wrap, columns=columns, show="headings", height=7)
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

        # Manual totals: used when no panel was loaded for this member.
        manual_frame = ttk.Frame(act)
        manual_frame.pack(fill="x", pady=(10, 0))
        ttk.Label(manual_frame, text=t("payroll.act_manual"), font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=6, sticky="w")
        ttk.Label(manual_frame, text=t("payroll.act_manual_hint"), bootstyle=SECONDARY,
                  font=("Segoe UI", 8)).grid(row=1, column=0, columnspan=6, sticky="w", pady=(0, 4))
        self._manual_vars: Dict[str, tk.StringVar] = {}
        for index, key in enumerate(ACTIVITY_KEYS):
            col = (index % 3) * 2
            row = 2 + index // 3
            ttk.Label(manual_frame, text=ACTIVITY_LABELS[key]).grid(
                row=row, column=col, sticky="w", pady=3, padx=(0, 6))
            var = tk.StringVar()
            self._manual_vars[key] = var
            ttk.Entry(manual_frame, textvariable=var, width=12).grid(
                row=row, column=col + 1, sticky="w", padx=(0, 18), pady=3)

        self.status = ttk.Label(body, text="", wraplength=760, justify="left")
        self.status.pack(fill="x", pady=(8, 4))

        # --- Result (shown after calculate & save) -----------------------------
        self.result_frame, result_body = label_frame(body, t("payroll.result_title"), pad=12)
        self._result_labels: Dict[str, ttk.Label] = {}
        for row, (label_key, attr) in enumerate(_RESULT_ROWS):
            is_total = attr == "total"
            ttk.Label(result_body, text=t(label_key),
                      font=_BOLD if is_total else _NORMAL).grid(row=row, column=0, sticky="w", pady=2)
            value_label = ttk.Label(result_body, text="",
                                    font=_BOLD if is_total else _NORMAL,
                                    bootstyle=SUCCESS if is_total else SECONDARY)
            value_label.grid(row=row, column=1, sticky="e", padx=(24, 0), pady=2)
            self._result_labels[attr] = value_label
        result_body.columnconfigure(1, weight=1)

        # --- Footer --------------------------------------------------------------
        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        ttk.Button(footer, text=t("btn.close"), bootstyle=SECONDARY, width=12,
                   command=self.destroy).pack(side="right")
        ttk.Button(footer, text=t("payroll.btn_calc_save"), bootstyle=SUCCESS, width=20,
                   command=self._on_save).pack(side="right", padx=(0, 8))

        self._load_existing()
        self.bind("<Return>", lambda _e: self._on_save())

    # ------------------------------------------------------------------ state
    def _load_existing(self) -> None:
        existing: Optional[PayrollInput] = self.service.get_entry(int(self.employee.id))
        if existing is None:
            self._render_activity()
            return
        for field in COUNT_FIELDS:
            self._vars[field].set(str(existing.count(field)))
        activity = existing.activity or {}
        self._days = list(activity.get("days") or [])
        manual = activity.get("manual") or {}
        for key in ACTIVITY_KEYS:
            if key in manual:
                self._manual_vars[key].set(str(manual[key]))
        self._render_activity()
        self._show_result(self.service.calculate_for(self.employee, existing))

    def _render_activity(self) -> None:
        """Show the daily rows and the totals row."""
        t = self.i18n.t
        self.act_tree.delete(*self.act_tree.get_children())
        for index, record in enumerate(self._days):
            self.act_tree.insert(
                "", "end", iid=f"day{index}",
                values=(record.get("date", ""),) + tuple(
                    format_amount(record.get(key, 0)) for key in ACTIVITY_KEYS),
            )
        if self._days:
            totals = activity_totals({"days": self._days})
            self.act_tree.insert(
                "", "end", iid="totals",
                values=(t("payroll.act_total"),) + tuple(
                    format_amount(totals[key]) for key in ACTIVITY_KEYS),
                tags=("total",),
            )
            self.act_status.configure(text=t("payroll.act_loaded", count=len(self._days)))
        else:
            self.act_status.configure(text=t("payroll.act_none"))

    def _set_status(self, text: str, bootstyle=None) -> None:
        self.status.configure(text=text, bootstyle=bootstyle or SECONDARY)

    def _show_result(self, result: PayrollResult) -> None:
        for _label_key, attr in _RESULT_ROWS:
            value = getattr(result, attr) if attr in _RESULT_TOTALS else result.pays[attr]
            self._result_labels[attr].configure(text=format_amount(value))
        if not self.result_frame.winfo_manager():
            self.result_frame.pack(fill="x", pady=(10, 0))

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

        self._days = list(result.days)
        self._render_activity()
        self.act_status.configure(text=t("payroll.act_loaded", count=len(self._days)), bootstyle=SUCCESS)
        self._set_status(t("payroll.act_fetch_ok"), SUCCESS)

    # ------------------------------------------------------------------ save
    def _manual_payload(self) -> Optional[Dict[str, int]]:
        """Manual totals, or None when every manual field is empty."""
        if all(not self._manual_vars[k].get().strip() for k in ACTIVITY_KEYS):
            return None
        out: Dict[str, int] = {}
        for key in ACTIVITY_KEYS:
            text = self._manual_vars[key].get().strip() or "0"
            try:
                out[key] = parse_count(text)
            except ValueError:
                raise PayrollValidationError(key, "invalid")
        return out

    def _on_save(self) -> None:
        t = self.i18n.t
        raw = {field: self._vars[field].get() for field in COUNT_FIELDS}
        try:
            manual = self._manual_payload()
            activity = make_activity(days=self._days, manual=manual)
            result = self.service.save_entry(self.employee, raw, activity=activity)
        except PayrollValidationError as exc:
            if exc.field in _FIELD_NAME_KEY:
                label = t(_FIELD_NAME_KEY[exc.field])
            else:
                label = ACTIVITY_LABELS.get(exc.field, exc.field)
            key = "payroll.err_field_empty" if exc.reason == "empty" else "payroll.err_field_invalid"
            self._set_status(t(key, field=label), DANGER)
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
        self.geometry("1280x680")
        self.minsize(960, 480)
        self.transient(parent)
        self.grab_set()
        center_on_parent(self, parent, default=(1280, 680))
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
        columns = ("no", "name", "rank", "activity", "shifts", "rp", "mini_rp", "gst", "fw",
                   "fixed", "calculated", "total")
        headings = {
            "no": t("payroll.col_no"),
            "name": t("payroll.col_name"),
            "rank": t("payroll.col_rank"),
            "activity": t("payroll.col_activity"),
            "shifts": t("payroll.col_shifts"),
            "rp": t("payroll.col_rp"),
            "mini_rp": t("payroll.col_mini_rp"),
            "gst": t("payroll.col_gst"),
            "fw": t("payroll.col_fw"),
            "fixed": t("payroll.col_fixed"),
            "calculated": t("payroll.col_calculated"),
            "total": t("payroll.col_total"),
        }
        widths = {
            "no": 40, "name": 170, "rank": 130, "activity": 360, "shifts": 190, "rp": 80,
            "mini_rp": 90, "gst": 80, "fw": 80, "fixed": 110, "calculated": 120, "total": 130,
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
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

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
                    format_amount(res.counts["rp"]),
                    format_amount(res.counts["mini_rp"]),
                    format_amount(res.counts["gst"]),
                    format_amount(res.counts["fw"]),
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
                f"{t('payroll.col_rp')}: {format_amount(res.counts['rp'])} | "
                f"{t('payroll.col_mini_rp')}: {format_amount(res.counts['mini_rp'])} | "
                f"{t('payroll.col_gst')}: {format_amount(res.counts['gst'])} | "
                f"{t('payroll.col_fw')}: {format_amount(res.counts['fw'])} | "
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

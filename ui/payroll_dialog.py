"""Payroll windows: the per-member entry window and the final list window."""

from __future__ import annotations

import threading
import tkinter as tk
from typing import Callable, Dict, List, Optional

import ttkbootstrap as ttk
from ttkbootstrap.constants import DANGER, INFO, PRIMARY, SECONDARY, SUCCESS, WARNING

from core.models import Employee
from core.payroll import (
    COUNT_FIELDS,
    PayrollInput,
    PayrollResult,
    PayrollRow,
    fixed_salary_for,
    format_amount,
    top_members,
)
from services.payroll_fetch_service import FetchResult, fetch_member_activity
from services.payroll_service import PayrollService, PayrollValidationError
from ui.dialog import center_on_parent
from ui.notification import show_notification
from ui.widgets import label_frame

_FIELD_LABEL_KEY = {
    "activity_panel": "payroll.field_activity",
    "mini_rp": "payroll.field_mini_rp",
    "gst": "payroll.field_gst",
    "shifts": "payroll.field_shifts",
    "afdbl": "payroll.field_afdbl",
}
_FIELD_NAME_KEY = {
    "activity_panel": "payroll.field_name_activity",
    "mini_rp": "payroll.field_name_mini_rp",
    "gst": "payroll.field_name_gst",
    "shifts": "payroll.field_name_shifts",
    "afdbl": "payroll.field_name_afdbl",
}
_RESULT_ROWS = (
    ("payroll.res_shifts", "shifts_pay"),
    ("payroll.res_mini_rp", "mini_rp_pay"),
    ("payroll.res_gst", "gst_pay"),
    ("payroll.res_afdbl", "afdbl_pay"),
    ("payroll.res_calculated", "calculated"),
    ("payroll.res_fixed", "fixed"),
    ("payroll.res_total", "total"),
)
_FETCH_ERROR_KEY = {
    "no_url": "payroll.fetch_err_no_url",
    "host": "payroll.fetch_err_host",
    "login": "payroll.fetch_err_login",
    "browser": "payroll.fetch_err_browser",
    "none": "payroll.fetch_err_none",
    "cancelled": "payroll.fetch_err_cancelled",
}

_BOLD = ("Segoe UI", 11, "bold")
_NORMAL = ("Segoe UI", 11)

MEDAL_COLORS = {1: "#FFE08A", 2: "#E4E7EB", 3: "#F2C9A0"}
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
PLACE_KEYS = {1: "payroll.place_1", 2: "payroll.place_2", 3: "payroll.place_3"}


class PayrollMemberDialog(tk.Toplevel):
    """Modal window for one member: manual entry or auto-fetch, then calculate & save."""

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

        t = i18n.t
        self.title(t("payroll.dlg_title", name=employee.name))
        self.geometry("600x640")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        center_on_parent(self, parent, default=(600, 640))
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

        # --- Input fields ---------------------------------------------------
        form_frame, form = label_frame(body, t("payroll.title"), pad=12)
        form_frame.pack(fill="x")
        self._vars: Dict[str, tk.StringVar] = {}
        for row, field in enumerate(COUNT_FIELDS):
            ttk.Label(form, text=t(_FIELD_LABEL_KEY[field])).grid(
                row=row, column=0, sticky="w", pady=5
            )
            var = tk.StringVar()
            self._vars[field] = var
            ttk.Entry(form, textvariable=var, width=22).grid(
                row=row, column=1, sticky="ew", padx=(10, 10), pady=5
            )
            ttk.Label(form, text=t("payroll.field_hint"), bootstyle=SECONDARY, font=("Segoe UI", 8)).grid(
                row=row, column=2, sticky="w", pady=5
            )
        form.columnconfigure(1, weight=1)

        fixed = fixed_salary_for(service.current_settings(), int(employee.job_role))
        ttk.Label(
            form,
            text=t("payroll.fixed_salary", amount=format_amount(fixed)),
            bootstyle=INFO,
        ).grid(row=len(COUNT_FIELDS), column=0, columnspan=3, sticky="w", pady=(8, 0))

        # --- Fetch / clear ----------------------------------------------------
        tools = ttk.Frame(body)
        tools.pack(fill="x", pady=(10, 4))
        self.fetch_btn = ttk.Button(
            tools, text=t("payroll.btn_autofetch"), bootstyle=INFO, command=self._on_fetch
        )
        self.fetch_btn.pack(side="left")
        ttk.Button(
            tools, text=t("payroll.btn_clear_fields"), bootstyle=SECONDARY, command=self._clear_fields
        ).pack(side="left", padx=(8, 0))

        self.status = ttk.Label(body, text="", wraplength=540, justify="left")
        self.status.pack(fill="x", pady=(4, 6))

        # --- Result (shown after calculate & save) ---------------------------
        self.result_frame, result_body = label_frame(body, t("payroll.result_title"), pad=12)
        self._result_labels: Dict[str, ttk.Label] = {}
        for row, (label_key, attr) in enumerate(_RESULT_ROWS):
            is_total = attr == "total"
            ttk.Label(
                result_body,
                text=t(label_key),
                font=_BOLD if is_total else _NORMAL,
            ).grid(row=row, column=0, sticky="w", pady=2)
            value_label = ttk.Label(
                result_body,
                text="",
                font=_BOLD if is_total else _NORMAL,
                bootstyle=SUCCESS if is_total else SECONDARY,
            )
            value_label.grid(row=row, column=1, sticky="e", padx=(24, 0), pady=2)
            self._result_labels[attr] = value_label
        result_body.columnconfigure(1, weight=1)

        # --- Footer buttons ----------------------------------------------------
        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        ttk.Button(footer, text=t("btn.close"), bootstyle=SECONDARY, width=12, command=self.destroy).pack(
            side="right"
        )
        ttk.Button(
            footer,
            text=t("payroll.btn_calc_save"),
            bootstyle=SUCCESS,
            width=20,
            command=self._on_save,
        ).pack(side="right", padx=(0, 8))

        self._load_existing()
        self.bind("<Return>", lambda _e: self._on_save())

    # ------------------------------------------------------------------ helpers
    def _load_existing(self) -> None:
        existing: Optional[PayrollInput] = self.service.get_entry(int(self.employee.id))
        if existing is None:
            return
        for field in COUNT_FIELDS:
            self._vars[field].set(str(getattr(existing, field)))
        # Show the saved result straight away when editing a previous entry.
        result = self.service.calculate_for(self.employee, existing)
        self._show_result(result)

    def _set_status(self, text: str, bootstyle=None) -> None:
        self.status.configure(text=text, bootstyle=bootstyle or SECONDARY)

    def _show_result(self, result: PayrollResult) -> None:
        for _label_key, attr in _RESULT_ROWS:
            self._result_labels[attr].configure(text=format_amount(getattr(result, attr)))
        if not self.result_frame.winfo_manager():
            self.result_frame.pack(fill="x", pady=(0, 6))

    def _clear_fields(self) -> None:
        for var in self._vars.values():
            var.set("")
        self._set_status("", SECONDARY)

    # ------------------------------------------------------------------ fetch
    def _on_fetch(self) -> None:
        if self._fetching:
            return
        self._fetching = True
        self.fetch_btn.configure(state="disabled")
        self._set_status(self.i18n.t("payroll.fetching"), INFO)
        template = self.service.current_settings().get("activity_url", "")
        referral = self.employee.referral

        def worker() -> None:
            try:
                result = fetch_member_activity(referral, template)
            except Exception:
                result = FetchResult(missing=list(COUNT_FIELDS), error="browser")
            try:
                self.after(0, lambda: self._apply_fetch(result))
            except tk.TclError:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _apply_fetch(self, result: FetchResult) -> None:
        if not self.winfo_exists():
            return
        self._fetching = False
        self.fetch_btn.configure(state="normal")
        t = self.i18n.t

        for field, value in result.values.items():
            self._vars[field].set(str(value))

        if result.error:
            key = _FETCH_ERROR_KEY.get(result.error, "payroll.fetch_err_browser")
            self._set_status(t(key), WARNING if result.error == "none" else DANGER)
            return

        messages = [t("payroll.fetch_done", count=len(result.values))]
        if result.missing:
            names = "، " if self.i18n.is_rtl else ", "
            fields = names.join(t(_FIELD_NAME_KEY[f]) for f in result.missing)
            messages.append(t("payroll.fetch_partial", fields=fields))
        self._set_status("\n".join(messages), WARNING if result.missing else SUCCESS)

    # ------------------------------------------------------------------ save
    def _on_save(self) -> None:
        t = self.i18n.t
        raw = {field: self._vars[field].get() for field in COUNT_FIELDS}
        try:
            result = self.service.save_entry(self.employee, raw)
        except PayrollValidationError as exc:
            key = "payroll.err_field_empty" if exc.reason == "empty" else "payroll.err_field_invalid"
            self._set_status(t(key, field=t(_FIELD_NAME_KEY[exc.field])), DANGER)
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
        self.geometry("1180x660")
        self.minsize(900, 480)
        self.transient(parent)
        self.grab_set()
        center_on_parent(self, parent, default=(1180, 660))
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
            ttk.Label(
                body,
                text=t("payroll.final_missing", count=pending),
                bootstyle=WARNING,
                wraplength=1100,
            ).pack(anchor="w", pady=(0, 6))

        # --- Table -------------------------------------------------------------
        columns = (
            "no", "name", "rank", "activity", "mini_rp", "gst", "shifts", "afdbl",
            "fixed", "calculated", "total",
        )
        headings = {
            "no": t("payroll.col_no"),
            "name": t("payroll.col_name"),
            "rank": t("payroll.col_rank"),
            "activity": t("payroll.col_activity"),
            "mini_rp": t("payroll.col_mini_rp"),
            "gst": t("payroll.col_gst"),
            "shifts": t("payroll.col_shifts"),
            "afdbl": t("payroll.col_afdbl"),
            "fixed": t("payroll.col_fixed"),
            "calculated": t("payroll.col_calculated"),
            "total": t("payroll.col_total"),
        }
        widths = {
            "no": 40, "name": 190, "rank": 150, "activity": 100, "mini_rp": 90,
            "gst": 80, "shifts": 80, "afdbl": 80, "fixed": 110, "calculated": 120, "total": 130,
        }
        table_frame = ttk.Frame(body)
        table_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=14)
        for col in columns:
            self.tree.heading(col, text=headings[col])
            anchor = "w" if col in ("name", "rank") else "center" if col in ("no",) else "e"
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
                "",
                "end",
                values=(
                    index,
                    name,
                    i18n.job_label(row.rank),
                    format_amount(res.activity_panel),
                    format_amount(res.mini_rp),
                    format_amount(res.gst),
                    format_amount(res.shifts),
                    format_amount(res.afdbl),
                    format_amount(res.fixed),
                    format_amount(res.calculated),
                    format_amount(res.total),
                ),
                tags=(f"medal{place}",) if place else (),
            )

        # --- Footer ------------------------------------------------------------
        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(10, 0))
        ttk.Button(footer, text=t("btn.close"), bootstyle=SECONDARY, width=12, command=self.destroy).pack(
            side="right"
        )
        ttk.Button(footer, text=t("payroll.btn_copy"), bootstyle=PRIMARY, command=self._copy).pack(
            side="right", padx=(0, 8)
        )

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
                f"{t('payroll.col_activity')}: {format_amount(res.activity_panel)} | "
                f"{t('payroll.col_mini_rp')}: {format_amount(res.mini_rp)} | "
                f"{t('payroll.col_gst')}: {format_amount(res.gst)} | "
                f"{t('payroll.col_shifts')}: {format_amount(res.shifts)} | "
                f"{t('payroll.col_afdbl')}: {format_amount(res.afdbl)} | "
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

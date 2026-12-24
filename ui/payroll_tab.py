"""Payroll (حقوق) tab: member list, per-member entry windows and the final list."""

from __future__ import annotations

from typing import Dict

import ttkbootstrap as ttk
from ttkbootstrap.constants import INFO, PRIMARY, SECONDARY, SUCCESS, WARNING

from core.models import Employee
from core.payroll import format_amount
from services.payroll_service import PayrollService
from ui.notification import ask_confirm, show_notification
from ui.payroll_dialog import PayrollMemberDialog, PayrollResultDialog


class PayrollTab:
    def __init__(self, parent, service: PayrollService, i18n, settings=None, root=None):
        self.parent = parent
        self.service = service
        self.i18n = i18n
        self.settings = settings
        self.root = root if root is not None else parent.winfo_toplevel()
        self._employees: Dict[str, Employee] = {}
        self._build()
        self.refresh()

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        for widget in self.parent.winfo_children():
            widget.destroy()
        t = self.i18n.t

        container = ttk.Frame(self.parent, padding=12)
        container.pack(fill="both", expand=True)

        header = ttk.Frame(container)
        header.pack(fill="x")
        ttk.Label(header, text=t("payroll.title"), font=("Segoe UI", 16, "bold")).pack(side="left")
        ttk.Button(
            header, text=t("payroll.btn_reset"), bootstyle=WARNING, command=self._reset
        ).pack(side="right")
        ttk.Button(
            header, text=t("payroll.btn_final"), bootstyle=SUCCESS, command=self._show_final
        ).pack(side="right", padx=(0, 8))

        ttk.Label(
            container,
            text=t("payroll.hint"),
            bootstyle=SECONDARY,
            wraplength=920,
            justify="left",
        ).pack(anchor="w", pady=(8, 4))

        self.progress_label = ttk.Label(container, text="", bootstyle=INFO)
        self.progress_label.pack(anchor="w", pady=(0, 8))

        table_frame = ttk.Frame(container)
        table_frame.pack(fill="both", expand=True)
        columns = ("name", "rank", "status", "total")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=18)
        self.tree.heading("name", text=t("payroll.col_name"))
        self.tree.heading("rank", text=t("payroll.col_rank"))
        self.tree.heading("status", text=t("payroll.col_status"))
        self.tree.heading("total", text=t("payroll.col_total"))
        self.tree.column("name", width=260, anchor="w", stretch=True)
        self.tree.column("rank", width=220, anchor="w")
        self.tree.column("status", width=140, anchor="center")
        self.tree.column("total", width=160, anchor="e")
        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.tag_configure("done", foreground="#198754")
        self.tree.bind("<Double-1>", lambda _e: self._open_selected())

        footer = ttk.Frame(container)
        footer.pack(fill="x", pady=(10, 0))
        ttk.Button(
            footer, text=t("payroll.btn_enter"), bootstyle=PRIMARY, command=self._open_selected
        ).pack(side="left")

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        if not hasattr(self, "tree"):
            return
        t = self.i18n.t
        self.tree.delete(*self.tree.get_children())
        self._employees = {}

        members = self.service.payable_members()
        totals = {row.employee_id: row.result.total for row in self.service.build_rows()}
        for employee in members:
            iid = str(employee.id)
            self._employees[iid] = employee
            done = employee.id in totals
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    employee.name,
                    self.i18n.job_label(int(employee.job_role)),
                    t("payroll.status_done") if done else t("payroll.status_pending"),
                    format_amount(totals[employee.id]) if done else "—",
                ),
                tags=("done",) if done else (),
            )

        completed = len(members) - self.service.pending_count()
        self.progress_label.configure(
            text=t("payroll.progress", done=completed, total=len(members))
            if members
            else t("payroll.no_members")
        )

    def apply_language(self) -> None:
        self._build()
        self.refresh()

    # ------------------------------------------------------------------ actions
    def _selected_employee(self):
        sel = self.tree.selection()
        if not sel:
            return None
        return self._employees.get(sel[0])

    def _open_selected(self) -> None:
        employee = self._selected_employee()
        if employee is None:
            show_notification("warning", title=self.i18n.t("title.validation"),
                              message=self.i18n.t("payroll.select_member"))
            return
        PayrollMemberDialog(
            self.root,
            self.i18n,
            self.service,
            self.settings,
            employee,
            on_saved=self.refresh,
        )

    def _show_final(self) -> None:
        rows = self.service.build_rows()
        if not rows:
            show_notification("info", title=self.i18n.t("payroll.final_title"),
                              message=self.i18n.t("payroll.final_empty"))
            return
        PayrollResultDialog(
            self.root,
            self.i18n,
            rows,
            pending=self.service.pending_count(),
        )

    def _reset(self) -> None:
        t = self.i18n.t
        if not ask_confirm(self.root, t("title.confirm_delete"), t("payroll.confirm_reset")):
            return
        self.service.clear_all_entries()
        self.refresh()

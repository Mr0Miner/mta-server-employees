from datetime import date
import tkinter as tk
from typing import Callable

import ttkbootstrap as ttk
from ttkbootstrap.constants import PRIMARY, SECONDARY

from core.database import DatabaseError
from services.employee_service import EmployeeService, ValidationError
from core.i18n import I18n
from ui.notification import show_notification
from ui.widgets import EmployeeFormFrame


class AddEmployeeDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        service: EmployeeService,
        i18n: I18n,
        on_added: Callable[[], None],
    ):
        super().__init__(parent)
        self.parent = parent
        self.service = service
        self.i18n = i18n
        self.on_added = on_added

        self.title(self.i18n.t("dialog.add_employee"))

        self.geometry("540x360")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        # Center over the parent the first time the dialog is shown.
        self.bind("<Map>", self._on_first_map)
        self._build()

    def _on_first_map(self, _event=None) -> None:
        """Center over the parent the first time the dialog is shown."""
        self.unbind("<Map>")
        self._apply_center()

    def _apply_center(self) -> None:
        try:
            self.update_idletasks()
            # Read the configured size from the geometry string (the window may
            # not be fully realized yet, so winfo_width/Height could report 1).
            # Setting the position only (+x+y) keeps the 540x360 size intact.
            wh = self.geometry().split("+")[0].split("-")[0]
            dw, dh = (int(p) for p in wh.split("x")) if "x" in wh else (540, 360)
            px = self.parent.winfo_rootx()
            py = self.parent.winfo_rooty()
            pw = self.parent.winfo_width()
            ph = self.parent.winfo_height()
            x = px + max(0, (pw - dw) // 2)
            y = py + max(0, (ph - dh) // 2)
            self.geometry(f"+{x}+{y}")
        except (tk.TclError, ValueError):
            pass

    def _build(self) -> None:
        container = ttk.Frame(self, padding=20)
        container.pack(fill="both", expand=True)

        ttk.Label(
            container,
            text=self.i18n.t("dialog.add_employee"),
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w", pady=(0, 15))

        self.form = EmployeeFormFrame(container, self.i18n, title_key="form.employee_details")
        self.form.pack(fill="x")
        self.form.join_date_var.set(date.today().strftime("%Y-%m-%d"))

        btn_frame = ttk.Frame(container)
        btn_frame.pack(fill="x", pady=(20, 0))

        ttk.Button(
            btn_frame,
            text=self.i18n.t("btn.add_employee"),
            bootstyle=PRIMARY,
            command=self._submit,
        ).pack(side="left", padx=(0, 8))
        ttk.Button(
            btn_frame,
            text=self.i18n.t("btn.add_employee_woc"),
            bootstyle=PRIMARY,
            command=self._submit_woc,
        ).pack(side="left")
        ttk.Button(
            btn_frame,
            text=self.i18n.t("btn.clear_form"),
            bootstyle=SECONDARY,
            command=self._clear,
        ).pack(side="left", padx=(8, 0))
        ttk.Button(
            btn_frame,
            text=self.i18n.t("btn.cancel"),
            bootstyle=SECONDARY,
            command=self.destroy,
        ).pack(side="left", padx=(8, 0))



    def _clear(self) -> None:
        self.form.clear()
        self.form.join_date_var.set(date.today().strftime("%Y-%m-%d"))

    def _submit(self) -> None:
        name, referral, job_role, join_date = self.form.get_values()
        try:
            employee = self.service.add_employee(name, referral, job_role, join_date)
            show_notification(
                "success",
                title=self.i18n.t("title.success"),
                message=self.i18n.t("msg.added", name=employee.name),
            )
            self._clear()
            self.on_added()
            self.destroy()
        except ValidationError as exc:
            show_notification(
                "error",
                title=self.i18n.t("title.validation"),
                message=self.i18n.translate_error(str(exc)),
            )
        except DatabaseError as exc:
            show_notification(
                "error",
                title=self.i18n.t("title.database"),
                message=self.i18n.translate_error(str(exc)),
            )

    def _submit_woc(self) -> None:
        name, referral, job_role, join_date = self.form.get_values()
        try:
            employee = self.service.add_employee(name, referral, job_role, join_date)
            show_notification(
                "success",
                title=self.i18n.t("title.success"),
                message=self.i18n.t("msg.added", name=employee.name),
            )
            self._clear()
            self.on_added()
        except ValidationError as exc:
            show_notification(
                "error",
                title=self.i18n.t("title.validation"),
                message=self.i18n.translate_error(str(exc)),
            )
        except DatabaseError as exc:
            show_notification(
                "error",
                title=self.i18n.t("title.database"),
                message=self.i18n.translate_error(str(exc)),
            )

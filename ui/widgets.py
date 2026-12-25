import tkinter as tk
import weakref
from typing import Callable, Optional

import ttkbootstrap as ttk
from ttkbootstrap.constants import PRIMARY, SECONDARY

from core.constants import JOB_POSITION_CHOICES
from core.database import DatabaseError
from services.employee_service import EmployeeService, ValidationError
from core.i18n import I18n
from core.models import Employee
from ui.notification import ask_confirm, show_notification


def label_frame(parent, text: str, pad: int = 10):
    frame = ttk.LabelFrame(parent, text=text)
    body = ttk.Frame(frame)
    body.pack(fill="both", expand=True, padx=pad, pady=pad)
    return frame, body


_SCROLL_AREAS: "weakref.WeakSet[tk.Canvas]" = weakref.WeakSet()
_WHEEL_BOUND = False


def _scroll_area_for(widget) -> Optional[tk.Canvas]:
    """The innermost scrollable area that contains ``widget`` (or None)."""
    current = widget
    while current is not None:
        if current in _SCROLL_AREAS:
            return current
        current = getattr(current, "master", None)
    return None


def _on_mouse_wheel(event) -> None:
    """Scroll the scrollable area under the pointer (one handler for every area)."""
    try:
        target = event.widget.winfo_containing(event.x_root, event.y_root)
    except (tk.TclError, AttributeError):
        return
    if target is None or target.winfo_class() in ("Treeview", "Text", "Listbox"):
        return  # these scroll themselves
    canvas = _scroll_area_for(target)
    if canvas is None:
        return
    if getattr(event, "num", None) == 4:
        step = -1
    elif getattr(event, "num", None) == 5:
        step = 1
    elif event.delta:
        step = -1 if event.delta > 0 else 1
    else:
        return
    canvas.yview_scroll(step, "units")


def scrollable_area(parent) -> tuple:
    """A vertically scrollable area. Returns ``(outer, inner)``.

    Pack ``outer`` where the content goes and place the content inside ``inner``.
    The mouse wheel scrolls the area the pointer is over.
    """
    global _WHEEL_BOUND
    outer = ttk.Frame(parent)
    canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0)
    scrollbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
    inner = ttk.Frame(canvas)
    window = canvas.create_window((0, 0), window=inner, anchor="nw")
    inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda e: canvas.itemconfig(window, width=e.width))
    canvas.configure(yscrollcommand=scrollbar.set)
    # The scrollbar must be packed first: a canvas packed first with expand=True
    # would take all the width and leave the scrollbar with no room.
    scrollbar.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)

    _SCROLL_AREAS.add(canvas)
    if not _WHEEL_BOUND:
        canvas.bind_all("<MouseWheel>", _on_mouse_wheel, add="+")
        canvas.bind_all("<Button-4>", _on_mouse_wheel, add="+")
        canvas.bind_all("<Button-5>", _on_mouse_wheel, add="+")
        _WHEEL_BOUND = True
    return outer, inner


class EmployeeFormFrame(ttk.Frame):
    def __init__(self, parent, i18n: I18n, title_key: str = "form.employee_details"):
        super().__init__(parent)
        self.i18n = i18n
        self.title_key = title_key
        outer, self.form_body = label_frame(self, i18n.t(title_key), pad=15)
        self.outer = outer
        outer.pack(fill="both", expand=True)
        self._build()

    def _build(self) -> None:
        self.name_label = ttk.Label(self.form_body, text=self.i18n.t("form.name"))
        self.name_label.grid(row=0, column=0, sticky="w", pady=4)
        self.name_var = tk.StringVar()
        ttk.Entry(self.form_body, textvariable=self.name_var, width=40).grid(
            row=0, column=1, sticky="ew", pady=4, padx=(8, 0)
        )

        self.referral_label = ttk.Label(self.form_body, text=self.i18n.t("form.referral"))
        self.referral_label.grid(row=1, column=0, sticky="w", pady=4)
        self.referral_var = tk.StringVar()
        ttk.Entry(self.form_body, textvariable=self.referral_var, width=40).grid(
            row=1, column=1, sticky="ew", pady=4, padx=(8, 0)
        )

        self.join_label = ttk.Label(self.form_body, text=self.i18n.t("form.join_date"))
        self.join_label.grid(row=2, column=0, sticky="w", pady=4)
        self.join_date_var = tk.StringVar()
        ttk.Entry(self.form_body, textvariable=self.join_date_var, width=40).grid(
            row=2, column=1, sticky="ew", pady=4, padx=(8, 0)
        )
        self.date_hint = ttk.Label(self.form_body, text=self.i18n.t("form.date_hint"), bootstyle=SECONDARY)
        self.date_hint.grid(row=2, column=2, sticky="w", padx=(8, 0))

        self.job_label = ttk.Label(self.form_body, text=self.i18n.t("form.job_position"))
        self.job_label.grid(row=3, column=0, sticky="w", pady=4)
        self.job_var = tk.StringVar()
        self.job_combo = ttk.Combobox(
            self.form_body,
            textvariable=self.job_var,
            values=self._job_values(),
            state="readonly",
            width=37,
        )
        self.job_combo.grid(row=3, column=1, sticky="ew", pady=4, padx=(8, 0))
        if JOB_POSITION_CHOICES:
            self.job_combo.current(0)

        self.form_body.columnconfigure(1, weight=1)

    def _job_values(self) -> list[str]:
        return [
            f"{num} - {self.i18n.job_label(num)}"
            for num, _ in JOB_POSITION_CHOICES
        ]

    def apply_language(self) -> None:
        self.outer.configure(text=self.i18n.t(self.title_key))
        self.name_label.configure(text=self.i18n.t("form.name"))
        self.referral_label.configure(text=self.i18n.t("form.referral"))
        self.join_label.configure(text=self.i18n.t("form.join_date"))
        self.date_hint.configure(text=self.i18n.t("form.date_hint"))
        self.job_label.configure(text=self.i18n.t("form.job_position"))
        current_role = None
        if self.job_var.get():
            try:
                current_role = int(self.job_var.get().split(" - ")[0])
            except ValueError:
                pass
        self.job_combo.configure(values=self._job_values())
        if current_role is not None:
            self.job_var.set(f"{current_role} - {self.i18n.job_label(current_role)}")
        elif JOB_POSITION_CHOICES:
            self.job_combo.current(0)

    def clear(self) -> None:
        self.name_var.set("")
        self.referral_var.set("")
        self.join_date_var.set("")
        if JOB_POSITION_CHOICES:
            self.job_combo.current(0)

    def populate(self, employee: Employee) -> None:
        self.name_var.set(employee.name)
        self.referral_var.set(employee.referral)
        self.join_date_var.set(employee.join_date)
        self.job_var.set(f"{employee.job_role} - {self.i18n.job_label(employee.job_role)}")

    def get_job_role(self) -> int:
        return int(self.job_var.get().split(" - ")[0])

    def get_values(self) -> tuple:
        return (
            self.name_var.get(),
            self.referral_var.get(),
            self.get_job_role(),
            self.join_date_var.get(),
        )


class EditEmployeeDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        service: EmployeeService,
        i18n: I18n,
        employee: Employee,
        on_saved: Callable[[], None],
    ):
        super().__init__(parent)
        self.parent = parent
        self.service = service
        self.i18n = i18n
        self.employee = employee
        self.on_saved = on_saved

        self.title(self.i18n.t("dialog.edit_employee"))
        self.geometry("520x320")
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
            wh = self.geometry().split("+")[0].split("-")[0]
            dw, dh = (int(p) for p in wh.split("x")) if "x" in wh else (520, 320)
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
        self.form = EmployeeFormFrame(
            self,
            self.i18n,
            title_key="dialog.edit_employee",
        )
        self.form.pack(fill="both", expand=True, padx=15, pady=15)
        self.form.populate(self.employee)

        btn_frame = ttk.Frame(self)
        btn_frame.pack(fill="x", padx=15, pady=(0, 15))

        self.save_btn = ttk.Button(
            btn_frame, text=self.i18n.t("btn.save"), bootstyle=PRIMARY, command=self._save
        )
        self.save_btn.pack(side="left", padx=(0, 8))
        self.cancel_btn = ttk.Button(
            btn_frame, text=self.i18n.t("btn.cancel"), bootstyle=SECONDARY, command=self.destroy
        )
        self.cancel_btn.pack(side="left")

    def _save(self) -> None:
        name, referral, job_role, join_date = self.form.get_values()
        try:
            self.service.update_employee(self.employee.id, name, referral, job_role, join_date)
            show_notification(
                "success",
                title=self.i18n.t("title.success"),
                message=self.i18n.t("msg.updated"),
            )
            self.on_saved()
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

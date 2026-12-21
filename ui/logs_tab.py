import ttkbootstrap as ttk
from ttkbootstrap.constants import DANGER

from core.database import DatabaseError
from services.employee_service import EmployeeService
from core.i18n import I18n
from ui.notification import ask_confirm, show_notification


class LogsTab:
    def __init__(self, parent, service: EmployeeService, i18n: I18n):
        self.parent = parent
        self.service = service
        self.i18n = i18n
        self._build()

    def _build(self) -> None:
        for widget in self.parent.winfo_children():
            widget.destroy()

        container = ttk.Frame(self.parent, padding=15)
        container.pack(fill="both", expand=True)

        header = ttk.Frame(container)
        header.pack(fill="x", pady=(0, 10))
        self.title_label = ttk.Label(
            header, text=self.i18n.t("label.activity_logs"), font=("Segoe UI", 14, "bold")
        )
        self.title_label.pack(side="left")
        self.refresh_btn = ttk.Button(
            header, text=self.i18n.t("btn.refresh"), command=self.refresh
        )
        self.refresh_btn.pack(side="right", padx=(0, 16))
        self.clear_btn = ttk.Button(
            header,
            text=self.i18n.t("btn.clear_logs"),
            command=self.clear_logs,
            bootstyle=DANGER,
        )
        self.clear_btn.pack(side="right")

        list_frame = ttk.Frame(container)
        list_frame.pack(fill="both", expand=True)

        self.tree = ttk.Treeview(
            list_frame,
            columns=("log_id", "timestamp", "action_text"),
            show="headings",
        )
        self.tree.heading("log_id", text=self.i18n.t("col.id"))
        self.tree.heading("timestamp", text=self.i18n.t("col.timestamp"))
        self.tree.heading("action_text", text=self.i18n.t("col.action"))
        self.tree.column("log_id", width=60, anchor="center")
        self.tree.column("timestamp", width=160, anchor="center")
        self.tree.column("action_text", width=600)

        scroll_y = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        scroll_x = ttk.Scrollbar(list_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll_y.grid(row=0, column=1, sticky="ns")
        scroll_x.grid(row=1, column=0, sticky="ew")
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)

        self.refresh()

    def apply_language(self) -> None:
        self._build()

    def refresh(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)

        for log in self.service.get_logs():
            self.tree.insert(
                "",
                "end",
                values=(log.log_id, log.timestamp, log.action_text),
            )

    def clear_logs(self) -> None:
        if not self.service.get_logs():
            return

        if not ask_confirm(
            self.parent,
            self.i18n.t("title.clear_logs"),
            self.i18n.t("msg.confirm_clear_logs"),
        ):
            return

        try:
            self.service.clear_logs()
            show_notification(
                "success",
                title=self.i18n.t("title.deleted"),
                message=self.i18n.t("msg.logs_cleared"),
            )
            self.refresh()
        except DatabaseError as exc:
            show_notification(
                "error",
                title=self.i18n.t("title.clear_logs_failed"),
                message=self.i18n.translate_error(str(exc)),
            )

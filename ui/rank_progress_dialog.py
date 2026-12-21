import tkinter as tk

import ttkbootstrap as ttk
from matplotlib.figure import Figure

from services.charts import ChartService
from core.i18n import I18n
from core.models import Employee
from services.rank_service import RankService
from ui.widgets import label_frame


class RankProgressDialog(tk.Toplevel):
    def __init__(self, parent, employee: Employee, i18n: I18n):
        super().__init__(parent)
        self.employee = employee
        self.i18n = i18n
        self.progress = RankService.calculate_progress(employee)
        self.chart_service = ChartService()

        self.title(self.i18n.t("rank.title", name=employee.name))
        self.geometry("820x560")
        self.minsize(680, 480)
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
            dw, dh = (int(p) for p in wh.split("x")) if "x" in wh else (820, 560)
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
        container = ttk.Frame(self, padding=15)
        container.pack(fill="both", expand=True)

        info_frame = ttk.Frame(container)
        info_frame.pack(fill="x", pady=(0, 10))

        lines = [
            self.i18n.t("rank.join_date", date=self.progress.join_date.strftime("%Y-%m-%d")),
            self.i18n.t("rank.days_employed", days=self.progress.days_employed),
            self.i18n.t(
                "rank.assigned",
                name=self.progress.current_rank_name,
                role=self.employee.job_role,
            ),
            self.i18n.t(
                "rank.eligible",
                name=self.progress.eligible_rank_name,
                rank=self.progress.eligible_rank,
            ),
        ]
        if self.progress.next_rank:
            lines.append(
                self.i18n.t(
                    "rank.days_until",
                    rank=self.progress.next_rank,
                    days=self.progress.days_until_next,
                )
            )
        else:
            lines.append(self.i18n.t("rank.max_reached"))

        for text in lines:
            ttk.Label(info_frame, text=text).pack(anchor="w", pady=1)

        time_frame = ttk.Frame(container)
        time_frame.pack(fill="x", pady=(0, 8))
        ttk.Label(
            time_frame,
            text=self.i18n.t(
                "rank.green_red",
                green=self.progress.green_days_passed,
                red=self.progress.red_days_remaining,
            ),
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w")

        legend = ttk.Frame(container)
        legend.pack(fill="x", pady=(0, 8))
        ttk.Label(legend, text=self.i18n.t("rank.green_label"), foreground="#2E7D32").pack(
            side="left", padx=(0, 15)
        )
        ttk.Label(legend, text=self.i18n.t("rank.red_label"), foreground="#C62828").pack(side="left")

        chart_frame = ttk.Frame(container)
        chart_frame.pack(fill="both", expand=True)

        figure = Figure(figsize=(7, 3.8), dpi=100)
        self.chart_service.create_rank_progress_chart(self.progress, figure)
        canvas = self.chart_service.embed_figure(chart_frame, figure)
        canvas.get_tk_widget().pack(fill="both", expand=True)

        seg_frame, seg_body = label_frame(container, self.i18n.t("rank.seg_title"), pad=8)
        seg_frame.pack(fill="x", pady=(10, 0))

        seg_tree = ttk.Treeview(
            seg_body,
            columns=("segment", "required", "passed", "remaining", "color"),
            show="headings",
            height=5,
        )
        seg_tree.heading("segment", text=self.i18n.t("rank.seg_segment"))
        seg_tree.heading("required", text=self.i18n.t("rank.seg_required"))
        seg_tree.heading("passed", text=self.i18n.t("rank.seg_passed"))
        seg_tree.heading("remaining", text=self.i18n.t("rank.seg_remaining"))
        seg_tree.heading("color", text=self.i18n.t("rank.seg_status"))
        for col, width in [("segment", 100), ("required", 110), ("passed", 100), ("remaining", 120), ("color", 90)]:
            seg_tree.column(col, width=width, anchor="center")
        seg_tree.pack(fill="x")

        for segment in self.progress.segments:
            status = self.i18n.t("rank.status_green") if segment.is_green else self.i18n.t("rank.status_red")
            seg_tree.insert(
                "",
                "end",
                values=(
                    f"Rank {segment.from_rank} → {segment.to_rank}",
                    segment.required_days,
                    segment.days_passed,
                    segment.days_remaining,
                    status,
                ),
            )

        table_frame, table_body = label_frame(container, self.i18n.t("rank.req_title"), pad=8)
        table_frame.pack(fill="x", pady=(10, 0))

        tree = ttk.Treeview(
            table_body,
            columns=("rank", "name", "required", "status", "remaining"),
            show="headings",
            height=6,
        )
        tree.heading("rank", text=self.i18n.t("rank.req_rank"))
        tree.heading("name", text=self.i18n.t("rank.req_name"))
        tree.heading("required", text=self.i18n.t("rank.req_required"))
        tree.heading("status", text=self.i18n.t("rank.req_status"))
        tree.heading("remaining", text=self.i18n.t("rank.req_remaining"))
        tree.column("rank", width=50, anchor="center")
        tree.column("name", width=120)
        tree.column("required", width=80, anchor="center")
        tree.column("status", width=100, anchor="center")
        tree.column("remaining", width=80, anchor="center")
        tree.pack(fill="x")

        for step in self.progress.steps:
            if step.rank == 1:
                required = "0"
                remaining = "-"
            else:
                required = str(step.min_days)
                remaining = "-" if step.reached else str(step.days_remaining)

            if step.rank == self.progress.current_rank:
                status = self.i18n.t("rank.status_current")
            elif step.rank < self.progress.current_rank:
                status = self.i18n.t("rank.status_passed")
            elif step.reached:
                status = self.i18n.t("rank.status_reached")
            else:
                status = self.i18n.t("rank.status_pending")

            tree.insert(
                "",
                "end",
                values=(step.rank, step.name, required, status, remaining),
            )

        ttk.Button(container, text=self.i18n.t("btn.cancel"), command=self.destroy).pack(
            anchor="e", pady=(10, 0)
        )

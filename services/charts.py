from typing import List, Optional, Tuple

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from core.constants import JOB_POSITIONS, get_rank_name
from services.rank_service import RankProgress


class ChartService:
    @staticmethod
    def create_job_role_bar_chart(
        counts: List[Tuple[int, int]],
        figure: Optional[Figure] = None,
    ) -> Figure:
        if figure is None:
            figure = Figure(figsize=(6, 4), dpi=100)

        figure.clear()
        ax = figure.add_subplot(111)

        role_ids = list(range(1, 10))
        count_map = {role: 0 for role in role_ids}
        for role, count in counts:
            count_map[role] = count

        labels = [f"{r}\n{get_rank_name(r)[:12]}" for r in role_ids]
        values = [count_map[r] for r in role_ids]

        bars = ax.bar(labels, values, color="#4472C4", edgecolor="#2F5597")
        ax.set_title("Employees per Job Position")
        ax.set_xlabel("Job Position")
        ax.set_ylabel("Count")
        ax.set_ylim(bottom=0)

        for bar, value in zip(bars, values):
            if value > 0:
                ax.text(
                    bar.get_x() + bar.get_width() / 2,
                    bar.get_height(),
                    str(value),
                    ha="center",
                    va="bottom",
                    fontsize=9,
                )

        figure.subplots_adjust(bottom=0.22, top=0.88, left=0.1, right=0.98)
        return figure

    @staticmethod
    def create_hiring_trend_chart(
        trend: List[Tuple[str, int]],
        figure: Optional[Figure] = None,
    ) -> Optional[Figure]:
        if not trend:
            return None

        if figure is None:
            figure = Figure(figsize=(6, 4), dpi=100)

        figure.clear()
        ax = figure.add_subplot(111)

        months = [item[0] for item in trend]
        counts = [item[1] for item in trend]

        ax.plot(months, counts, marker="o", color="#70AD47", linewidth=2)
        ax.set_title("Hiring Trend by Month")
        ax.set_xlabel("Month")
        ax.set_ylabel("New Hires")
        ax.tick_params(axis="x", rotation=30, labelsize=8)
        ax.set_ylim(bottom=0)
        figure.subplots_adjust(bottom=0.28, top=0.88, left=0.1, right=0.98)
        return figure

    @staticmethod
    def create_rank_progress_chart(
        progress: RankProgress,
        figure: Optional[Figure] = None,
    ) -> Figure:
        if figure is None:
            figure = Figure(figsize=(7, 3.5), dpi=100)

        figure.clear()
        ax = figure.add_subplot(111)

        ranks = list(range(1, 7))
        y_line = 0.5
        current = progress.current_rank

        for start_rank in range(1, 6):
            end_rank = start_rank + 1
            seg_color = "#2E7D32" if end_rank <= current else "#C62828"
            ax.plot(
                [start_rank, end_rank],
                [y_line, y_line],
                color=seg_color,
                linewidth=10,
                solid_capstyle="butt",
                zorder=1,
            )

        for step in progress.steps:
            color = "#2E7D32" if step.rank <= current else "#C62828"
            marker_edge = "#1B5E20" if step.rank <= current else "#B71C1C"
            ax.scatter(
                step.rank,
                y_line,
                s=180,
                color=color,
                edgecolors=marker_edge,
                linewidths=1.5,
                zorder=3,
            )
            label = f"{step.rank}\n{step.name}"
            if step.rank == 1:
                days_text = "Start"
            else:
                days_text = f"{step.min_days}+ days"
            ax.text(
                step.rank,
                y_line - 0.22,
                f"{label}\n({days_text})",
                ha="center",
                va="top",
                fontsize=8,
            )

        ax.axvline(current, color="#1565C0", linestyle="--", linewidth=1.5, alpha=0.8, zorder=2)
        ax.text(
            current,
            y_line + 0.18,
            f"Current: {progress.current_rank_name}",
            ha="center",
            va="bottom",
            fontsize=9,
            color="#1565C0",
            fontweight="bold",
        )

        summary = (
            f"Green: {progress.green_days_passed} days passed  |  "
            f"Red: {progress.red_days_remaining} days remaining"
        )
        ax.text(
            3.5,
            0.92,
            summary,
            ha="center",
            va="top",
            fontsize=9,
            transform=ax.transData,
            bbox=dict(boxstyle="round,pad=0.35", facecolor="#F5F5F5", edgecolor="#BDBDBD"),
        )

        for segment in progress.segments:
            mid_x = (segment.from_rank + segment.to_rank) / 2
            if segment.is_green:
                label = f"{segment.days_passed}/{segment.required_days}d"
                color = "#1B5E20"
            else:
                label = f"{segment.days_remaining}d left"
                color = "#B71C1C"
            ax.text(
                mid_x,
                y_line + 0.08,
                label,
                ha="center",
                va="bottom",
                fontsize=7,
                color=color,
            )

        ax.set_xlim(0.5, 6.5)
        ax.set_ylim(0.0, 1.0)
        ax.set_xticks(ranks)
        ax.set_xticklabels([str(r) for r in ranks])
        ax.set_yticks([])
        ax.set_xlabel("Rank Level (1 – 6)")
        ax.set_title(f"Rank Progress — {progress.employee_name}", fontsize=11, pad=10)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_visible(False)

        figure.subplots_adjust(bottom=0.35, top=0.82, left=0.06, right=0.98)
        return figure

    @staticmethod
    def embed_figure(parent, figure: Figure) -> FigureCanvasTkAgg:
        canvas = FigureCanvasTkAgg(figure, master=parent)
        canvas.draw()
        return canvas

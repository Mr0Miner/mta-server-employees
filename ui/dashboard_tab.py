"""Control Center — stats, shift distribution, recent activity, rank breakdown."""

from __future__ import annotations

import threading
import tkinter as tk
from datetime import datetime

import ttkbootstrap as ttk
from ttkbootstrap.constants import INFO, SECONDARY

from services.employee_service import EmployeeService
from core.i18n import I18n
from ui.widgets import label_frame

_STAT_ICONS = {
    "total":    "\U0001f465",
    "active":   "⏱",
    "capacity": "\U0001f4ca",
    "kicks":    "\U0001f6ab",
}

_EVENT_LABELS = {
    "shift_start": "Shift Start",
    "shift_end":   "Shift End",
    "kick":        "Kick",
    "sync":        "Sync",
    "add":         "Add",
    "delete":      "Delete",
    "other":       "Activity",
}


class DashboardTab:
    def __init__(self, parent, service: EmployeeService, i18n: I18n, settings=None, db=None):
        self.parent = parent
        self.service = service
        self.db = db if db is not None else service.db
        self.i18n = i18n
        self.settings = settings
        self._loading = False
        self._destroyed = False
        self._last_updated: str | None = None
        self._last_dark: bool | None = None
        self.total_var = tk.StringVar(value="—")
        self.active_var = tk.StringVar(value="—")
        self.capacity_var = tk.StringVar(value="—")
        self.capacity_sub_var = tk.StringVar(value="")
        self.kicks_var = tk.StringVar(value="—")
        self.updated_var = tk.StringVar(value="")
        self.rank_canvas: tk.Canvas | None = None
        self._rank_data: list[tuple[int, int]] = []
        self._build()
        try:
            self._last_dark = bool(getattr(self.settings, "dark_mode", False)) if self.settings else False
        except Exception:
            self._last_dark = False
        self.refresh()
        try:
            self.parent.after(400, self._poll_theme)
        except Exception:
            pass

    def _t(self, key: str, **kw) -> str:
        try:
            return self.i18n.t(key, **kw)
        except Exception:
            return key

    def _build(self) -> None:
        for w in self.parent.winfo_children():
            w.destroy()
        outer = ttk.Frame(self.parent, padding=15)
        outer.pack(fill="both", expand=True)
        header = ttk.Frame(outer)
        header.pack(fill="x", pady=(0, 10))
        self.title_lbl = ttk.Label(header, text=self._t("dashboard.control_center"), font=("Segoe UI", 16, "bold"))
        self.title_lbl.pack(side="left")
        self.refresh_btn = ttk.Button(header, text=self._t("dashboard.refresh"), bootstyle=INFO, width=12, command=self.refresh)
        self.refresh_btn.pack(side="right", padx=(8, 0))
        self._loading_lbl = ttk.Label(header, textvariable=self.updated_var, font=("Segoe UI", 8), bootstyle=SECONDARY)
        self._loading_lbl.pack(side="right", padx=(8, 0))
        stats = ttk.Frame(outer)
        stats.pack(fill="x", pady=(0, 10))
        for c in range(4):
            stats.columnconfigure(c, weight=1, uniform="stats")
        self._stat_card(stats, 0, "total",    self._t("dashboard.stats.total"),          self.total_var,    self._t("dashboard.stats.total"))
        self._stat_card(stats, 1, "active",   self._t("dashboard.stats.active_shifts"), self.active_var,   self._t("dashboard.stats.active_shifts"))
        self._stat_card(stats, 2, "capacity", self._t("dashboard.stats.capacity"),       self.capacity_var, self.capacity_sub_var, sub=True)
        self._stat_card(stats, 3, "kicks",    self._t("dashboard.stats.kicks_today"),    self.kicks_var,    self._t("dashboard.stats.kicks_today"))
        mid = ttk.Frame(outer)
        mid.pack(fill="both", expand=True, pady=(0, 10))
        mid.columnconfigure(0, weight=1, uniform="mid")
        mid.columnconfigure(1, weight=1, uniform="mid")
        mid.rowconfigure(0, weight=1)
        self.shift_frame, shift_body = label_frame(mid, self._t("dashboard.shift_distribution"), pad=10)
        self.shift_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self._shift_body = shift_body
        self._shift_rows: list[ttk.Frame] = []
        self._shift_empty_lbl = ttk.Label(shift_body, text=self._t("dashboard.shift_distribution.empty"), bootstyle=SECONDARY)
        self.rank_frame, rank_body = label_frame(mid, self._t("dashboard.rank_distribution"), pad=10)
        self.rank_frame.grid(row=0, column=1, sticky="nsew")
        self._rank_body = rank_body
        self._rank_caption_var = tk.StringVar(value="")
        self._rank_caption = ttk.Label(rank_body, textvariable=self._rank_caption_var, font=("Segoe UI", 8), bootstyle=SECONDARY, wraplength=320)
        self._rank_caption.pack(anchor="w", pady=(0, 6))
        bg = self._rank_canvas_bg()
        self.rank_canvas = tk.Canvas(rank_body, height=220, highlightthickness=0, bg=bg)
        self.rank_canvas.pack(fill="both", expand=True)
        self.rank_canvas.bind("<Configure>", lambda _e: self._draw_rank_bars())
        self.activity_frame, activity_body = label_frame(outer, self._t("dashboard.recent_activity"), pad=10)
        self.activity_frame.pack(fill="both", expand=False, pady=(0, 0))
        self.activity_tree = ttk.Treeview(activity_body, columns=("time", "event", "detail"), show="headings", height=6)
        self.activity_tree.heading("time", text=self._t("dashboard.recent_activity.col_time"))
        self.activity_tree.heading("event", text=self._t("dashboard.recent_activity.col_event"))
        self.activity_tree.heading("detail", text=self._t("dashboard.recent_activity.col_detail"))
        self.activity_tree.column("time", width=140, anchor="center", stretch=False)
        self.activity_tree.column("event", width=110, anchor="center", stretch=False)
        self.activity_tree.column("detail", width=420)
        vsb = ttk.Scrollbar(activity_body, orient="vertical", command=self.activity_tree.yview)
        self.activity_tree.configure(yscrollcommand=vsb.set)
        self.activity_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._activity_empty_lbl = ttk.Label(activity_body, text=self._t("dashboard.recent_activity.empty"), bootstyle=SECONDARY)

    def _rank_canvas_bg(self) -> str:
        try:
            is_dark = bool(getattr(self.settings, "dark_mode", False)) if self.settings else False
        except Exception:
            is_dark = False
        return "#2b2b2e" if is_dark else "#ffffff"

    def _rank_fg(self) -> str:
        try:
            is_dark = bool(getattr(self.settings, "dark_mode", False)) if self.settings else False
        except Exception:
            is_dark = False
        return "#e6e7ea" if is_dark else "#333333"

    def _rank_track_bg(self) -> str:
        try:
            is_dark = bool(getattr(self.settings, "dark_mode", False)) if self.settings else False
        except Exception:
            is_dark = False
        return "#3a3d44" if is_dark else "#e9ecef"

    def _poll_theme(self) -> None:
        if self._destroyed:
            return
        try:
            cur = bool(getattr(self.settings, "dark_mode", False)) if self.settings else False
            if cur != self._last_dark:
                self._last_dark = cur
                if self.rank_canvas is not None:
                    try:
                        self.rank_canvas.configure(bg=self._rank_canvas_bg())
                    except Exception:
                        pass
                self._draw_rank_bars()
        except Exception:
            pass
        try:
            self.parent.after(400, self._poll_theme)
        except Exception:
            pass

    def _stat_card(self, parent, col: int, key: str, title: str, var: tk.StringVar, caption: str, sub: bool = False):
        card, body = label_frame(parent, title, pad=10)
        card.grid(row=0, column=col, sticky="nsew", padx=(0, 6) if col < 3 else (0, 0))
        top = ttk.Frame(body)
        top.pack(fill="x")
        icon = _STAT_ICONS.get(key, "")
        ttk.Label(top, text=icon, font=("Segoe UI", 16)).pack(side="left", padx=(0, 8))
        ttk.Label(top, textvariable=var, font=("Segoe UI", 18, "bold")).pack(side="left")
        if sub:
            ttk.Label(body, textvariable=self.capacity_sub_var, font=("Segoe UI", 8), bootstyle=SECONDARY).pack(anchor="w", pady=(4, 0))
        else:
            ttk.Label(body, text=caption, font=("Segoe UI", 8), bootstyle=SECONDARY).pack(anchor="w", pady=(4, 0))

    def refresh(self) -> None:
        if self._destroyed:
            return
        if self._loading:
            try:
                self.parent.after(8000, lambda: self._set_loading(False) if self._loading else None)
            except Exception:
                pass
            return
        self._set_loading(True)
        threading.Thread(target=self._load_in_background, daemon=True).start()

    def _set_loading(self, loading: bool) -> None:
        self._loading = loading
        try:
            state = "disabled" if loading else "normal"
            self.refresh_btn.configure(state=state)
            self.updated_var.set(self._t("dashboard.loading") if loading else (self._last_updated or ""))
        except Exception:
            pass

    def _load_in_background(self) -> None:
        summary: dict | None = None
        shift_dist: dict | None = None
        recent: list | None = None
        rank_dist: list | None = None
        error: str | None = None
        try:
            summary = self.service.get_dashboard_summary()
        except Exception as exc:
            error = str(exc)
            summary = {"total_employees": 0, "active_shifts": 0, "capacity_used": 0, "capacity_total": 16, "capacity_remaining": 16, "capacity_percent": 0, "kicks_24h": 0, "kicks_today": 0, "total": 0, "active": 0}
        try:
            shift_dist = self.service.get_shift_distribution()
        except Exception as exc:
            if error is None: error = str(exc)
            shift_dist = {"by_type": [], "by_location": []}
        try:
            recent = self.service.get_recent_activities(10)
        except Exception as exc:
            if error is None: error = str(exc)
            recent = []
        try:
            rank_dist = self.service.get_rank_distribution()
        except Exception as exc:
            if error is None: error = str(exc)
            rank_dist = [(i, 0) for i in range(1, 10)]
        def _apply():
            try:
                self._apply_data(summary or {}, shift_dist or {}, recent or [], rank_dist or [])
            except Exception as exc2:
                self._show_error(str(exc2))
            if error:
                try:
                    from ui.notification import show_notification
                    show_notification("warning", title=self._t("title.database"), message=error)
                except Exception:
                    pass
        try:
            self.parent.after(0, _apply)
        except Exception:
            try:
                _apply()
            except Exception:
                try: self._set_loading(False)
                except Exception: pass

    def _show_error(self, msg: str) -> None:
        self._set_loading(False)
        try:
            from ui.notification import show_notification
            show_notification("error", title=self._t("title.database"), message=msg)
        except Exception:
            pass

    def _apply_data(self, summary: dict, shift_dist: dict, recent: list, rank_dist: list) -> None:
        if self._destroyed:
            return
        try:
            self.total_var.set(str(summary.get("total_employees", summary.get("total", 0))))
            self.active_var.set(str(summary.get("active_shifts", summary.get("active", 0))))
            used = summary.get("capacity_used", 0)
            total = summary.get("capacity_total", 1) or 1
            pct = summary.get("capacity_percent", int(used / total * 100) if total else 0)
            self.capacity_var.set(f"{used} / {total}")
            self.capacity_sub_var.set(f"{pct}%  •  {summary.get('capacity_remaining', max(0, total - used))} {self._t('dashboard.stats.capacity_remaining')}")
            self.kicks_var.set(str(summary.get("kicks_24h", summary.get("kicks_today", 0))))
        except Exception:
            pass
        self._render_shift_distribution(shift_dist)
        self._render_recent(recent)
        self._rank_data = rank_dist
        self._render_rank_distribution()
        try:
            self._last_updated = self._t("dashboard.last_updated", time=datetime.now().strftime("%H:%M:%S"))
        except Exception:
            self._last_updated = datetime.now().strftime("%H:%M:%S")
        self._set_loading(False)

    def _render_shift_distribution(self, dist: dict) -> None:
        for fr in getattr(self, "_shift_rows", []):
            try: fr.destroy()
            except Exception: pass
        self._shift_rows = []
        body = self._shift_body
        try: self._shift_empty_lbl.pack_forget()
        except Exception: pass
        by_type = dist.get("by_type", []) if isinstance(dist, dict) else []
        by_loc = dist.get("by_location", []) if isinstance(dist, dict) else []
        if not by_type and not by_loc:
            self._shift_empty_lbl.configure(text=self._t("dashboard.shift_distribution.empty"))
            self._shift_empty_lbl.pack(anchor="w", pady=(8, 0))
            return
        if by_type:
            lbl = ttk.Label(body, text=self._t("dashboard.shift_distribution.by_type"), font=("Segoe UI", 8, "bold"), bootstyle=SECONDARY)
            lbl.pack(anchor="w", pady=(6, 2))
            self._shift_rows.append(lbl)  # type: ignore
            for stype, cnt in by_type:
                row = ttk.Frame(body)
                row.pack(fill="x", pady=2)
                self._shift_rows.append(row)
                ttk.Label(row, text=f"{stype}", width=12, anchor="w").pack(side="left")
                ttk.Label(row, text=str(cnt), width=4, anchor="center", font=("Segoe UI", 9, "bold")).pack(side="left", padx=(6, 0))
                bar = ttk.Progressbar(row, maximum=10, value=min(cnt, 10), bootstyle=INFO)
                bar.pack(side="left", fill="x", expand=True, padx=(8, 0))
        if by_loc:
            lbl2 = ttk.Label(body, text=self._t("dashboard.shift_distribution.by_location"), font=("Segoe UI", 8, "bold"), bootstyle=SECONDARY)
            lbl2.pack(anchor="w", pady=(10, 2))
            self._shift_rows.append(lbl2)  # type: ignore
            for loc, cnt, cap, pct in by_loc:
                row = ttk.Frame(body)
                row.pack(fill="x", pady=2)
                self._shift_rows.append(row)
                ttk.Label(row, text=f"{loc}", width=14, anchor="w").pack(side="left")
                if pct >= 100:
                    style = "danger"
                elif pct >= 50:
                    style = "warning"
                else:
                    style = "success"
                pb = ttk.Progressbar(row, maximum=cap, value=min(cnt, cap), bootstyle=style)
                pb.pack(side="left", fill="x", expand=True, padx=(8, 6))
                ttk.Label(row, text=f"{cnt}/{cap}  {pct}%", width=10, anchor="e", font=("Segoe UI", 8)).pack(side="left")

    def _render_recent(self, items: list) -> None:
        tree = self.activity_tree
        for iid in tree.get_children():
            tree.delete(iid)
        if not items:
            self._show_activity_empty(True)
            return
        self._show_activity_empty(False)
        for row in items:
            ts = row.get("timestamp", "")[11:19] if len(row.get("timestamp", "")) >= 19 else row.get("timestamp", "")
            et = row.get("event_type", "other")
            label = _EVENT_LABELS.get(et, et)
            detail = row.get("detail", row.get("action_text", ""))[:120]
            tree.insert("", "end", values=(ts, label, detail))

    def _show_activity_empty(self, show: bool) -> None:
        try:
            if show:
                if not self._activity_empty_lbl.winfo_ismapped():
                    self._activity_empty_lbl.pack(anchor="w", pady=(8, 0))
            else:
                self._activity_empty_lbl.pack_forget()
        except Exception:
            pass

    def _render_rank_distribution(self) -> None:
        data = self._rank_data or []
        total = sum(c for _, c in data)
        if not data or total == 0:
            self._rank_caption_var.set(self._t("dashboard.rank_distribution.empty"))
            if self.rank_canvas:
                self.rank_canvas.delete("all")
            return
        top_role, top_cnt = max(data, key=lambda x: x[1])
        try:
            top_name = self.i18n.job_label(top_role)
        except Exception:
            top_name = f"Rank {top_role}"
        self._rank_caption_var.set(self._t("dashboard.rank_distribution.most", name=top_name, count=top_cnt))
        self._draw_rank_bars()

    def _draw_rank_bars(self) -> None:
        canvas = self.rank_canvas
        if canvas is None or not self._rank_data:
            return
        try:
            canvas.delete("all")
            w = canvas.winfo_width()
            h = canvas.winfo_height()
            if w < 10 or h < 10:
                canvas.after(80, self._draw_rank_bars)
                return
            data = self._rank_data
            max_cnt = max((c for _, c in data), default=1) or 1
            n = len(data)
            pad_left = 78
            pad_right = 36
            pad_top = 6
            pad_bottom = 6
            row_h = max(14, (h - pad_top - pad_bottom) / max(n, 1))
            bar_h = max(8, row_h - 6)
            avail_w = w - pad_left - pad_right
            colors = ["#4e79a7", "#59a14f", "#e15759", "#f1be3a", "#76b7b2", "#ed6a45", "#b07aa1", "#9c755f", "#bab0ac"]
            fg = self._rank_fg()
            track_bg = self._rank_track_bg()
            for idx, (role, cnt) in enumerate(data):
                y = pad_top + idx * row_h + (row_h - bar_h) / 2
                try:
                    name = self.i18n.job_label(role)
                except Exception:
                    name = f"Rank {role}"
                if len(name) > 18:
                    name = name[:17] + "…"
                canvas.create_text(6, y + bar_h / 2, text=f"{name}", anchor="w", font=("Segoe UI", 8), fill=fg)
                x0 = pad_left
                x1 = pad_left + avail_w
                canvas.create_rectangle(x0, y, x1, y + bar_h, fill=track_bg, outline="", width=0)
                fill_w = (cnt / max_cnt) * avail_w if max_cnt else 0
                fill = colors[idx % len(colors)]
                if cnt > 0 and fill_w > 1:
                    canvas.create_rectangle(x0, y, x0 + fill_w, y + bar_h, fill=fill, outline="", width=0)
                canvas.create_text(x1 + 6, y + bar_h / 2, text=str(cnt), anchor="w", font=("Segoe UI", 8, "bold"), fill=fg)
        except tk.TclError:
            pass

    def apply_language(self) -> None:
        self._build()
        try:
            self._last_dark = bool(getattr(self.settings, "dark_mode", False)) if self.settings else False
        except Exception:
            self._last_dark = False
        try:
            if self.rank_canvas is not None:
                self.rank_canvas.configure(bg=self._rank_canvas_bg())
        except Exception:
            pass
        self.refresh()

    def destroy(self) -> None:
        self._destroyed = True
        try:
            self.parent.after_cancel(getattr(self, "_refresh_after_id", None))
        except Exception:
            pass

    def _has_key(self, key: str) -> bool:
        try:
            return self.i18n.t(key) != key
        except Exception:
            return False

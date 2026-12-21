"""A warm, visual guided tour for first-time users.

The tour is built for people who have never used the app before:

* one idea per screen, written in short, everyday language;
* an illustration that shows what the screen looks like;
* a friendly progress bar, big buttons and keyboard shortcuts;
* full Persian (RTL) support.

The dialog is opened either automatically on the first launch (see
``ui/app.py``) or on demand from Settings (:mod:`ui.settings_tab`).
It keeps the same public API as before::

    OnboardingDialog(parent, i18n, on_complete=None, settings=None).show()
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, List, Optional

import ttkbootstrap as ttk
from ttkbootstrap.constants import PRIMARY, SECONDARY

# Emoji render nicely through this Windows font across the whole tour.
_EMOJI_FONT = "Segoe UI Emoji"
_TEXT_FONT = "Segoe UI"


# ---------------------------------------------------------------------------
# Content description.  Every visible string lives in :mod:`i18n` under the
# ``tour.*`` namespace, so the tour is translated like the rest of the app.
# ---------------------------------------------------------------------------
_STEP_DEFS = [
    {"key": "welcome", "icon": "👋", "accent": "#4f8ef7", "draw": "welcome", "bullets": 3},
    {"key": "dashboard", "icon": "📊", "accent": "#06b6d4", "draw": "dashboard", "bullets": 4},
    {"key": "employees", "icon": "👥", "accent": "#22c55e", "draw": "employees", "bullets": 4},
    {"key": "shifts", "icon": "⏰", "accent": "#f59e0b", "draw": "shifts", "bullets": 4},
    {"key": "messages", "icon": "💬", "accent": "#8b5cf6", "draw": "messages", "bullets": 3},
    {"key": "settings", "icon": "⚙️", "accent": "#ec4899", "draw": "settings", "bullets": 5},
    {"key": "done", "icon": "🚀", "accent": "#4f8ef7", "draw": "done", "bullets": 4},
]

# A small, cheerful palette used by the illustrations.  These read well on
# both the light and the dark theme.
_PALETTE = ["#4f8ef7", "#22c55e", "#f59e0b", "#8b5cf6", "#ec4899", "#06b6d4"]


class OnboardingStep:
    """A single, ready-to-render tutorial screen."""

    def __init__(
        self,
        key: str,
        icon: str,
        accent: str,
        draw: str,
        title: str,
        intro: str,
        bullets: List[str],
    ):
        self.key = key
        self.icon = icon
        self.accent = accent
        self.draw = draw
        self.title = title
        self.intro = intro
        self.bullets = bullets


class OnboardingDialog:
    """The guided-tour window (a dim backdrop + a centred card)."""

    CARD_W = 920
    CARD_H = 600
    ILLUS_W = 340
    ILLUS_H = 320

    def __init__(
        self,
        parent: tk.Widget,
        i18n,
        on_complete: Optional[Callable[[], None]] = None,
        settings=None,
    ):
        self.parent = parent
        self.i18n = i18n
        self.on_complete = on_complete
        self.settings = settings
        self.rtl = bool(getattr(i18n, "is_rtl", False))

        self.steps: List[OnboardingStep] = self._create_steps()
        self.current_step_index = 0
        self._closing = False

        self.overlay: Optional[tk.Toplevel] = None
        self.dialog: Optional[ttk.Toplevel] = None
        self.root_window = parent.winfo_toplevel()

        self._resolve_theme()
        self._palette()

        # Clamp the card to the available screen so it always fits.
        sw = self.root_window.winfo_screenwidth()
        sh = self.root_window.winfo_screenheight()
        self.card_w = min(self.CARD_W, max(640, sw - 60))
        self.card_h = min(self.CARD_H, max(480, sh - 80))
        self.wrap = max(240, self.card_w - 56 - self.ILLUS_W - 40)

        self._build_overlay()
        self._build_card()
        self._bind_keys()
        # Keep the dim overlay pinned to the main window when it moves / resizes.
        self.root_window.bind("<Configure>", lambda _e: self._reposition_overlay(), add="+")

    # -- Setup helpers -----------------------------------------------------

    def _resolve_theme(self) -> None:
        """Work out whether the app is currently in dark mode."""
        self.is_dark = False
        if self.settings is not None:
            try:
                self.is_dark = bool(self.settings.dark_mode)
                return
            except Exception:
                pass
        try:
            self.is_dark = ttk.Style().theme_use() == "darkly"
        except Exception:
            self.is_dark = False

    def _palette(self) -> None:
        if self.is_dark:
            self.C_bg = "#1e2126"
            self.C_panel = "#282c33"
            self.C_panel2 = "#31363f"
            self.C_border = "#3a404a"
            self.C_text = "#e9ecef"
            self.C_muted = "#9aa4b2"
        else:
            self.C_bg = "#ffffff"
            self.C_panel = "#f5f7fb"
            self.C_panel2 = "#ffffff"
            self.C_border = "#e6e9f0"
            self.C_text = "#1f2937"
            self.C_muted = "#6b7280"

    def _create_steps(self) -> List[OnboardingStep]:
        t = self.i18n.t
        steps: List[OnboardingStep] = []
        for spec in _STEP_DEFS:
            key = spec["key"]
            bullets = [t(f"tour.{key}.b{i}") for i in range(1, spec["bullets"] + 1)]
            steps.append(
                OnboardingStep(
                    key=key,
                    icon=spec["icon"],
                    accent=spec["accent"],
                    draw=spec["draw"],
                    title=t(f"tour.{key}.title"),
                    intro=t(f"tour.{key}.intro"),
                    bullets=bullets,
                )
            )
        return steps

    # -- Colour utilities --------------------------------------------------

    @staticmethod
    def _hex(color: str):
        color = color.lstrip("#")
        return tuple(int(color[i : i + 2], 16) for i in (0, 2, 4))

    def _blend(self, color: str, other: str, t: float) -> str:
        """Mix ``color`` toward ``other`` by ``t`` (0..1)."""
        r1, g1, b1 = self._hex(color)
        r2, g2, b2 = self._hex(other)
        r = round(r1 + (r2 - r1) * t)
        g = round(g1 + (g2 - g1) * t)
        b = round(b1 + (b2 - b1) * t)
        return f"#{r:02x}{g:02x}{b:02x}"

    def _tint(self, color: str, strength: float = 0.82) -> str:
        """A soft, background-tinted version of an accent colour."""
        target = "#ffffff" if not self.is_dark else "#000000"
        return self._blend(color, target, strength)

    # -- Window construction ----------------------------------------------

    def _build_overlay(self) -> None:
        """A dim, click-through-looking backdrop behind the card."""
        try:
            self.overlay = tk.Toplevel(self.root_window)
            self.overlay.overrideredirect(True)
            self.overlay.configure(bg="#000000")
            try:
                self.overlay.attributes("-alpha", 0.5)
            except tk.TclError:
                pass
            x, y, w, h = self._parent_geometry()
            self.overlay.geometry(f"{w}x{h}+{x}+{y}")
            try:
                self.overlay.attributes("-topmost", True)
            except tk.TclError:
                pass
            self.overlay.withdraw()
        except tk.TclError:
            self.overlay = None

    def _reposition_overlay(self) -> None:
        """Pin the dim overlay to the main window so it moves / resizes with it."""
        if self.overlay is None:
            return
        try:
            x, y, w, h = self._parent_geometry()
            self.overlay.geometry(f"{w}x{h}+{x}+{y}")
            try:
                self.overlay.lift()
            except tk.TclError:
                pass
        except tk.TclError:
            pass

    def _parent_geometry(self):
        try:
            x = self.root_window.winfo_rootx()
            y = self.root_window.winfo_rooty()
            w = self.root_window.winfo_width()
            h = self.root_window.winfo_height()
            if w <= 1 or h <= 1:
                raise ValueError
            return x, y, w, h
        except Exception:
            return 0, 0, self.root_window.winfo_screenwidth(), self.root_window.winfo_screenheight()

    def _build_card(self) -> None:
        self.dialog = ttk.Toplevel(self.root_window)
        self.dialog.withdraw()
        self.dialog.title(self.i18n.t("tour.header_title"))
        self.dialog.resizable(False, False)
        try:
            self.dialog.configure(bg=self.C_bg)
            self.dialog.transient(self.root_window)
            self.dialog.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.dialog.protocol("WM_DELETE_WINDOW", self._skip_tutorial)

        root = tk.Frame(
            self.dialog,
            bg=self.C_bg,
            highlightthickness=1,
            highlightbackground=self.C_border,
        )
        root.pack(fill="both", expand=True)

        self._build_header(root)
        self._build_divider(root)
        self._build_footer(root)
        self._build_dots(root)
        self._build_body(root)

        self._center_card()
        try:
            self.dialog.grab_set()
        except tk.TclError:
            pass

    def _build_header(self, root: tk.Frame) -> None:
        side = "right" if self.rtl else "left"
        far = "left" if self.rtl else "right"
        anchor = "e" if self.rtl else "w"

        header = tk.Frame(root, bg=self.C_bg)
        header.pack(side="top", fill="x", padx=28, pady=(20, 0))

        self.icon_label = tk.Label(
            header,
            text=self.steps[0].icon,
            bg=self.C_bg,
            font=(_EMOJI_FONT, 26),
        )
        self.icon_label.pack(side=side, padx=(0, 14) if not self.rtl else (14, 0))

        text_box = tk.Frame(header, bg=self.C_bg)
        text_box.pack(side=side, fill="x", expand=True)
        tk.Label(
            text_box,
            text=self.i18n.t("tour.header_title"),
            bg=self.C_bg,
            fg=self.C_text,
            font=(_TEXT_FONT, 15, "bold"),
            anchor=anchor,
        ).pack(fill="x")
        tk.Label(
            text_box,
            text=self.i18n.t("tour.header_subtitle"),
            bg=self.C_bg,
            fg=self.C_muted,
            font=(_TEXT_FONT, 10),
            anchor=anchor,
        ).pack(fill="x")

        self.skip_button = ttk.Button(
            header,
            text=self.i18n.t("tour.skip"),
            bootstyle=SECONDARY,
            width=10,
            command=self._skip_tutorial,
        )
        self.skip_button.pack(side=far)

    def _build_divider(self, root: tk.Frame) -> None:
        self.divider = tk.Canvas(
            root, height=3, bg=self.C_bg, highlightthickness=0, bd=0
        )
        self.divider.pack(side="top", fill="x", padx=28, pady=(14, 0))
        self.divider.bind("<Configure>", self._draw_divider)

    def _build_body(self, root: tk.Frame) -> None:
        side = "right" if self.rtl else "left"

        body = tk.Frame(root, bg=self.C_bg)
        body.pack(side="top", fill="both", expand=True, padx=28, pady=(18, 8))

        # ---- Illustration panel -----------------------------------------
        panel = tk.Frame(
            body,
            bg=self.C_panel,
            width=self.ILLUS_W,
            height=self.ILLUS_H,
            highlightthickness=1,
            highlightbackground=self.C_border,
        )
        panel.pack(side=side, fill="y")
        panel.pack_propagate(False)
        self.illus = tk.Canvas(
            panel,
            width=self.ILLUS_W - 2,
            height=self.ILLUS_H - 2,
            bg=self.C_panel,
            highlightthickness=0,
            bd=0,
        )
        self.illus.pack(fill="both", expand=True)

        # ---- Text column -------------------------------------------------
        content = tk.Frame(body, bg=self.C_bg)
        content.pack(side=side, fill="both", expand=True, padx=(20 if not self.rtl else 0, 0 if not self.rtl else 20))
        # Centre the text block vertically so short steps do not look top-heavy.
        content.rowconfigure(0, weight=1)
        content.columnconfigure(0, weight=1)
        inner = tk.Frame(content, bg=self.C_bg)
        inner.grid(row=0, column=0)

        anchor = "e" if self.rtl else "w"
        justify = "right" if self.rtl else "left"

        self.title_label = tk.Label(
            inner,
            text="",
            bg=self.C_bg,
            fg=self.steps[0].accent,
            font=(_TEXT_FONT, 18, "bold"),
            anchor=anchor,
            justify=justify,
            wraplength=self.wrap,
        )
        self.title_label.pack(fill="x", anchor=anchor)

        self.intro_label = tk.Label(
            inner,
            text="",
            bg=self.C_bg,
            fg=self.C_muted,
            font=(_TEXT_FONT, 11),
            anchor=anchor,
            justify=justify,
            wraplength=self.wrap,
        )
        self.intro_label.pack(fill="x", anchor=anchor, pady=(8, 14))

        self.bullets_frame = tk.Frame(inner, bg=self.C_bg)
        self.bullets_frame.pack(anchor=anchor)

    def _build_dots(self, root: tk.Frame) -> None:
        self.dots = tk.Canvas(
            root, height=22, bg=self.C_bg, highlightthickness=0, bd=0
        )
        self.dots.pack(side="bottom", fill="x", padx=28, pady=(0, 2))
        self.dots.bind("<Configure>", lambda _e: self._draw_dots())
        self.dots.bind("<Button-1>", self._on_dot_click)
        self._dot_centers: List[tuple] = []

    def _build_footer(self, root: tk.Frame) -> None:
        side = "right" if self.rtl else "left"
        far = "left" if self.rtl else "right"

        footer = tk.Frame(root, bg=self.C_bg)
        footer.pack(side="bottom", fill="x", padx=28, pady=(6, 20))

        self.back_button = ttk.Button(
            footer,
            text=self.i18n.t("tour.back"),
            bootstyle=SECONDARY,
            width=10,
            command=self._prev_step,
        )
        self.back_button.pack(side=side)

        self.next_button = ttk.Button(
            footer,
            text=self.i18n.t("tour.next"),
            bootstyle=PRIMARY,
            width=14,
            command=self._next_step,
        )
        self.next_button.pack(side=far)

        self.counter_label = tk.Label(
            footer,
            text="",
            bg=self.C_bg,
            fg=self.C_muted,
            font=(_TEXT_FONT, 10),
        )
        self.counter_label.place(relx=0.5, rely=0.5, anchor="center")

    def _center_card(self) -> None:
        px, py, pw, ph = self._parent_geometry()
        screen_w = self.root_window.winfo_screenwidth()
        screen_h = self.root_window.winfo_screenheight()
        x = px + (pw - self.card_w) // 2
        y = py + (ph - self.card_h) // 2
        # Never let the card drift off the physical screen.
        x = max(0, min(x, screen_w - self.card_w))
        y = max(0, min(y, screen_h - self.card_h))
        self.dialog.geometry(f"{self.card_w}x{self.card_h}+{x}+{y}")

    def _bind_keys(self) -> None:
        self.dialog.bind("<Right>", lambda _e: self._next_step())
        self.dialog.bind("<Next>", lambda _e: self._next_step())
        self.dialog.bind("<Left>", lambda _e: self._prev_step())
        self.dialog.bind("<Prior>", lambda _e: self._prev_step())
        self.dialog.bind("<Return>", lambda _e: self._next_step())
        self.dialog.bind("<KP_Enter>", lambda _e: self._next_step())
        self.dialog.bind("<Escape>", lambda _e: self._skip_tutorial())

    # -- Painting ----------------------------------------------------------

    def _draw_divider(self, event=None) -> None:
        try:
            self.divider.delete("all")
            width = event.width if event is not None else self.divider.winfo_width()
            if width <= 1:
                return
            accent = self.steps[self.current_step_index].accent
            steps = 60
            for i in range(steps):
                t = i / max(1, steps - 1)
                color = self._blend(accent, self.C_bg, 0.15 + 0.85 * t)
                x0 = width * i / steps
                x1 = width * (i + 1) / steps
                if self.rtl:
                    x0, x1 = width - x0, width - x1
                self.divider.create_rectangle(x0, 0, x1, 3, fill=color, outline=color)
        except tk.TclError:
            pass

    def _draw_dots(self) -> None:
        try:
            self.dots.delete("all")
            self._dot_centers = []
            width = self.dots.winfo_width()
            if width <= 1:
                return
            count = len(self.steps)
            gap = 26
            total = gap * (count - 1)
            start = (width - total) / 2
            cy = 11
            for i in range(count):
                accent = self.steps[i].accent
                cx = start + i * gap
                if i == self.current_step_index:
                    r = 8
                    fill = accent
                    outline = ""
                    w = 0
                elif i < self.current_step_index:
                    r = 6
                    fill = self._tint(self.steps[i].accent, 0.25)
                    outline = ""
                    w = 0
                else:
                    r = 6
                    fill = self.C_bg
                    outline = self.C_border
                    w = 2
                self.dots.create_oval(
                    cx - r, cy - r, cx + r, cy + r,
                    fill=fill, outline=outline, width=w,
                )
                self._dot_centers.append((cx, i))
        except tk.TclError:
            pass

    def _on_dot_click(self, event) -> None:
        if self._closing:
            return
        nearest = None
        for cx, index in self._dot_centers:
            if nearest is None or abs(event.x - cx) < abs(event.x - nearest[0]):
                nearest = (cx, index)
        if nearest is not None:
            self._show_step(nearest[1])

    # -- Illustration drawing ---------------------------------------------

    def _draw_illustration(self) -> None:
        c = self.illus
        c.delete("all")
        w, h = self.ILLUS_W, self.ILLUS_H
        step = self.steps[self.current_step_index]
        drawer = getattr(self, f"_draw_{step.draw}", None)
        if drawer is None:
            return
        try:
            drawer(c, w, h, step.accent)
        except tk.TclError:
            pass

    def _rounded(self, c, x1, y1, x2, y2, r, **kw):
        kw.setdefault("outline", "")
        points = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        return c.create_polygon(points, smooth=True, **kw)

    def _star(self, c, x, y, r, color):
        pts = []
        import math
        for i in range(8):
            ang = math.pi / 2 * (i / 2) - math.pi / 2
            rad = r if i % 2 == 0 else r * 0.38
            pts.extend([x + rad * math.cos(ang), y + rad * math.sin(ang)])
        c.create_polygon(pts, fill=color, outline=color)

    def _line(self, c, x, y, length, color, thickness=8):
        self._rounded(c, x, y, x + length, y + thickness, thickness / 2,
                      fill=color, outline=color)

    def _draw_welcome(self, c, w, h, accent) -> None:
        cx, cy = w / 2, h / 2 + 4
        c.create_oval(cx - 96, cy - 96, cx + 96, cy + 96, fill=self._tint(accent, 0.86), outline="")
        c.create_oval(cx - 70, cy - 70, cx + 70, cy + 70, fill=accent, outline="")
        c.create_text(cx, cy, text="👋", font=(_EMOJI_FONT, 54))
        for sx, sy, col, r in (
            (52, 58, "#f59e0b", 11),
            (286, 74, accent, 9),
            (60, 266, "#22c55e", 9),
            (292, 250, "#ec4899", 10),
        ):
            self._star(c, sx, sy, r, col)

    def _draw_dashboard(self, c, w, h, accent) -> None:
        pad = 24
        gap = 12
        pill_w = (w - 2 * pad - 2 * gap) / 3
        stats = [("12", accent), ("5", "#22c55e"), ("3", "#f59e0b")]
        for i, (num, col) in enumerate(stats):
            x1 = pad + i * (pill_w + gap)
            y1 = 26
            self._rounded(c, x1, y1, x1 + pill_w, y1 + 62, 14,
                          fill=self.C_panel2, outline=self.C_border)
            self._rounded(c, x1 + 12, y1 + 14, x1 + 12 + 22, y1 + 14 + 22, 7, fill=self._tint(col, 0.6))
            c.create_text(x1 + 44, y1 + 25, text=num, anchor="w",
                          font=(_TEXT_FONT, 15, "bold"), fill=self.C_text)
            self._line(c, x1 + 12, y1 + 44, pill_w - 24, self.C_border, 6)

        base_y = h - 34
        fracs = [0.5, 0.78, 0.62, 0.95]
        bw, bgap = 40, 26
        startx = (w - (len(fracs) * bw + (len(fracs) - 1) * bgap)) / 2
        for i, frac in enumerate(fracs):
            bh = frac * 130
            x = startx + i * (bw + bgap)
            col = _PALETTE[i % len(_PALETTE)]
            self._rounded(c, x, base_y - bh, x + bw, base_y, 8, fill=col)
        self._line(c, 24, base_y, w - 48, self.C_border, 4)

    def _draw_employees(self, c, w, h, accent) -> None:
        rows_y = [30, 116, 202]
        row_h = 66
        for i, y in enumerate(rows_y):
            self._rounded(c, 18, y, w - 18, y + row_h, 14,
                          fill=self.C_panel2, outline=self.C_border)
            col = _PALETTE[i % len(_PALETTE)]
            c.create_oval(38, y + 19, 66, y + 47, fill=col, outline="")
            c.create_oval(46, y + 27, 58, y + 39, fill=self._tint(col, 0.35), outline="")
            self._line(c, 82, y + 18, 120 - i * 12, self.C_text, 8)
            self._line(c, 82, y + 38, 168 - i * 20, self.C_border, 7)
            # small "chevron" on the far side
            c.create_line(w - 44, y + 26, w - 34, y + 33, w - 44, y + 40,
                          fill=self.C_muted, width=2)
        # round "+" button
        c.create_oval(w - 62, 14, w - 14, 62, fill=accent, outline="")
        c.create_line(w - 53, 38, w - 23, 38, fill="#ffffff", width=3)
        c.create_line(w - 38, 23, w - 38, 53, fill="#ffffff", width=3)

    def _draw_shifts(self, c, w, h, accent) -> None:
        cx, cy, r = 96, h / 2, 82
        c.create_oval(cx - r, cy - r, cx + r, cy + r,
                      fill=self.C_panel2, outline=self.C_border, width=3)
        import math
        for i in range(12):
            ang = math.pi / 6 * i
            x1 = cx + (r - 12) * math.cos(ang)
            y1 = cy + (r - 12) * math.sin(ang)
            x2 = cx + (r - 4) * math.cos(ang)
            y2 = cy + (r - 4) * math.sin(ang)
            c.create_line(x1, y1, x2, y2, fill=self.C_muted, width=2)
        c.create_line(cx, cy, cx, cy - 48, fill=self.C_text, width=5, capstyle="round")
        c.create_line(cx, cy, cx + 40, cy + 22, fill=accent, width=5, capstyle="round")
        c.create_oval(cx - 6, cy - 6, cx + 6, cy + 6, fill=accent, outline="")

        bx = 210
        for i, col in enumerate(("#4f8ef7", "#22c55e", "#f59e0b")):
            y = 52 + i * 74
            self._rounded(c, bx, y, w - 26, y + 52, 12,
                          fill=self._tint(col, 0.72), outline="")
            c.create_oval(bx + 14, y + 18, bx + 30, y + 34, fill=col, outline="")
            self._line(c, bx + 40, y + 23, 52, self.C_text, 7)

    def _draw_messages(self, c, w, h, accent) -> None:
        self._rounded(c, 26, 40, 224, 132, 20, fill=accent, outline="")
        c.create_polygon(48, 132, 48, 158, 78, 132, fill=accent, outline="")
        self._line(c, 46, 66, 150, self._tint(accent, 0.15), 10)
        self._line(c, 46, 92, 108, self._tint(accent, 0.3), 10)

        self._rounded(c, 116, 176, w - 24, 268, 20,
                      fill=self.C_panel2, outline=self.C_border)
        self._line(c, 136, 202, 140, self.C_border, 10)
        self._line(c, 136, 228, 96, self.C_border, 10)

        # little paper plane
        c.create_polygon(w - 70, 30, w - 26, 52, w - 70, 74, w - 56, 52,
                         fill="#22c55e", outline="")

    def _draw_settings(self, c, w, h, accent) -> None:
        # gear
        gx, gy, gr = w - 70, 74, 42
        import math
        for i in range(8):
            ang = math.pi / 4 * i
            x1 = gx + (gr - 6) * math.cos(ang)
            y1 = gy + (gr - 6) * math.sin(ang)
            x2 = gx + (gr + 12) * math.cos(ang)
            y2 = gy + (gr + 12) * math.sin(ang)
            c.create_line(x1, y1, x2, y2, fill=accent, width=12, capstyle="round")
        c.create_oval(gx - gr, gy - gr, gx + gr, gy + gr, fill=accent, outline="")
        c.create_oval(gx - 16, gy - 16, gx + 16, gy + 16, fill=self.C_panel, outline="")

        # sliders
        for i, (frac, col) in enumerate(((0.6, "#4f8ef7"), (0.28, "#22c55e"), (0.82, "#f59e0b"))):
            y = 176 + i * 46
            self._line(c, 28, y, w - 96, self.C_border, 8)
            knobs_x = 28 + (w - 96) * frac
            c.create_oval(knobs_x - 13, y - 9, knobs_x + 13, y + 17, fill=col, outline="")

    def _draw_done(self, c, w, h, accent) -> None:
        cx, cy = 130, h / 2
        c.create_oval(cx - 86, cy - 86, cx + 86, cy + 86, fill=accent, outline="")
        c.create_line(cx - 40, cy, cx - 8, cy + 34, fill="#ffffff", width=13,
                      capstyle="round", joinstyle="round")
        c.create_line(cx - 8, cy + 34, cx + 46, cy - 34, fill="#ffffff", width=13,
                      capstyle="round", joinstyle="round")
        confetti = [
            (236, 60, 24, 12, "#f59e0b"), (290, 110, 18, 10, "#22c55e"),
            (250, 160, 26, 13, "#ec4899"), (300, 210, 16, 9, "#06b6d4"),
            (236, 248, 22, 11, accent), (300, 40, 20, 10, "#8b5cf6"),
            (236, 300, 18, 10, "#22c55e"), (298, 280, 24, 12, "#f59e0b"),
        ]
        for x, y, bw, bh, col in confetti:
            c.create_rectangle(x, y, x + bw, y + bh, fill=col, outline="")

    # -- Flow --------------------------------------------------------------

    def _show_step(self, step_index: int) -> None:
        if self._closing:
            return
        if step_index >= len(self.steps):
            self._finish_tutorial()
            return
        step_index = max(0, step_index)
        self.current_step_index = step_index
        step = self.steps[step_index]

        self.icon_label.configure(text=step.icon)
        self.title_label.configure(text=step.title, fg=step.accent)
        self.intro_label.configure(text=step.intro)

        for child in self.bullets_frame.winfo_children():
            child.destroy()
        for text in step.bullets:
            self._add_bullet(text, step.accent)

        self._draw_illustration()
        self._draw_divider()
        self._draw_dots()

        self.counter_label.configure(
            text=self.i18n.t("tour.step_of", current=step_index + 1, total=len(self.steps))
        )

        if step_index == 0:
            self.back_button.configure(state="disabled")
            self.next_button.configure(text=self.i18n.t("tour.start"))
        else:
            self.back_button.configure(state="normal")
            if step_index == len(self.steps) - 1:
                self.next_button.configure(text=self.i18n.t("tour.finish"))
            else:
                self.next_button.configure(text=self.i18n.t("tour.next"))

    def _add_bullet(self, text: str, accent: str) -> None:
        side = "right" if self.rtl else "left"
        justify = "right" if self.rtl else "left"
        row = tk.Frame(self.bullets_frame, bg=self.C_bg)
        row.pack(fill="x", pady=5)

        dot = tk.Canvas(row, width=20, height=20, bg=self.C_bg,
                        highlightthickness=0, bd=0)
        dot.pack(side=side)
        dot.create_oval(3, 6, 17, 20, fill=self._tint(accent, 0.75), outline="")
        dot.create_oval(7, 10, 13, 16, fill=accent, outline="")

        pad = (0, 8) if self.rtl else (8, 0)
        tk.Label(
            row,
            text=text,
            bg=self.C_bg,
            fg=self.C_text,
            font=(_TEXT_FONT, 11),
            justify=justify,
            anchor="e" if self.rtl else "w",
            wraplength=self.wrap,
        ).pack(side=side, fill="x", expand=True, pady=(1, 0), padx=pad)

    def _next_step(self) -> None:
        if self._closing:
            return
        if self.current_step_index >= len(self.steps) - 1:
            self._finish_tutorial()
            return
        self._show_step(self.current_step_index + 1)

    def _prev_step(self) -> None:
        if self._closing:
            return
        if self.current_step_index > 0:
            self._show_step(self.current_step_index - 1)

    # -- Lifecycle ---------------------------------------------------------

    def show(self) -> None:
        self._show_step(0)

        # Make sure the overlay sits exactly over the main window right now,
        # before it becomes visible.
        self._reposition_overlay()

        try:
            if self.overlay is not None:
                self.overlay.deiconify()
                self.overlay.lift()
        except tk.TclError:
            pass

        self.dialog.deiconify()
        self.dialog.lift()
        try:
            self.dialog.focus_force()
        except tk.TclError:
            pass
        try:
            self.dialog.attributes("-alpha", 0.0)
            self._fade_in(0)
        except tk.TclError:
            pass

    def _fade_in(self, step: int) -> None:
        if self._closing:
            return
        alpha = min(1.0, 0.15 + step * 0.13)
        try:
            self.dialog.attributes("-alpha", alpha)
        except tk.TclError:
            return
        if alpha < 1.0:
            self.dialog.after(16, lambda: self._fade_in(step + 1))

    def _finish_tutorial(self) -> None:
        self._mark_onboarding_completed()
        # Close the tour (and release its grab) before running the completion
        # callback, which may show a modal confirmation dialog. Showing a modal
        # while the tour's grab is still active leaves the two windows fighting
        # over the grab — the tour appears to go back and never closes.
        self._close_dialog()
        if self.on_complete:
            try:
                self.on_complete()
            except Exception:
                pass

    def _skip_tutorial(self) -> None:
        self._mark_onboarding_completed()
        self._close_dialog()

    def _mark_onboarding_completed(self) -> None:
        try:
            if self.settings is not None:
                self.settings.onboarding_completed = True
                return
        except Exception:
            pass
        try:
            from core.app_settings import AppSettings
            AppSettings().onboarding_completed = True
        except Exception:
            pass

    def _close_dialog(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            self.root_window.unbind("<Configure>")
        except tk.TclError:
            pass

        def _do_close():
            # Take the overlay off the topmost stack first; otherwise a
            # withdrawn topmost window can keep a dim ghost on screen until the
            # main window is minimized/restored (a Tkinter/Windows quirk).
            if self.overlay is not None:
                try:
                    self.overlay.attributes("-topmost", False)
                except tk.TclError:
                    pass
                try:
                    self.overlay.withdraw()
                except tk.TclError:
                    pass
            if self.dialog is not None:
                try:
                    self.dialog.withdraw()
                except tk.TclError:
                    pass
            # Force Tk to actually redraw so nothing lingers visually.
            try:
                self.root_window.update_idletasks()
                self.root_window.update()
            except tk.TclError:
                pass
            # Now release grabs and destroy.
            for window in (self.dialog, self.overlay):
                if window is None:
                    continue
                try:
                    window.grab_release()
                except tk.TclError:
                    pass
                try:
                    window.destroy()
                except tk.TclError:
                    pass

        _do_close()
        self.dialog = None
        self.overlay = None

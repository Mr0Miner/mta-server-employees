"""Modern in-app notification system for Tkinter / ttkbootstrap.

Features
--------
- Windows 10-inspired toast notifications.
- Slides in from the right and stacks bottom-right.
- Newest notification is always at the bottom.
- Smooth stack reflow when a notification is removed.
- Manual close button and automatic timeout.
- Hover *and* lost-app-focus both pause the timeout (the progress bar
  freezes instead of draining).
- Progress bar drains linearly with the timeout.
- Success / error / warning / info variants.
- Central manager with a small, reusable public API.
- Overlay follows the main window as it is moved or resized.
- Custom confirmation dialog; no Windows messagebox dependency.

Typical usage
-------------
    from ui.notification import init_notifications, notify_success

    init_notifications(root)
    notify_success("ذخیره شد", "اطلاعات با موفقیت ذخیره شد")
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import sys
import tkinter as tk
from typing import Callable, Optional

import ttkbootstrap as ttk


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

RIGHT_MARGIN = 20
BOTTOM_MARGIN = 20
TOAST_GAP = 10
TOAST_WIDTH = 370

_TRANSPARENT = "#010203"

MIN_TOAST_HEIGHT = 82
MAX_TOAST_HEIGHT = 150

ANIMATION_MS = 14
ANIMATION_STEPS = 16

DEFAULT_TIMEOUT = 4200
ERROR_TIMEOUT = 6000
WARNING_TIMEOUT = 5200

# Toast cards are theme-aware: on a light ttkbootstrap theme the card uses a
# dark neutral background (white text) for contrast; on a dark theme it uses
# the theme background with light text. The accent colors in TYPE_STYLES
# read well on either.
CARD_BG_DARK = "#202124"
CARD_BG_LIGHT = "#2b2c2f"
CARD_BORDER = "#34363a"
TEXT_PRIMARY = "#f5f5f5"
TEXT_SECONDARY = "#c7c9cc"
CLOSE_FG = "#b8bbc0"
CLOSE_HOVER = "#ffffff"


def _theme_is_dark(style=None) -> bool:
    """Best-effort detection of whether the active ttkbootstrap theme is dark.

    Pass the application's ``root.style``; a freshly created ``ttk.Style()``
    does not reliably reflect the applied theme.
    """
    try:
        if style is None:
            style = ttk.Style()
        colors = getattr(style, "colors", None)
        bg = getattr(colors, "bg", "#ffffff") if colors is not None else "#ffffff"
        if isinstance(bg, str) and bg.startswith("#") and len(bg) == 7:
            r = int(bg[1:3], 16)
            g = int(bg[3:5], 16)
            b = int(bg[5:7], 16)
            return (0.299 * r + 0.587 * g + 0.114 * b) < 128
    except Exception:
        pass
    return False


def card_colors(style=None) -> tuple[str, str]:
    """Return (card_bg, card_border) appropriate for the active theme."""
    bg = CARD_BG_DARK if _theme_is_dark(style) else CARD_BG_LIGHT
    return bg, CARD_BORDER


TYPE_STYLES = {
    "success": {"accent": "#34A853", "icon": "✔", "timeout": DEFAULT_TIMEOUT},
    "error":   {"accent": "#EA4335", "icon": "✕",  "timeout": ERROR_TIMEOUT},
    "warning": {"accent": "#FB8C00", "icon": "⚠",  "timeout": WARNING_TIMEOUT},
    "info":    {"accent": "#4285F4", "icon": "ℹ",  "timeout": DEFAULT_TIMEOUT},
}


@dataclass
class _ToastStyle:
    accent: str
    icon: str
    timeout: int


class _HoverInfo:
    """Track whether the mouse is currently over a toast."""

    __slots__ = ("hovering",)

    def __init__(self) -> None:
        self.hovering: bool = False


class NotificationManager:
    """Owns one overlay window and all visible notification toasts."""

    def __init__(self, root: tk.Misc, i18n=None) -> None:
        self.root = root
        self.i18n = i18n
        self.toasts: list[NotificationToast] = []
        self._closing = False
        self._loop_id: Optional[str] = None
        self._reposition_id: Optional[str] = None

        # When the main window loses focus we freeze every toast's timer so
        # notifications don't quietly disappear while the user is elsewhere.
        self._focus_paused = False
        # Current overlay geometry, cached so a move/resize can reposition
        # without recomputing the whole stack.
        self._overlay_x = 0
        self._overlay_y = 0
        self._overlay_w = 0
        self._overlay_h = 0

        self.overlay = tk.Toplevel(root)
        self.overlay.withdraw()
        self.overlay.overrideredirect(True)
        self.overlay.resizable(False, False)
        self.overlay.configure(bg=_TRANSPARENT)

        # Keep notifications above the application without stealing focus.
        try:
            self.overlay.attributes("-topmost", True)
        except tk.TclError:
            pass

        try:
            self.overlay.attributes("-toolwindow", True)
        except tk.TclError:
            pass

        # Windows-only transparent colour. If unavailable the overlay
        # simply remains a normal background window.
        try:
            self.overlay.attributes("-transparentcolor", _TRANSPARENT)
        except tk.TclError:
            pass

        self._bind_root_events()
        self._bind_focus_events()

    # ------------------------------------------------------------------
    # Root event bindings (fixes the previous missing-method crash)
    # ------------------------------------------------------------------

    def _bind_root_events(self) -> None:
        """Make the overlay track the main window's position and size."""
        try:
            self.root.bind("<Configure>", self._on_root_configure, add="+")
        except tk.TclError:
            pass

    def _bind_focus_events(self) -> None:
        """Pause every toast's timer while the app is not focused."""
        try:
            self.root.bind("<FocusIn>", self._on_app_focus_in, add="+")
            self.root.bind("<FocusOut>", self._on_app_focus_out, add="+")
        except tk.TclError:
            pass

    def _on_root_configure(self, _event=None) -> None:
        # Configure events can fire in bursts during a drag/resize; debounce
        # so we only recompute the overlay position once the dust settles.
        if self._reposition_id is not None:
            try:
                self.root.after_cancel(self._reposition_id)
            except tk.TclError:
                pass
        self._reposition_id = self.root.after(30, self._reposition_overlay)

    def _on_app_focus_in(self, _event=None) -> None:
        self._focus_paused = False
        for toast in self.toasts:
            if not toast._hover.hovering and not toast._closing:
                toast._schedule_timeout()

    def _on_app_focus_out(self, _event=None) -> None:
        self._focus_paused = True
        for toast in self.toasts:
            if not toast._hover.hovering:
                toast._cancel_timeout()

    # ------------------------------------------------------------------
    # Refresh loop
    # ------------------------------------------------------------------

    def _start_loop(self) -> None:
        """Start the per-tick refresh loop (pauses all toasts when empty)."""
        if self._loop_id is not None:
            return
        self._loop_id = self.root.after(50, self._tick_loop)

    def _stop_loop(self) -> None:
        """Stop the refresh loop and cancel the pending callback."""
        if self._loop_id is not None:
            try:
                self.root.after_cancel(self._loop_id)
            except tk.TclError:
                pass
            self._loop_id = None

    def _tick_loop(self) -> None:
        """Single 50 ms tick: progress drains, closings are destroyed, loop repeats."""
        if self._closing or not self.toasts:
            self._loop_id = None
            return

        changed = False
        for toast in list(self.toasts):
            if toast._closing:
                # Already queued to animate out — make sure it is gone.
                if toast._tick_closing():
                    changed = True
                continue
            if toast._tick_progress() or toast._tick_closing():
                changed = True

        if changed:
            self._relayout()

        if self.toasts:
            self._loop_id = self.root.after(50, self._tick_loop)
        else:
            self.overlay.withdraw()
            self._loop_id = None

    # ------------------------------------------------------------------
    # Geometry
    # ------------------------------------------------------------------

    def _get_anchor(self) -> tuple[int, int, int, int]:
        """Return (x, y, w, h) of the application window."""
        try:
            self.root.update_idletasks()
            x = self.root.winfo_rootx()
            y = self.root.winfo_rooty()
            w = self.root.winfo_width()
            h = self.root.winfo_height()
        except tk.TclError:
            x = y = 0
            w = self.root.winfo_screenwidth()
            h = self.root.winfo_screenheight()

        if w <= 1:
            w = self.root.winfo_screenwidth()
        if h <= 1:
            h = self.root.winfo_screenheight()

        return x, y, w, h

    def _get_screen_geometry(self) -> tuple[int, int, int, int]:
        """Return the geometry of the screen that contains the app window.

        For multi-monitor setups this returns the monitor where the app is,
        not the primary monitor.
        """
        try:
            root_x = self.root.winfo_rootx()
            root_y = self.root.winfo_rooty()
        except tk.TclError:
            root_x = root_y = 0

        # winfo_screenwidth/height returns the size of the screen that
        # contains the given (x, y) position in modern Tk builds.
        # Fall back to primary screen if that fails.
        try:
            screen_w = self.root.winfo_screenwidth(root_x, root_y)  # may not be supported
        except (TypeError, tk.TclError):
            try:
                screen_w = self.root.winfo_screenwidth()
            except tk.TclError:
                screen_w = 1920
        try:
            screen_h = self.root.winfo_screenheight(root_x, root_y)
        except (TypeError, tk.TclError):
            try:
                screen_h = self.root.winfo_screenheight()
            except tk.TclError:
                screen_h = 1080

        # Find the virtual screen origin for this monitor
        try:
            screen_x = self.root.winfo_rootx()
            screen_y = self.root.winfo_rooty()
            # On Windows with multiple monitors, use the App's monitor bounds
            # by asking Tkinter for the screen number
            screen_num = self.root.tk.call("winfo", "containing", root_x, root_y)
        except (tk.TclError, AttributeError):
            screen_num = self.root.winfo_toplevel().tk.call("winfo", "screen", self.root.winfo_id()) \
                if self.root.winfo_id() else ""

        # Use the virtual root to determine screen boundaries
        try:
            vroot_w = self.root.winfo_screenwidth()
            vroot_h = self.root.winfo_screenheight()
            # For multi-monitor, use the screen where the app resides
            # by checking coordinates
            screen_left = 0
            screen_top = 0
            screen_right = vroot_w
            screen_bottom = vroot_h

            # Try to get the actual screen boundaries using winfo attributes
            try:
                sc_width = self.root.winfo_screenwidth()
                sc_height = self.root.winfo_screenheight()
                # Determine which monitor by checking if app is beyond primary screen bounds
                if root_x >= sc_width or root_y >= sc_height:
                    # App is on a secondary monitor - use that monitor's bounds
                    # Calculate the offset from the primary screen
                    screen_left = root_x - (root_x % sc_width) if root_x % sc_width == 0 else sc_width
                    screen_top = root_y - (root_y % sc_height) if root_y % sc_height == 0 else sc_height
            except tk.TclError:
                pass
        except tk.TclError:
            screen_left, screen_top, screen_right, screen_bottom = 0, 0, screen_w, screen_h

        return screen_left, screen_top, screen_w, screen_h

    def _compute_overlay_geometry(self) -> tuple[int, int, int, int]:
        """Return (x, y, w, h) for the overlay based on the current stack."""
        if not self.toasts:
            return self._overlay_x, self._overlay_y, self._overlay_w, self._overlay_h

        root_x, root_y, root_w, root_h = self._get_anchor()

        overlay_width = TOAST_WIDTH + RIGHT_MARGIN
        overlay_height = sum(t.height for t in self.toasts)
        overlay_height += TOAST_GAP * max(0, len(self.toasts) - 1)
        overlay_height += BOTTOM_MARGIN

        overlay_x = root_x + root_w - overlay_width
        overlay_y = root_y + root_h - overlay_height

        screen_l, screen_t, screen_w, screen_h = self._get_screen_geometry()

        # Keep the overlay within the bounds of the screen the app is on
        overlay_x = max(screen_l, min(overlay_x, screen_l + screen_w - overlay_width))
        overlay_y = max(screen_t, min(overlay_y, screen_t + screen_h - overlay_height))

        return overlay_x, overlay_y, overlay_width, overlay_height

    def _reposition_overlay(self) -> None:
        """Move the overlay so it stays anchored to the main window.

        Toasts are placed relative to the overlay, so moving the overlay
        window moves them too — no per-toast animation needed.
        """
        self._reposition_id = None
        if not self.toasts or self._closing:
            return
        x, y, w, h = self._compute_overlay_geometry()
        self._overlay_x, self._overlay_y, self._overlay_w, self._overlay_h = x, y, w, h
        self.overlay.geometry(f"{w}x{h}+{x}+{y}")

    def _relayout(self, animate: bool = True) -> None:
        """Recalculate the complete stack and smoothly move existing toasts."""
        if not self.toasts or self._closing:
            self.overlay.withdraw()
            return

        x, y, w, h = self._compute_overlay_geometry()
        self._overlay_x, self._overlay_y, self._overlay_w, self._overlay_h = x, y, w, h

        self.overlay.geometry(f"{w}x{h}+{x}+{y}")
        self.overlay.deiconify()
        self.overlay.lift()

        # Oldest toast at the top, newest at the bottom.
        y = 0
        for toast in self.toasts:
            target_y = y
            if animate and toast._has_been_positioned:
                toast.animate_to(target_y)
            else:
                toast._cancel_animation()
                toast.place(
                    x=0, y=target_y, width=TOAST_WIDTH, height=toast.height,
                )
                toast._has_been_positioned = True
            y += toast.height + TOAST_GAP

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def notify(
        self,
        ntype: str = "info",
        title: str = "",
        message: str = "",
        timeout: Optional[int] = None,
    ) -> NotificationToast:
        """Create and show a notification toast."""
        if self._closing:
            raise RuntimeError("Notification manager has been closed.")

        ntype = (ntype or "info").lower().strip()
        raw = TYPE_STYLES.get(ntype, TYPE_STYLES["info"])
        style = _ToastStyle(**raw)

        toast = NotificationToast(
            manager=self, style=style, ntype=ntype,
            title=title, message=message, timeout=timeout,
        )
        self.toasts.append(toast)
        self._relayout(animate=False)
        toast.animate_in()
        self._start_loop()
        return toast

    def remove(self, toast: NotificationToast) -> None:
        if toast not in self.toasts:
            return
        self.toasts.remove(toast)
        if not self.toasts:
            self.overlay.withdraw()
            return
        self._relayout(animate=True)

    def recolor(self) -> None:
        """Re-apply card colours to all live toasts (call after a theme swap)."""
        for toast in self.toasts:
            toast.apply_theme_colors()

    def close_all(self) -> None:
        """Immediately remove every visible notification."""
        for toast in list(self.toasts):
            toast._cancel_timeout()
            toast._cancel_animation()
            try:
                toast.destroy()
            except tk.TclError:
                pass
        self.toasts.clear()
        self.overlay.withdraw()
        self._stop_loop()


class NotificationToast(tk.Frame):
    """A single modern notification card."""

    def __init__(
        self,
        manager: NotificationManager,
        style: _ToastStyle,
        ntype: str,
        title: str,
        message: str,
        timeout: Optional[int],
    ) -> None:
        card_bg, card_border = card_colors(manager.root.style)
        self.card_bg = card_bg
        self.card_border = card_border

        super().__init__(
            manager.overlay,
            bg=card_bg,
            highlightthickness=1,
            highlightbackground=card_border,
            highlightcolor=card_border,
            bd=0,
        )

        self.manager = manager
        self.style = style
        self.ntype = ntype
        self._closing = False
        self._closing_id: Optional[str] = None
        self._timeout_id: Optional[str] = None
        self._remaining_timeout = (
            timeout if timeout is not None else style.timeout
        )
        self._total_timeout = self._remaining_timeout
        self._animation_id: Optional[str] = None
        self._has_been_positioned = False
        self.height = MIN_TOAST_HEIGHT
        self._hover = _HoverInfo()

        self._build(title or self._default_title(ntype), message or "")
        self._schedule_timeout()

    def _default_title(self, ntype: str) -> str:
        return {
            "success": "موفق",
            "error": "خطا",
            "warning": "هشدار",
            "info": "اطلاع‌رسانی",
        }.get(ntype, "اطلاع‌رسانی")

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build(self, title: str, message: str) -> None:
        # Left accent strip.
        tk.Frame(
            self, bg=self.style.accent, width=5, bd=0, highlightthickness=0,
        ).pack(side="left", fill="y")

        content = tk.Frame(self, bg=self.card_bg, bd=0, highlightthickness=0)
        content.pack(
            side="left", fill="both", expand=True,
            padx=(12, 8), pady=(10, 10),
        )

        header = tk.Frame(content, bg=self.card_bg)
        header.pack(fill="x")

        # Icon circle.
        icon_box = tk.Frame(
            header, bg=self.style.accent, width=28, height=28,
            bd=0, highlightthickness=0,
        )
        icon_box.pack(side="left", padx=(0, 9))
        icon_box.pack_propagate(False)
        tk.Label(
            icon_box, text=self.style.icon, bg=self.style.accent, fg="white",
            font=("Segoe UI", 12, "bold"), anchor="center",
        ).pack(fill="both", expand=True)

        self.title_label = tk.Label(
            header, text=title, bg=self.card_bg, fg=TEXT_PRIMARY,
            font=("Segoe UI", 10, "bold"), anchor="w",
        )
        self.title_label.pack(side="left", fill="x", expand=True, padx=(6, 0))

        self.close_button = tk.Label(
            header, text="✕", bg=self.card_bg, fg=CLOSE_FG,
            font=("Segoe UI Symbol", 16), cursor="hand2", width=2, anchor="center",
        )
        self.close_button.pack(side="right")
        self.close_button.bind("<Button-1>", lambda _e: self.close())
        self.close_button.bind(
            "<Enter>", lambda _e: self.close_button.configure(fg=CLOSE_HOVER),
        )
        self.close_button.bind(
            "<Leave>", lambda _e: self.close_button.configure(fg=CLOSE_FG),
        )

        if message:
            self.message_label = tk.Label(
                content, text=message, bg=self.card_bg, fg=TEXT_SECONDARY,
                font=("Segoe UI", 9), anchor="nw", justify="left",
                wraplength=TOAST_WIDTH - 75,
            )
            self.message_label.pack(fill="x", expand=False, padx=(37, 0), pady=(5, 0))

        # Progress bar.
        self.progress = tk.Frame(
            content, bg=self.style.accent, height=2, bd=0, highlightthickness=0,
        )
        self.progress.pack(fill="x", side="bottom", pady=(8, 0))
        self._progress_full_width = 0  # set on first geometry pass

        # Hover to pause / resume.
        self._bind_recursive(self, "<Enter>", self._on_enter)
        self._bind_recursive(self, "<Leave>", self._on_leave)

        self.update_idletasks()
        required = self.winfo_reqheight()
        self.height = max(MIN_TOAST_HEIGHT, min(MAX_TOAST_HEIGHT, required))

    def apply_theme_colors(self) -> None:
        """Update the card + text colours in place after a theme change."""
        card_bg, card_border = card_colors(self.manager.root.style)
        self.card_bg = card_bg
        self.card_border = card_border
        try:
            self.configure(bg=card_bg, highlightbackground=card_border,
                           highlightcolor=card_border)
            for attr in ("title_label", "message_label", "close_button"):
                widget = getattr(self, attr, None)
                if widget is None:
                    continue
                widget.configure(bg=card_bg)
            if hasattr(self, "message_label"):
                self.message_label.configure(fg=TEXT_SECONDARY)
            self.title_label.configure(fg=TEXT_PRIMARY)
        except tk.TclError:
            pass

    def _bind_recursive(self, widget: tk.Misc, sequence: str, callback) -> None:
        widget.bind(sequence, callback, add="+")
        for child in widget.winfo_children():
            self._bind_recursive(child, sequence, callback)

    # ------------------------------------------------------------------
    # Progress helpers
    # ------------------------------------------------------------------

    def _update_progress_geometry(self) -> None:
        """Clamp the progress bar's pixel width once the real width is known."""
        if self._progress_full_width == 0:
            try:
                self._progress_full_width = self.progress.winfo_width()
            except tk.TclError:
                return False
        return True

    def _set_progress_fraction(self, fraction: float) -> None:
        """Set the progress bar width to *fraction* (0.0-1.0) of its full width."""
        if self._progress_full_width == 0:
            return
        width = max(1, int(self._progress_full_width * max(0.0, min(1.0, fraction))))
        self.progress.configure(width=width)

    def _tick_progress(self) -> bool:
        """Advance the progress bar by one tick.  Returns True if changed.

        The bar is frozen while the user hovers the toast or the app loses
        focus, so the timeout visually matches the remaining time.
        """
        if self._total_timeout <= 0:
            return False
        if self._hover.hovering or self.manager._focus_paused:
            return False
        if not self._update_progress_geometry():
            return False
        self._remaining_timeout -= 50
        if self._remaining_timeout <= 0:
            self._remaining_timeout = 0
        fraction = self._remaining_timeout / self._total_timeout
        self._set_progress_fraction(fraction)
        return True

    # ------------------------------------------------------------------
    # Animation
    # ------------------------------------------------------------------

    def _cancel_animation(self) -> None:
        """Cancel any in-flight slide animation for this toast."""
        if self._animation_id is not None:
            try:
                self.after_cancel(self._animation_id)
            except tk.TclError:
                pass
            self._animation_id = None

    def animate_in(self) -> None:
        if self._closing or not self.winfo_exists():
            return
        start_x = self.manager.overlay.winfo_width()
        self.place(x=start_x, y=self.winfo_y(), width=TOAST_WIDTH, height=self.height)
        self._has_been_positioned = False
        self._animate_horizontal(start_x, 0)

    def _animate_horizontal(self, start_x: int, target_x: int) -> None:
        self._cancel_animation()
        step_count = ANIMATION_STEPS

        def step(index: int) -> None:
            if self._closing or not self.winfo_exists():
                self._animation_id = None
                return
            t = index / step_count
            eased = 1 - (1 - t) ** 3
            try:
                self.place_configure(x=round(start_x + (target_x - start_x) * eased))
            except tk.TclError:
                self._animation_id = None
                return
            if index < step_count:
                self._animation_id = self.after(ANIMATION_MS, step, index + 1)
            else:
                self._animation_id = None
                self._has_been_positioned = True

        step(0)

    def animate_to(self, target_y: int) -> None:
        if self._closing or not self.winfo_exists():
            return
        start_y = self.winfo_y()
        if start_y == target_y:
            self._has_been_positioned = True
            return
        self._cancel_animation()
        step_count = ANIMATION_STEPS

        def step(index: int) -> None:
            if self._closing or not self.winfo_exists():
                self._animation_id = None
                return
            t = index / step_count
            eased = 1 - (1 - t) ** 3
            try:
                self.place_configure(y=round(start_y + (target_y - start_y) * eased))
            except tk.TclError:
                self._animation_id = None
                return
            if index < step_count:
                self._animation_id = self.after(ANIMATION_MS, step, index + 1)
            else:
                self._animation_id = None
                self._has_been_positioned = True

        step(0)

    # ------------------------------------------------------------------
    # Timeout / hover
    # ------------------------------------------------------------------

    def _schedule_timeout(self) -> None:
        self._cancel_timeout()
        if self._remaining_timeout <= 0:
            return
        self._timeout_id = self.after(self._remaining_timeout, self.close)

    def _cancel_timeout(self) -> None:
        if self._timeout_id is None:
            return
        try:
            self.after_cancel(self._timeout_id)
        except tk.TclError:
            pass
        self._timeout_id = None

    def _on_enter(self, _event=None) -> None:
        if self._closing:
            return
        self._cancel_timeout()
        self._hover.hovering = True

    def _on_leave(self, _event=None) -> None:
        if self._closing:
            return
        self._hover.hovering = False
        if not self.manager._focus_paused:
            self._schedule_timeout()

    # ------------------------------------------------------------------
    # Close
    # ------------------------------------------------------------------

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._cancel_timeout()
        self._cancel_animation()

        # Remove from logical stack first so remaining toasts can move.
        try:
            self.manager.toasts.remove(self)
        except ValueError:
            pass

        remaining = list(self.manager.toasts)
        if not remaining:
            self.manager.overlay.withdraw()
        else:
            self.manager._relayout(animate=True)

        self._animate_out()

    def _animate_out(self) -> None:
        if not self.winfo_exists():
            return
        start_x = self.winfo_x()
        target_x = self.manager.overlay.winfo_width()
        self._cancel_animation()
        step_count = ANIMATION_STEPS

        def step(index: int) -> None:
            if not self.winfo_exists():
                self._animation_id = None
                return
            t = index / step_count
            eased = t * t * t
            try:
                self.place_configure(x=round(start_x + (target_x - start_x) * eased))
            except tk.TclError:
                self._destroy_safe()
                return
            if index < step_count:
                self._animation_id = self.after(ANIMATION_MS, step, index + 1)
            else:
                self._animation_id = None
                self._destroy_safe()

        step(0)

    def _tick_closing(self) -> bool:
        """Once _closing is True and the toast has fully slid out, destroy it.
        Returns True if the toast was destroyed this call."""
        if not self._closing or not self.winfo_exists():
            return False
        if self._animation_id is not None:
            return False
        self._destroy_safe()
        return True

    def _destroy_safe(self) -> None:
        try:
            if self.winfo_exists():
                self.destroy()
        except tk.TclError:
            pass


# ---------------------------------------------------------------------------
# Confirmation dialog
# ---------------------------------------------------------------------------

def ask_confirm(
    parent: tk.Misc,
    title: str,
    message: str,
    yes_text: Optional[str] = None,
    no_text: Optional[str] = None,
) -> bool:
    """Show a project-styled confirmation dialog without tkinter.messagebox."""

    result = {"value": False}

    dlg = tk.Toplevel(parent)
    dlg.title(title)
    dlg.geometry("430x205")
    dlg.resizable(False, False)
    dlg.transient(parent)
    dlg.grab_set()

    from ui.dialog import center_on_parent
    center_on_parent(dlg, parent, default=(430, 205))

    try:
        dlg.attributes("-toolwindow", True)
    except tk.TclError:
        pass

    try:
        style = ttk.Style()
        bg = style.colors.bg
        fg = style.colors.fg
        secondary = style.colors.secondary
    except Exception:
        bg = "#202124"
        fg = "#f5f5f5"
        secondary = "#6c757d"

    dlg.configure(bg=bg)

    outer = tk.Frame(dlg, bg=bg, padx=24, pady=22)
    outer.pack(fill="both", expand=True)

    tk.Label(
        outer, text=title, bg=bg, fg=fg,
        font=("Segoe UI", 12, "bold"), anchor="w",
    ).pack(fill="x")

    tk.Label(
        outer, text=message, bg=bg, fg=fg,
        font=("Segoe UI", 9), justify="left", anchor="nw", wraplength=380,
    ).pack(fill="both", expand=True, pady=(12, 16))

    buttons = tk.Frame(outer, bg=bg)
    buttons.pack(fill="x")

    if yes_text is None:
        yes = (
            _manager.i18n.t("confirm.yes")
            if _manager is not None and _manager.i18n is not None
            else ("بله" if _is_rtl_text(title + message) else "Yes")
        )
    else:
        yes = yes_text

    if no_text is None:
        no = (
            _manager.i18n.t("confirm.no")
            if _manager is not None and _manager.i18n is not None
            else ("خیر" if _is_rtl_text(title + message) else "No")
        )
    else:
        no = no_text

    def accept() -> None:
        result["value"] = True
        dlg.destroy()

    def reject() -> None:
        result["value"] = False
        dlg.destroy()

    ttk.Button(buttons, text=yes, bootstyle="danger", command=accept, width=10).pack(side="right", padx=(8, 0))
    ttk.Button(buttons, text=no, bootstyle="secondary", command=reject, width=10).pack(side="right")

    dlg.bind("<Return>", lambda _e: accept())
    dlg.bind("<Escape>", lambda _e: reject())

    dlg.update_idletasks()

    try:
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        dw = dlg.winfo_width()
        dh = dlg.winfo_height()
        x = px + max(0, (pw - dw) // 2)
        y = py + max(0, (ph - dh) // 2)
        dlg.geometry(f"{dw}x{dh}+{x}+{y}")
    except tk.TclError:
        pass

    dlg.wait_visibility()
    dlg.focus_force()
    dlg.wait_window()

    return bool(result["value"])


def _is_rtl_text(text: str) -> bool:
    """Lightweight RTL detection for Persian/Arabic UI defaults."""
    for char in text:
        code = ord(char)
        if (
            0x0600 <= code <= 0x06FF
            or 0x0750 <= code <= 0x077F
            or 0x08A0 <= code <= 0x08FF
        ):
            return True
    return False


# ---------------------------------------------------------------------------
# Singleton / convenience API
# ---------------------------------------------------------------------------

_manager: Optional[NotificationManager] = None

# ---------------------------------------------------------------------------
# Windows toast backend
# ---------------------------------------------------------------------------
# Users can pick between the app's own overlay toasts and real Windows
# notifications in Settings. Every call in the app funnels through
# show_notification(), so the switch happens here and no call site changes.
# ask_confirm() is intentionally untouched — it is a modal dialog that waits
# for input, not a notification.

_APP_ID = "MTA Employees"

# Winotify only offers two durations; pick by how long the in-app toast
# would have stayed up.
_WIN_DURATION = {"error": "long", "warning": "long"}

_settings = None


def _app_settings():
    """Return a lazily-built AppSettings, or None if it is unavailable."""
    global _settings
    if _settings is None:
        try:
            from core.app_settings import AppSettings

            _settings = AppSettings()
        except Exception:
            return None
    return _settings


def refresh_notification_backend() -> None:
    """Re-read the saved notification preference.

    AppSettings snapshots settings.json when constructed, so the Settings tab
    calls this after writing a new choice to keep the module in sync.
    """
    global _settings
    _settings = None


def _use_windows_toasts() -> bool:
    settings = _app_settings()
    if settings is None:
        return False
    return settings.notification_type == "windows"


def _icon_path() -> str:
    """Locate icon.ico under PyInstaller (sys._MEIPASS) or from source."""
    for base in (getattr(sys, "_MEIPASS", None), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
        if not base:
            continue
        for rel in (os.path.join("assets", "icon.ico"), "icon.ico"):
            candidate = os.path.join(base, rel)
            if os.path.isfile(candidate):
                return candidate
    return ""


def _windows_toast(ntype: str, title: str, message: str) -> bool:
    """Fire a native Windows notification. Returns False if unavailable."""
    try:
        from winotify import Notification

        Notification(
            app_id=_APP_ID,
            title=title or _APP_ID,
            msg=message,
            icon=_icon_path(),
            duration=_WIN_DURATION.get(ntype, "short"),
        ).show()
        return True
    except Exception:
        # winotify is an optional dependency and calls into the Windows
        # shell, which can fail on stripped-down systems. Fall back to the
        # in-app toast rather than dropping the message.
        return False


def init_notifications(root: tk.Misc, i18n=None) -> NotificationManager:
    """Initialize and return the global notification manager."""
    global _manager
    if _manager is not None:
        try:
            if _manager.root is root and _manager.overlay.winfo_exists():
                return _manager
        except tk.TclError:
            pass
    _manager = NotificationManager(root, i18n)
    return _manager


def get_manager() -> Optional[NotificationManager]:
    return _manager


def show_notification(
    ntype: str = "info",
    title: str = "",
    message: str = "",
    timeout: Optional[int] = None,
) -> Optional[NotificationToast]:
    """Show a notification through the initialized global manager."""
    if _use_windows_toasts() and _windows_toast(ntype, title, message):
        return None
    if _manager is None:
        print(f"[{ntype.upper()}] {title}: {message}")
        return None
    return _manager.notify(
        ntype=ntype, title=title, message=message, timeout=timeout,
    )


def notify_success(title: str = "", message: str = "", timeout: Optional[int] = None):
    return show_notification("success", title, message, timeout)


def notify_error(title: str = "", message: str = "", timeout: Optional[int] = None):
    return show_notification("error", title, message, timeout)


def notify_warning(title: str = "", message: str = "", timeout: Optional[int] = None):
    return show_notification("warning", title, message, timeout)


def notify_info(title: str = "", message: str = "", timeout: Optional[int] = None):
    return show_notification("info", title, message, timeout)


def close_all_notifications() -> None:
    """Close every active notification."""
    if _manager is not None:
        _manager.close_all()

"""Shared dialog helpers.

Kept in its own module so any dialog can import it without pulling in the
widgets <-> notification import cycle.
"""

from __future__ import annotations

import tkinter as tk


def center_on_parent(win: tk.Misc, parent: tk.Misc, default: tuple[int, int] | None = None) -> None:
    """Center *win* over *parent* the first time it is mapped.

    The dialog must already have its size set via geometry(). Tk has not
    realized the window at construction time, so winfo_width() reports 1 —
    the size is read back from the geometry string instead.
    """
    fallback = default or (0, 0)

    def _center(_event=None) -> None:
        try:
            win.unbind("<Map>")
        except tk.TclError:
            pass
        try:
            win.update_idletasks()
            wh = win.geometry().split("+")[0].split("-")[0]
            dw, dh = (int(p) for p in wh.split("x")) if "x" in wh else fallback
            px = parent.winfo_rootx()
            py = parent.winfo_rooty()
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            win.geometry(f"+{px + max(0, (pw - dw) // 2)}+{py + max(0, (ph - dh) // 2)}")
        except (tk.TclError, ValueError):
            pass

    win.bind("<Map>", _center)
"""Global clipboard fix — makes Ctrl+V / Ctrl+C / Ctrl+X / Ctrl+A and right-click Paste work in every Entry/Combobox.

Why this is needed
------------------
On some Tk/ttkbootstrap builds the class bindings for TEntry/TCombobox are
missing (or are shadowed by a parent Canvas/Notebook grab), so Control-v
does nothing and the right-click menu is absent.  Installing explicit
class bindings + a small context menu guarantees paste works everywhere:
Settings → Online DB (host/port/db/user/pass), Employee form, Shift tab,
Kick dialog, Login, etc.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk  # noqa: F401  (for type hints only)

try:
    import ttkbootstrap as _ttk  # noqa: F401
except Exception:
    _ttk = None  # type: ignore


# Virtual events Tk understands for editable widgets.
_PASTE_PAIRS: list[tuple[str, str]] = [
    ("<Control-v>", "<<Paste>>"),
    ("<Control-V>", "<<Paste>>"),
    ("<Control-c>", "<<Copy>>"),
    ("<Control-C>", "<<Copy>>"),
    ("<Control-x>", "<<Cut>>"),
    ("<Control-X>", "<<Cut>>"),
    ("<Control-a>", "<<SelectAll>>"),
    ("<Control-A>", "<<SelectAll>>"),
    ("<Shift-Insert>", "<<Paste>>"),
    ("<Control-Insert>", "<<Copy>>"),
    ("<Shift-Delete>", "<<Cut>>"),
]

# Widget classes that should get the bindings (Tk and ttk variants).
_ENTRY_CLASSES: tuple[str, ...] = ("Entry", "TEntry", "TCombobox")


def _widget_is_editable(widget: tk.Misc) -> bool:
    """Return False for disabled widgets (paste must be blocked)."""
    try:
        state = str(widget.cget("state"))  # type: ignore[attr-defined]
    except Exception:
        return True
    # "readonly" TCombobox / Entry should still allow Copy/SelectAll but not Paste/Cut.
    # We let the caller decide per virtual event; for Paste/Cut we block readonly.
    if state == "disabled":
        return False
    return True


def _is_readonly(widget: tk.Misc) -> bool:
    try:
        return str(widget.cget("state")) == "readonly"  # type: ignore[attr-defined]
    except Exception:
        return False


def _show_context_menu(event: tk.Event) -> str | None:
    """Right-click menu with Cut / Copy / Paste / Select All."""
    w = event.widget
    # Only for entry-like widgets.
    try:
        w_class = w.winfo_class()
    except Exception:
        return None
    if w_class not in _ENTRY_CLASSES and not isinstance(w, (tk.Entry, tk.Text)):
        # ttk.Entry/TCombobox report TEntry/TCombobox as winfo_class.
        # Fallback: allow anything that has the <<Paste>> virtual event.
        pass

    editable = _widget_is_editable(w)
    readonly = _is_readonly(w)
    # Try to detect selection.
    has_selection = False
    try:
        # Entry/ttk.Entry: selection_present / selection_get
        if hasattr(w, "selection_present"):
            has_selection = bool(w.selection_present())  # type: ignore[attr-defined]
        else:
            w.selection_get()  # type: ignore[attr-defined]
            has_selection = True
    except Exception:
        has_selection = False

    # Clipboard has text?
    has_clip = False
    try:
        clip = w.clipboard_get()  # type: ignore[attr-defined]
        has_clip = bool(clip)
    except Exception:
        # Try via root
        try:
            clip = w.winfo_toplevel().clipboard_get()  # type: ignore[attr-defined]
            has_clip = bool(clip)
        except Exception:
            has_clip = False

    menu = tk.Menu(w, tearoff=0)
    # Cut — disabled for readonly / no selection
    menu.add_command(
        label="Cut",
        command=lambda: w.event_generate("<<Cut>>"),
        state="normal" if (editable and not readonly and has_selection) else "disabled",
    )
    menu.add_command(
        label="Copy",
        command=lambda: w.event_generate("<<Copy>>"),
        state="normal" if has_selection else "disabled",
    )
    menu.add_command(
        label="Paste",
        command=lambda: w.event_generate("<<Paste>>"),
        state="normal" if (editable and not readonly and has_clip) else "disabled",
    )
    menu.add_separator()
    menu.add_command(label="Select All", command=lambda: w.event_generate("<<SelectAll>>"))

    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        # Prevent the menu from lingering in memory.
        try:
            menu.grab_release()
        except Exception:
            pass
    return "break"


def _make_class_paste_handler(virt: str):
    """Return a handler that forwards seq -> virt, respecting readonly."""
    def _handler(event: tk.Event) -> str | None:
        w = event.widget
        if not _widget_is_editable(w):
            return "break"
        if virt in ("<<Paste>>", "<<Cut>>") and _is_readonly(w):
            return "break"
        try:
            w.event_generate(virt)
        except Exception:
            pass
        return "break"

    return _handler


def install_global_paste_bindings(root: tk.Misc) -> None:
    """Install Ctrl+C/V/X/A and right-click bindings for all Entry-like widgets.

    Call once after the main ``tk.Tk`` / ``ttk.Window`` is created.  Safe to
    call multiple times (re-binds idempotently) and safe to call on a
    ``Toplevel`` as well.
    """
    # Class bindings: make sure Control-v etc. actually generate <<Paste>> etc.
    for cls in _ENTRY_CLASSES:
        for seq, virt in _PASTE_PAIRS:
            try:
                # ``bind_class`` has no ``add`` kwarg in Tkinter — re-binding
                # to the same handler is fine (still single paste).
                root.bind_class(cls, seq, _make_class_paste_handler(virt))
            except Exception:
                continue
        # Right-click context menu
        try:
            root.bind_class(cls, "<Button-3>", _show_context_menu)
        except Exception:
            pass
        # Some Linux/Wayland setups send Button-2 for paste — also handle.
        try:
            root.bind_class(cls, "<Button-2>", _show_context_menu)
        except Exception:
            pass

    # Plain Tk Text (logs, etc.) — also ensure paste works there, but allow default.
    for cls in ("Text",):
        for seq, virt in _PASTE_PAIRS:
            try:
                root.bind_class(cls, seq, _make_class_paste_handler(virt))
            except Exception:
                continue


def enable_paste_for_widget(widget: tk.Misc) -> None:
    """Per-widget fallback — bind paste shortcuts directly on *widget*.

    Useful for widgets created before ``install_global_paste_bindings`` was
    called, or for isolated dialogs.
    """
    for seq, virt in _PASTE_PAIRS:
        try:
            widget.bind(seq, _make_class_paste_handler(virt), add="+")
        except Exception:
            continue
    try:
        widget.bind("<Button-3>", _show_context_menu, add="+")
    except Exception:
        pass

"""Native window-focus + keyboard-injection for shift auto-paste.

Uses only the Windows API via ``ctypes`` so there is no third-party
dependency.  It sends ``F8``, ``Ctrl+V`` and ``Enter`` to a window that
the user selects in the Settings tab.

Why not ``ctypes.wintypes.INPUT``?
    ``ctypes.wintypes`` only defines scalar types (``HWND``, ``LPARAM``,
    ...) — it does NOT define the ``INPUT`` / ``KEYBDINPUT`` structures,
    so ``wt.INPUT`` raises ``AttributeError`` on a normal CPython build.
    To be portable and correct we declare the structs ourselves and set
    explicit ``argtypes`` / ``restype`` so 64-bit handles (``HWND``) are
    passed through without being truncated to 32 bits.

Typical usage
-------------
    from ui.auto_paste import auto_paste_to_target

    ok, message = auto_paste_to_target(
        "Calculator", "b Start Shift Revive John | Loc: FBI | ..."
    )
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
from ctypes import (
    CFUNCTYPE,
    POINTER,
    Structure,
    c_char,
    c_int,
    c_long,
    c_uint,
    c_ulong,
    c_ulonglong,
    c_ushort,
    c_void_p,
)
from typing import Callable, Optional, Tuple

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# KEYBDINPUT.dwFlags
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

# Virtual-key codes used by the automation sequence.
VK_F8 = 0x77
VK_CONTROL = 0xA2
VK_V = 0x56
VK_RETURN = 0x0D

SW_RESTORE = 9
GA_ROOT = 2

# Wait between individual keystrokes so the target app registers each one
# (100-200 ms as requested).  Kept generous so slow target apps don't drop
# the paste.
KEY_DELAY_MS = 150

# Module-level handle to user32 so we don't re-resolve on every call.
_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32


# ---------------------------------------------------------------------------
# Win32 structures
# ---------------------------------------------------------------------------

class KEYBDINPUT(Structure):
    _fields_ = [
        ("wVk", c_ushort),
        ("wScan", c_ushort),
        ("dwFlags", c_ulong),
        ("time", c_ulong),
        ("dwExtraInfo", c_void_p),
    ]


class _INPUTunion(Structure):
    _fields_ = [
        ("ki", KEYBDINPUT),
        ("padding", c_char * 8),
    ]


class INPUT(Structure):
    _fields_ = [
        ("type", c_ulong),
        ("union", _INPUTunion),
    ]


# ---------------------------------------------------------------------------
# argtypes / restype declarations (64-bit safe)
# ---------------------------------------------------------------------------

_user32.EnumWindows.argtypes = [CFUNCTYPE(c_int, wt.HWND, wt.LPARAM), wt.LPARAM]
_user32.EnumWindows.restype = wt.BOOL

_user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, c_int]
_user32.GetWindowTextW.restype = c_int

_user32.IsIconic.argtypes = [wt.HWND]
_user32.IsIconic.restype = wt.BOOL

_user32.IsWindowVisible.argtypes = [wt.HWND]
_user32.IsWindowVisible.restype = wt.BOOL

_user32.ShowWindow.argtypes = [wt.HWND, c_int]
_user32.ShowWindow.restype = wt.BOOL

_user32.AllowSetForegroundWindow.argtypes = [wt.DWORD]
_user32.AllowSetForegroundWindow.restype = wt.BOOL

_user32.SetForegroundWindow.argtypes = [wt.HWND]
_user32.SetForegroundWindow.restype = wt.BOOL

_user32.SetFocus.argtypes = [wt.HWND]
_user32.SetFocus.restype = wt.HWND

_user32.BringWindowToTop.argtypes = [wt.HWND]
_user32.BringWindowToTop.restype = wt.BOOL

_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wt.HWND

_user32.GetAncestor.argtypes = [wt.HWND, c_uint]
_user32.GetAncestor.restype = wt.HWND

_user32.SendInput.argtypes = [c_uint, POINTER(INPUT), c_int]
_user32.SendInput.restype = c_uint

_kernel32.GetTickCount64.restype = c_ulonglong


# ---------------------------------------------------------------------------
# Window lookup
# ---------------------------------------------------------------------------

def _enum_windows() -> list[int]:
    """Return the hwnd of every top-level window currently on the desktop."""
    hwnds: list[int] = []

    @CFUNCTYPE(c_int, wt.HWND, wt.LPARAM)
    def callback(hwnd: int, _lparam: int) -> int:
        hwnds.append(hwnd)
        return 1  # continue enumeration

    _user32.EnumWindows(callback, 0)
    return hwnds


def _window_title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    length = _user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value[:length] if length else ""


def find_window(title: str, partial: bool = False) -> Optional[int]:
    """Locate a top-level window by title.

    * ``partial=False`` (default) -> case-insensitive **exact** match.
    * ``partial=True``            -> case-insensitive **substring** match.

    Only visible windows are considered.  Returns the hwnd, or ``None``.
    """
    if not title:
        return None
    needle = title.lower()
    for hwnd in _enum_windows():
        if not _user32.IsWindowVisible(hwnd):
            continue
        text = _window_title(hwnd)
        if not text:
            continue
        if partial:
            if needle in text.lower():
                return hwnd
        elif text.lower() == needle:
            return hwnd
    return None


def find_window_partial(fragment: str) -> Optional[int]:
    """Convenience wrapper: first visible window whose title contains *fragment*."""
    return find_window(fragment, partial=True)


# ---------------------------------------------------------------------------
# Focus
# ---------------------------------------------------------------------------

def focus_window(hwnd: int) -> bool:
    """Bring *hwnd* to the foreground and give it keyboard focus.

    Handles minimised windows (``SW_RESTORE``) and works around the
    foreground-lock that Windows applies to background processes
    (``AllowSetForegroundWindow``).  Returns ``True`` on success.
    """
    if not hwnd:
        return False
    try:
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, SW_RESTORE)

        # Permit this (background) process to take the foreground.
        _user32.AllowSetForegroundWindow(0xFFFFFFFF)  # ASFW_ANY

        if not _user32.SetForegroundWindow(hwnd):
            return False

        # A restored window may still be behind others; push it to the top
        # and focus its top-level ancestor.
        _user32.BringWindowToTop(hwnd)
        root = _user32.GetAncestor(hwnd, GA_ROOT)
        if root:
            _user32.SetFocus(root)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Low-level keyboard injection
# ---------------------------------------------------------------------------

def _send_key(vk: int, down: bool) -> None:
    """Inject a single virtual-key press or release via ``SendInput``."""
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki.wVk = vk
    inp.union.ki.wScan = 0
    inp.union.ki.dwFlags = 0 if down else KEYEVENTF_KEYUP
    inp.union.ki.time = 0
    inp.union.ki.dwExtraInfo = None
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def _tap_key(vk: int) -> None:
    """Press and release a single virtual key."""
    _send_key(vk, True)
    _send_key(vk, False)


def _tap_combo(modifier: int, key: int) -> None:
    """Press *modifier* + *key* then release both (order matters on release)."""
    _send_key(modifier, True)
    _send_key(key, True)
    _send_key(key, False)
    _send_key(modifier, False)


def _sleep(ms: int) -> None:
    """Sleep in small slices.  Used from a worker thread, so this does not
    block the Tk UI thread."""
    if ms <= 0:
        return
    end = _kernel32.GetTickCount64() + ms
    while _kernel32.GetTickCount64() < end:
        _kernel32.Sleep(10)


# ---------------------------------------------------------------------------
# Public automation entry point
# ---------------------------------------------------------------------------

def send_sequence(hwnd: int) -> bool:
    """Inject ``F8`` -> ``Ctrl+V`` -> ``Enter`` into *hwnd*.

    The clipboard must already hold the text to be pasted (the caller sets
    it before invoking this).  Returns ``True`` on success.
    """
    if not focus_window(hwnd):
        return False
    try:
        # Give the target a beat to become the foreground window.
        _sleep(60)
        _tap_key(VK_F8)
        _sleep(KEY_DELAY_MS)
        _tap_combo(VK_CONTROL, VK_V)
        _sleep(KEY_DELAY_MS)
        _tap_key(VK_RETURN)
        return True
    except Exception:
        return False


def auto_paste_to_target(
    target_title: str,
    content: str,
    *,
    set_clipboard: Optional[Callable[[str], None]] = None,
    on_done: Optional[Callable[[bool, str], None]] = None,
) -> None:
    """Run the full automation on a worker thread (non-blocking).

    Steps performed off the UI thread:
        1. Resolve the target window (exact, then partial match).
        2. Put *content* on the Windows clipboard (via *set_clipboard*).
        3. Focus the window and send ``F8``, ``Ctrl+V``, ``Enter``.

    The result ``(ok, message)`` is delivered by calling *on_done* from the
    worker thread (the caller is responsible for marshalling it back onto
    the Tk main loop if it touches widgets — see ``ShiftTab`` which uses
    ``root.after``).

    Returns immediately; the heavy work happens asynchronously.
    """
    def worker() -> None:
        ok, message = _run_automation(target_title, content, set_clipboard)
        if on_done is not None:
            on_done(ok, message)

    threading.Thread(target=worker, name="auto-paste", daemon=True).start()


def _run_automation(
    target_title: str,
    content: str,
    set_clipboard: Optional[Callable[[str], None]],
) -> Tuple[bool, str]:
    """Synchronous core of the automation.  Returns ``(ok, message)``."""
    if not target_title:
        return False, "No target window configured."

    hwnd = find_window(target_title)
    if hwnd is None:
        # Fall back to a substring match so common title edits still work.
        hwnd = find_window_partial(target_title)
    if hwnd is None:
        return False, f'Window "{target_title}" not found.'

    if set_clipboard is not None:
        try:
            set_clipboard(content)
        except Exception:
            return False, "Failed to set clipboard."

    if not send_sequence(hwnd):
        return False, "Failed to send keystrokes to the window."

    return True, "Sent."


def is_windows() -> bool:
    """True when running on Windows (the API this module uses is Win-only)."""
    return hasattr(ctypes, "windll")

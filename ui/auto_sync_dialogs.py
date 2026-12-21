"""Dialogs for the Auto-Sync Members feature.

SyncProgressDialog is a user-friendly, phase-driven dialog:
  phases: browser → login → fetch → sync → done/cancel/error
Shows a horizontal stepper, a large status message, and a collapsible
details log (hidden by default) instead of a raw console.
"""

from __future__ import annotations

import tkinter as tk
import ttkbootstrap as ttk
from ttkbootstrap.constants import PRIMARY, SECONDARY, SUCCESS, INFO, WARNING, DANGER

from core.i18n import I18n

# ---------------------------------------------------------------------------
# Legacy: kept for backward-compat with old .pyc — no longer shown in UI.
# The app now uses an internal persistent browser (no choice needed).
# ---------------------------------------------------------------------------

class BrowserChoiceDialog(tk.Toplevel):
    CHOICES = [
        ("chrome", "Google Chrome"),
        ("edge", "Microsoft Edge"),
        ("firefox", "Mozilla Firefox"),
    ]
    def __init__(self, parent, i18n: I18n):
        super().__init__(parent)
        self.i18n = i18n
        self.result: str | None = None
        self.title(i18n.t("autosync.browser_title"))
        self.geometry("460x320")
        self.resizable(False, False)
        self.transient(parent); self.grab_set()
        self.bind("<Map>", self._on_map)
        self._build()
    def _on_map(self, _e=None):
        self.unbind("<Map>")
        try:
            self.update_idletasks()
            px, py = self.master.winfo_rootx(), self.master.winfo_rooty()
            pw, ph = self.master.winfo_width(), self.master.winfo_height()
            self.geometry(f"460x320+{px+max(0,(pw-460)//2)}+{py+max(0,(ph-320)//2)}")
        except Exception: pass
    def _build(self):
        outer = ttk.Frame(self, padding=20); outer.pack(fill="both", expand=True)
        ttk.Label(outer, text=self.i18n.t("autosync.browser_title"), font=("Segoe UI", 13, "bold")).pack(anchor="w")
        ttk.Label(outer, text=self.i18n.t("autosync.browser_hint"), wraplength=420, bootstyle=SECONDARY).pack(anchor="w", pady=(6,14))
        tk.Label(outer, text=self.i18n.t("autosync.browser_cdp_hint"), wraplength=420, justify="left", font=("Segoe UI", 8), fg="#6c757d").pack(anchor="w", pady=(0,10))
        self.var = tk.StringVar(value="chrome")
        for k, label in self.CHOICES:
            ttk.Radiobutton(outer, text=label, variable=self.var, value=k).pack(anchor="w", pady=3)
        btns = ttk.Frame(outer); btns.pack(fill="x", pady=(18,0))
        ttk.Button(btns, text=self.i18n.t("btn.cancel"), bootstyle=SECONDARY, command=self._cancel).pack(side="right", padx=(8,0))
        ttk.Button(btns, text=self.i18n.t("confirm.yes"), bootstyle=SUCCESS, command=self._ok, width=12).pack(side="right")
        self.bind("<Return>", lambda _e: self._ok()); self.bind("<Escape>", lambda _e: self._cancel())
    def _ok(self): self.result = self.var.get(); self.destroy()
    def _cancel(self): self.result = None; self.destroy()


# ---------------------------------------------------------------------------
# Database choice — still used (Local vs Online) after scraping
# ---------------------------------------------------------------------------

class DatabaseChoiceDialog(tk.Toplevel):
    def __init__(self, parent, i18n: I18n, scraped_count: int = 0):
        super().__init__(parent)
        self.i18n = i18n
        self.result: str | None = None
        self.title(i18n.t("autosync.db_title"))
        self.geometry("480x300")
        self.resizable(False, False)
        self.transient(parent); self.grab_set()
        self._scraped_count = scraped_count
        self.bind("<Map>", self._on_map)
        self._build()
    def _on_map(self, _e=None):
        self.unbind("<Map>")
        try:
            self.update_idletasks()
            px, py = self.master.winfo_rootx(), self.master.winfo_rooty()
            pw, ph = self.master.winfo_width(), self.master.winfo_height()
            self.geometry(f"480x300+{px+max(0,(pw-480)//2)}+{py+max(0,(ph-300)//2)}")
        except Exception: pass
    def _build(self):
        outer = ttk.Frame(self, padding=20); outer.pack(fill="both", expand=True)
        ttk.Label(outer, text=self.i18n.t("autosync.db_title"), font=("Segoe UI", 13, "bold")).pack(anchor="w")
        if self._scraped_count:
            card = tk.Frame(outer, bg="#eef6ff", highlightthickness=1, highlightbackground="#cfe2ff")
            card.pack(fill="x", pady=(10,12))
            tk.Label(card, text=f"  {self._scraped_count}  ", bg="#0d6efd", fg="white",
                     font=("Segoe UI", 13, "bold"), padx=10, pady=6).pack(side="left", padx=10, pady=10)
            tk.Label(card, text=self.i18n.t("autosync.db_hint", count=self._scraped_count),
                     bg="#eef6ff", fg="#084298", font=("Segoe UI", 10), wraplength=300, justify="left").pack(side="left", padx=(4,10))
        else:
            ttk.Label(outer, text=self.i18n.t("autosync.db_hint_simple"), wraplength=440, bootstyle=SECONDARY).pack(anchor="w", pady=(6,14))
        self.var = tk.StringVar(value="local")
        ttk.Radiobutton(outer, text=self.i18n.t("settings.db_internal"), variable=self.var, value="local").pack(anchor="w", pady=4)
        ttk.Radiobutton(outer, text=self.i18n.t("settings.db_online"), variable=self.var, value="online").pack(anchor="w", pady=4)
        btns = ttk.Frame(outer); btns.pack(fill="x", pady=(18,0))
        ttk.Button(btns, text=self.i18n.t("btn.cancel"), bootstyle=SECONDARY, command=self._cancel).pack(side="right", padx=(8,0))
        ttk.Button(btns, text=self.i18n.t("autosync.btn_sync"), bootstyle=PRIMARY, command=self._ok, width=14).pack(side="right")
        self.bind("<Return>", lambda _e: self._ok()); self.bind("<Escape>", lambda _e: self._cancel())
    def _ok(self): self.result = self.var.get(); self.destroy()
    def _cancel(self): self.result = None; self.destroy()


# ---------------------------------------------------------------------------
# New user-friendly progress dialog (stepper + status + result cards)
# ---------------------------------------------------------------------------

PHASES = ["browser", "login", "fetch", "sync"]  # done/cancel/error are terminal
PHASE_ICONS = {
    "browser": "◯",
    "login": "◯",
    "fetch": "◯",
    "sync": "◯",
}

# Human key per phase — i18n autosync.phase_browser etc.
PHASE_LABEL_KEYS = {
    "browser": "autosync.phase_browser",
    "login": "autosync.phase_login",
    "fetch": "autosync.phase_fetch",
    "sync": "autosync.phase_sync",
}

# Colors per state
COLOR_IDLE = "#adb5bd"
COLOR_ACTIVE = "#0d6efd"
COLOR_DONE = "#198754"
COLOR_ERROR = "#dc3545"
COLOR_CANCEL = "#6c757d"


class SyncProgressDialog(tk.Toplevel):
    """User-friendly sync progress dialog.

    Public API (thread-safe via after):
      - set_phase(phase: str)     e.g. "browser" | "login" | "fetch" | "sync" | "done" | "cancel" | "error"
      - set_status(msg: str)      large status line
      - set_detail(msg: str)      small hint line under status
      - log(msg: str)             goes to collapsible details pane
      - show_result(added, skipped, removed)  renders summary cards
      - mark_done() / mark_error(msg) / mark_cancelled()
    """

    def __init__(self, parent, i18n: I18n, title: str | None = None):
        super().__init__(parent)
        self.i18n = i18n
        self.title(title or i18n.t("autosync.progress_title"))
        self.geometry("560x420")
        self.minsize(520, 380)
        self.transient(parent)
        # keep on top of parent but not system topmost
        self.grab_set()
        from ui.dialog import center_on_parent
        center_on_parent(self, parent, default=(560, 420))
        self.protocol("WM_DELETE_WINDOW", self._on_close_attempt)
        self._allow_close = False
        self._phase = "browser"
        self._result_shown = False
        self._details_visible = False
        # widgets refs
        self.stepper_items: dict[str, dict] = {}
        self._build()

    # ---------- layout ----------

    def _build(self) -> None:
        outer = ttk.Frame(self, padding=16)
        outer.pack(fill="both", expand=True)

        # Title row with spinner placeholder
        head = ttk.Frame(outer)
        head.pack(fill="x", pady=(0, 8))
        self.title_lbl = ttk.Label(head, text=self.i18n.t("autosync.progress_title"),
                                   font=("Segoe UI", 13, "bold"))
        self.title_lbl.pack(side="left")
        self.spinner_lbl = ttk.Label(head, text="⟳", font=("Segoe UI", 14), bootstyle=INFO)
        self.spinner_lbl.pack(side="right")
        self._spin_angle = 0
        self._spinning = True
        self._animate_spinner()

        # Stepper
        stepper = ttk.Frame(outer)
        stepper.pack(fill="x", pady=(4, 10))
        # Use grid for equal spacing
        for col, phase in enumerate(PHASES):
            stepper.columnconfigure(col, weight=1)
            cell = ttk.Frame(stepper)
            cell.grid(row=0, column=col, sticky="n", padx=2)
            # Circle label
            circle = tk.Label(cell, text="○", font=("Segoe UI", 18), fg=COLOR_IDLE, bg=self.cget("bg"))
            circle.pack()
            # Phase name
            lbl = tk.Label(cell, text=self.i18n.t(PHASE_LABEL_KEYS[phase]),
                           font=("Segoe UI", 8), fg="#6c757d", bg=self.cget("bg"), wraplength=110, justify="center")
            lbl.pack(pady=(2, 0))
            self.stepper_items[phase] = {"circle": circle, "label": lbl, "cell": cell}

        # Connector lines (thin canvas)
        self.connector = tk.Canvas(outer, height=2, highlightthickness=0, bg=self.cget("bg"))
        self.connector.pack(fill="x", pady=(0, 10))

        # Progress bar
        self.progress = ttk.Progressbar(outer, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 12))
        self.progress.start(12)

        # Status card
        self.card = tk.Frame(outer, bg="white", highlightthickness=1, highlightbackground="#dee2e6")
        self.card.pack(fill="x", pady=(0, 8))
        inner = tk.Frame(self.card, bg="white")
        inner.pack(fill="x", padx=14, pady=12)
        self.icon_lbl = tk.Label(inner, text="⏳", font=("Segoe UI", 18), bg="white")
        self.icon_lbl.pack(side="left", padx=(0, 10))
        text_col = tk.Frame(inner, bg="white")
        text_col.pack(side="left", fill="x", expand=True)
        self.status_var = tk.StringVar(value=self.i18n.t("autosync.status_starting"))
        self.detail_var = tk.StringVar(value="")
        tk.Label(text_col, textvariable=self.status_var, bg="white", fg="#212529",
                 font=("Segoe UI", 10, "bold"), anchor="w", wraplength=420, justify="left").pack(fill="x")
        tk.Label(text_col, textvariable=self.detail_var, bg="white", fg="#6c757d",
                 font=("Segoe UI", 8), anchor="w", wraplength=420, justify="left").pack(fill="x", pady=(2, 0))

        # Result cards (hidden until show_result)
        self.result_frame = ttk.Frame(outer)
        # will be packed on demand

        # Details toggle + collapsible log
        toggle_row = ttk.Frame(outer)
        toggle_row.pack(fill="x", pady=(4, 0))
        self.details_btn = ttk.Button(toggle_row, text=self.i18n.t("autosync.show_details"),
                                      bootstyle="link", command=self._toggle_details)
        self.details_btn.pack(side="left")

        self.log_frame = ttk.Frame(outer)
        # not packed until toggled
        self.log_text = tk.Text(self.log_frame, wrap="word", height=7, font=("Consolas", 8),
                                bg="#f8f9fa", fg="#495057", relief="flat", bd=1,
                                highlightthickness=1, highlightbackground="#dee2e6",
                                padx=8, pady=6)
        yscroll = ttk.Scrollbar(self.log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=yscroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        self.log_text.configure(state="disabled")

        # Footer
        btn_row = ttk.Frame(outer)
        btn_row.pack(fill="x", pady=(12, 0))
        self.close_btn = ttk.Button(btn_row, text=self.i18n.t("btn.close"),
                                     bootstyle=SECONDARY, command=self._close, state="disabled")
        self.close_btn.pack(side="right")
        # Cancel is implicit via closing the browser; also allow closing progress only when done
        self._refresh_stepper()

    # ---------- spinner ----------

    def _animate_spinner(self):
        if not self._spinning:
            return
        # Simple rotation effect by cycling characters
        chars = ["◐", "◓", "◑", "◒"]
        self._spin_angle = (self._spin_angle + 1) % len(chars)
        try:
            self.spinner_lbl.configure(text=chars[self._spin_angle])
            self.after(180, self._animate_spinner)
        except tk.TclError:
            pass

    # ---------- stepper logic ----------

    def _refresh_stepper(self):
        order = {p: i for i, p in enumerate(PHASES)}
        terminal = self._phase in ("done", "cancel", "error")
        active_idx = order.get(self._phase, 0) if not terminal else len(PHASES)

        for phase, idx in order.items():
            item = self.stepper_items[phase]
            circle: tk.Label = item["circle"]
            label: tk.Label = item["label"]
            if idx < active_idx:
                circle.configure(text="✔", fg=COLOR_DONE, font=("Segoe UI", 16, "bold"))
                label.configure(fg=COLOR_DONE)
            elif idx == active_idx and not terminal:
                circle.configure(text="●", fg=COLOR_ACTIVE, font=("Segoe UI", 20))
                label.configure(fg=COLOR_ACTIVE, font=("Segoe UI", 8, "bold"))
            else:
                circle.configure(text="○", fg=COLOR_IDLE, font=("Segoe UI", 18))
                label.configure(fg="#6c757d", font=("Segoe UI", 8))

        # Terminal overrides: last circle becomes check/cross
        if terminal:
            last = PHASES[-1]
            item = self.stepper_items[last]
            if self._phase == "done":
                item["circle"].configure(text="✔", fg=COLOR_DONE, font=("Segoe UI", 16, "bold"))
            elif self._phase == "cancel":
                item["circle"].configure(text="✕", fg=COLOR_CANCEL, font=("Segoe UI", 16, "bold"))
            elif self._phase == "error":
                item["circle"].configure(text="✕", fg=COLOR_ERROR, font=("Segoe UI", 16, "bold"))

        # Draw connectors
        try:
            self.connector.delete("all")
            # only if the window has a size yet
            self.update_idletasks()
            w = self.connector.winfo_width()
            if w > 10 and len(PHASES) > 1:
                step = w / len(PHASES)
                y = 1
                for i in range(len(PHASES) - 1):
                    x1 = int(step * (i + 0.5) + 18)
                    x2 = int(step * (i + 1.5) - 18)
                    # color based on completion
                    color = COLOR_DONE if i < active_idx - 1 or (terminal and i < len(PHASES) - 1 and self._phase == "done") else COLOR_IDLE
                    if self._phase == "done":
                        color = COLOR_DONE
                    self.connector.create_line(x1, y, x2, y, fill=color, width=2)
        except Exception:
            pass

    # ---------- public API (thread-safe wrappers) ----------

    def set_phase(self, phase: str) -> None:
        """Phase: browser | login | fetch | sync | done | cancel | error"""
        def _do():
            self._phase = phase
            self._refresh_stepper()
        try: self.after(0, _do)
        except tk.TclError: pass

    def set_status(self, msg: str) -> None:
        try: self.after(0, lambda: self.status_var.set(msg))
        except tk.TclError: pass

    def set_detail(self, msg: str) -> None:
        try: self.after(0, lambda: self.detail_var.set(msg))
        except tk.TclError: pass

    def set_icon(self, emoji: str) -> None:
        try: self.after(0, lambda: self.icon_lbl.configure(text=emoji))
        except tk.TclError: pass

    def log(self, msg: str) -> None:
        # Also do phase inference so bare log() calls still drive the stepper
        low = (msg or "").lower()
        inferred = None
        if "internal browser" in low or "profile:" in low or "opening internal" in low:
            inferred = "browser"
        elif "please log in" in low or "waiting for login" in low or "still waiting" in low:
            inferred = "login"
        elif "login detected" in low or "refreshing to employee" in low or "opening https" in low:
            inferred = "fetch"
        elif "js extracted" in low or "parsed" in low or "candidate rows" in low:
            inferred = "fetch"
        elif "added:" in low or "skip (exists)" in low or "removed (not on site)" in low or "synchronizing" in low:
            inferred = "sync"
        if inferred:
            try: self.after(0, lambda ph=inferred: self._set_phase_sync(ph))
            except Exception: pass

        def _append():
            try:
                self.log_text.configure(state="normal")
                self.log_text.insert("end", msg.rstrip() + "\n")
                self.log_text.see("end")
                try:
                    lc = int(self.log_text.index("end-1c").split(".")[0])
                    if lc > 300:
                        self.log_text.delete("1.0", f"{lc - 250}.0")
                except Exception:
                    pass
                self.log_text.configure(state="disabled")
            except tk.TclError: pass
        try: self.after(0, _append)
        except tk.TclError: pass

    def _set_phase_sync(self, phase: str):
        # called on Tk thread
        if phase in PHASES:
            # don't regress (e.g. fetch -> login)
            order = {p: i for i, p in enumerate(PHASES)}
            if order[phase] >= order.get(self._phase, 0):
                self._phase = phase
                self._refresh_stepper()

    def show_result(self, added: int, skipped: int, removed: int) -> None:
        def _do():
            if self._result_shown:
                return
            self._result_shown = True
            self.result_frame.pack(fill="x", pady=(8, 0))
            for child in self.result_frame.winfo_children():
                child.destroy()
            # Three mini-cards
            for val, label_key, bg, fg in [
                (added, "autosync.result_added", "#d1e7dd", "#0f5132"),
                (skipped, "autosync.result_skipped", "#fff3cd", "#664d03"),
                (removed, "autosync.result_removed", "#f8d7da", "#842029"),
            ]:
                card = tk.Frame(self.result_frame, bg=bg, highlightthickness=1, highlightbackground=bg)
                card.pack(side="left", fill="both", expand=True, padx=3)
                tk.Label(card, text=str(val), bg=bg, fg=fg, font=("Segoe UI", 16, "bold")).pack(pady=(8, 0))
                tk.Label(card, text=self.i18n.t(label_key), bg=bg, fg=fg, font=("Segoe UI", 8), wraplength=90, justify="center").pack(pady=(0, 8))
        try: self.after(0, _do)
        except tk.TclError: pass

    def mark_done(self) -> None:
        def _do():
            self._spinning = False
            try:
                self.spinner_lbl.configure(text="✔", bootstyle=SUCCESS)
                self.progress.stop()
                self.progress.configure(mode="determinate", value=100)
                self.set_icon("✅")
                self._phase = "done"
                self._refresh_stepper()
                self.close_btn.configure(state="normal")
                self._allow_close = True
                try: self.grab_release()
                except Exception: pass
            except tk.TclError: pass
        try: self.after(0, _do)
        except tk.TclError: pass

    def mark_cancelled(self) -> None:
        def _do():
            self._spinning = False
            try:
                self.spinner_lbl.configure(text="✕", bootstyle=WARNING)
                self.progress.stop()
                self.progress.configure(mode="determinate", value=0)
                self.set_icon("🚫")
                self.status_var.set(self.i18n.t("autosync.msg_cancelled"))
                self.detail_var.set("")
                self._phase = "cancel"
                self._refresh_stepper()
                self.close_btn.configure(state="normal")
                self._allow_close = True
                try: self.grab_release()
                except Exception: pass
            except tk.TclError: pass
        try: self.after(0, _do)
        except tk.TclError: pass

    def mark_error(self, msg: str = "") -> None:
        def _do():
            self._spinning = False
            try:
                self.spinner_lbl.configure(text="✕", bootstyle=DANGER)
                self.progress.stop()
                self.progress.configure(mode="determinate", value=0)
                self.set_icon("❌")
                if msg:
                    self.status_var.set(msg)
                self._phase = "error"
                self._refresh_stepper()
                self.close_btn.configure(state="normal")
                self._allow_close = True
                try: self.grab_release()
                except Exception: pass
            except tk.TclError: pass
        try: self.after(0, _do)
        except tk.TclError: pass

    # ---------- details toggle ----------

    def _toggle_details(self):
        self._details_visible = not self._details_visible
        if self._details_visible:
            self.log_frame.pack(fill="both", expand=True, pady=(6, 0))
            self.details_btn.configure(text=self.i18n.t("autosync.hide_details"))
            self.geometry("560x520")
        else:
            self.log_frame.pack_forget()
            self.details_btn.configure(text=self.i18n.t("autosync.show_details"))
            self.geometry("560x420")

    # ---------- close ----------

    def _on_close_attempt(self) -> None:
        if self._allow_close:
            self._close()

    def _close(self) -> None:
        try: self.grab_release()
        except Exception: pass
        try: self._spinning = False
        except Exception: pass
        self.destroy()
"""Kick Employee form dialog — i18n + manual date + polished FW selector."""

from __future__ import annotations

import tkinter as tk
from datetime import date

import ttkbootstrap as ttk
from ttkbootstrap.constants import SECONDARY, SUCCESS, PRIMARY

from core.i18n import I18n
from core.models import Employee

from services.kick_service import (
    KICK_REASONS,
    SPECIAL_CONDITIONS,
    calculate_fp,
    format_kick_form,
    get_special_condition,
)

_FW_BADGE_COLOR = {
    0: "#6c757d",
    1: "#198754",
    2: "#0d6efd",
    3: "#ffc107",
    4: "#fd7e14",
    5: "#dc3545",
}

class KickFormDialog(tk.Toplevel):
    """Modal window for the Kick Employee form."""

    def __init__(self, parent, employee: Employee, i18n: I18n, service=None):
        super().__init__(parent)
        self.employee = employee
        self.i18n = i18n
        self.service = service
        self._fw_var = tk.IntVar(value=0)
        self._manual_fp_enabled = tk.BooleanVar(value=False)
        self._manual_date_enabled = tk.BooleanVar(value=False)

        self.title(self._t("kick.title"))
        self.geometry("600x630")
        self.minsize(600, 590)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.bind("<Map>", self._on_first_map)
        self._build()

    def _t(self, key: str, **kw) -> str:
        try:
            return self.i18n.t(key, **kw)
        except Exception:
            return key

    def _on_first_map(self, _event=None) -> None:
        self.unbind("<Map>")
        try:
            self.update_idletasks()
            wh = self.geometry().split("+")[0].split("-")[0]
            dw, dh = (int(p) for p in wh.split("x")) if "x" in wh else (600, 760)
            try:
                master = self.master
                if master is not None:
                    px = master.winfo_rootx()
                    py = master.winfo_rooty()
                    pw = master.winfo_width()
                    ph = master.winfo_height()
                else:
                    px = py = 0
                    pw, ph = dw, dh
            except Exception:
                px = py = 0
                pw, ph = dw, dh
            x = px + max(0, (pw - dw) // 2)
            y = py + max(0, (ph - dh) // 2)
            self.geometry(f"+{x}+{y}")
        except (tk.TclError, ValueError):
            pass

    def _build(self) -> None:
        outer = ttk.Frame(self, padding=20)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text=self._t("kick.title"), font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(0, 14))

        form = ttk.Frame(outer)
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)

        row = 0

        ttk.Label(form, text=self._t("kick.name")).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        self.name_var = tk.StringVar(value=self.employee.name)
        ttk.Entry(form, textvariable=self.name_var, state="readonly").grid(row=row, column=1, sticky="ew", pady=4)
        row += 1

        ttk.Label(form, text=self._t("kick.referral")).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        self.referral_var = tk.StringVar(value=self.employee.referral)
        ttk.Entry(form, textvariable=self.referral_var, state="readonly").grid(row=row, column=1, sticky="ew", pady=4)
        row += 1

        ttk.Label(form, text=self._t("kick.rank")).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        try:
            rank_label = f"{self.employee.job_role} - {self.i18n.job_label(self.employee.job_role)}"
        except Exception:
            rank_label = str(self.employee.job_role)
        self.rank_var = tk.StringVar(value=rank_label)
        self._rank_num = int(self.employee.job_role)
        ttk.Entry(form, textvariable=self.rank_var, state="readonly").grid(row=row, column=1, sticky="ew", pady=4)
        row += 1

        ttk.Label(form, text=self._t("kick.faction")).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        self.faction_var = tk.StringVar(value="Medic")
        ttk.Entry(form, textvariable=self.faction_var, state="readonly").grid(row=row, column=1, sticky="ew", pady=4)
        row += 1

        # FW Count — polished selector
        ttk.Label(form, text=self._t("kick.fw_count")).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        fw_outer = ttk.Frame(form)
        fw_outer.grid(row=row, column=1, sticky="ew", pady=4)
        fw_outer.columnconfigure(1, weight=1)

        fw_row1 = ttk.Frame(fw_outer)
        fw_row1.pack(fill="x")
        fw_row1.columnconfigure(1, weight=1)

        self._fw_minus_btn = ttk.Button(fw_row1, text="−", width=3, bootstyle=SECONDARY, command=lambda: self._set_fw(self._fw_var.get() - 1))
        self._fw_minus_btn.grid(row=0, column=0, padx=(0, 6))

        self._fw_scale_var = tk.DoubleVar(value=0.0)
        self.fw_scale = ttk.Scale(
            fw_row1,
            from_=0, to=5,
            orient="horizontal",
            variable=self._fw_scale_var,
            command=self._on_fw_scale_ttk,
            bootstyle=PRIMARY,
        )
        self.fw_scale.grid(row=0, column=1, sticky="ew", padx=(0, 8))

        self.fw_badge_frame = tk.Frame(fw_row1, width=44, height=30, bg="#6c757d", highlightthickness=0, bd=0)
        self.fw_badge_frame.grid(row=0, column=2, padx=(0, 4))
        self.fw_badge_frame.pack_propagate(False)
        self.fw_badge_label = tk.Label(
            self.fw_badge_frame, text="0",
            bg="#6c757d", fg="white",
            font=("Segoe UI", 11, "bold"),
        )
        self.fw_badge_label.place(relx=0.5, rely=0.5, anchor="center")

        self._fw_plus_btn = ttk.Button(fw_row1, text="+", width=3, bootstyle=SECONDARY, command=lambda: self._set_fw(self._fw_var.get() + 1))
        self._fw_plus_btn.grid(row=0, column=3)

        tick_row = ttk.Frame(fw_outer)
        tick_row.pack(fill="x", pady=(2, 0))
        for i in range(0, 6):
            lbl = ttk.Label(tick_row, text=str(i), font=("Segoe UI", 7), bootstyle=SECONDARY)
            lbl.pack(side="left", expand=True)

        self._refresh_fw_visuals()
        row += 1

        ttk.Label(form, text=self._t("kick.kick_reason")).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        self.kick_reason_var = tk.StringVar(value=KICK_REASONS[0] if KICK_REASONS else "")
        self.kick_combo = ttk.Combobox(form, textvariable=self.kick_reason_var, values=KICK_REASONS, state="readonly")
        self.kick_combo.grid(row=row, column=1, sticky="ew", pady=4)
        self.kick_combo.bind("<<ComboboxSelected>>", self._on_kick_reason_change)
        row += 1

        self.manual_reason_label = ttk.Label(form, text=self._t("kick.custom_reason"))
        self.manual_reason_var = tk.StringVar(value="")
        self.manual_reason_entry = ttk.Entry(form, textvariable=self.manual_reason_var)
        self._manual_reason_row = row
        self._manual_reason_visible = False
        row += 1

        ttk.Label(form, text=self._t("kick.special_conditions")).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        special_labels = [c.label for c in SPECIAL_CONDITIONS]
        self.special_var = tk.StringVar(value=special_labels[0] if special_labels else "None")
        self.special_combo = ttk.Combobox(form, textvariable=self.special_var, values=special_labels, state="readonly")
        self.special_combo.grid(row=row, column=1, sticky="ew", pady=4)
        self.special_combo.bind("<<ComboboxSelected>>", self._on_special_change)
        row += 1

        self.special_note_var = tk.StringVar(value="")
        self.special_note_label = ttk.Label(
            form, textvariable=self.special_note_var,
            font=("Segoe UI", 8, "italic"), foreground="#c62828",
            wraplength=360, justify="left",
        )
        self.special_note_label.grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 4))
        row += 1

        ttk.Label(form, text=self._t("kick.fp_count")).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        fp_frame = ttk.Frame(form)
        fp_frame.grid(row=row, column=1, sticky="ew", pady=4)
        fp_frame.columnconfigure(0, weight=1)
        self.fp_var = tk.StringVar(value="")
        self.fp_entry = ttk.Entry(fp_frame, textvariable=self.fp_var, state="readonly")
        self.fp_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.manual_toggle = ttk.Checkbutton(
            fp_frame, text=self._t("kick.manual_override"),
            variable=self._manual_fp_enabled, command=self._on_manual_toggle,
            bootstyle="round-toggle",
        )
        self.manual_toggle.grid(row=0, column=1, sticky="e")
        row += 1

        # Date with manual toggle
        ttk.Label(form, text=self._t("kick.date")).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        date_frame = ttk.Frame(form)
        date_frame.grid(row=row, column=1, sticky="ew", pady=4)
        date_frame.columnconfigure(0, weight=1)
        today_str = date.today().strftime("%Y / %m / %d")
        self.date_var = tk.StringVar(value=today_str)
        self._date_default = today_str
        self.date_entry = ttk.Entry(date_frame, textvariable=self.date_var, state="readonly")
        self.date_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.date_manual_toggle = ttk.Checkbutton(
            date_frame, text=self._t("kick.date_manual"),
            variable=self._manual_date_enabled, command=self._on_date_manual_toggle,
            bootstyle="round-toggle",
        )
        self.date_manual_toggle.grid(row=0, column=1, sticky="e")
        self.date_hint_label = ttk.Label(form, text=self._t("kick.date_hint"), font=("Segoe UI", 7), bootstyle=SECONDARY)
        self.date_hint_label.grid(row=row + 1, column=1, sticky="w")
        row += 2

        ttk.Label(form, text=self._t("kick.executed_by")).grid(row=row, column=0, sticky="w", pady=4, padx=(0, 8))
        self.executed_by_var = tk.StringVar(value="")
        ttk.Entry(form, textvariable=self.executed_by_var).grid(row=row, column=1, sticky="ew", pady=4)
        row += 1

        btn_frame = ttk.Frame(outer)
        btn_frame.pack(fill="x", pady=(10, 0))

        self.copy_btn = ttk.Button(btn_frame, text=self._t("btn.copy_form"), bootstyle=SUCCESS, command=self._copy_form)
        self.copy_btn.pack(side="left", padx=(0, 6))
        ttk.Button(btn_frame, text=self._t("btn.delete"), bootstyle="danger", command=self._delete_employee).pack(side="left", padx=(0, 6))
        ttk.Button(btn_frame, text=self._t("btn.close"), bootstyle=SECONDARY, command=self.destroy).pack(side="right")

        self._recalc_fp()
        self._update_special_note()
        self._on_kick_reason_change()

    def _set_fw(self, v: int) -> None:
        v = max(0, min(5, int(round(v))))
        self._fw_var.set(v)
        self._fw_scale_var.set(float(v))
        self._refresh_fw_visuals()
        self._recalc_fp()

    def _on_fw_scale_ttk(self, value: str) -> None:
        try:
            v = int(round(float(value)))
        except Exception:
            return
        v = max(0, min(5, v))
        if v == self._fw_var.get():
            return
        self._fw_var.set(v)
        self._refresh_fw_visuals()
        self._recalc_fp()

    def _refresh_fw_visuals(self) -> None:
        v = int(self._fw_var.get())
        color = _FW_BADGE_COLOR.get(v, "#6c757d")
        try:
            self.fw_badge_frame.configure(bg=color)
            self.fw_badge_label.configure(bg=color, text=str(v))
            fg = "black" if v == 3 else "white"
            self.fw_badge_label.configure(fg=fg)
        except Exception:
            pass
        try:
            self._fw_minus_btn.configure(state="disabled" if v <= 0 else "normal")
            self._fw_plus_btn.configure(state="disabled" if v >= 5 else "normal")
        except Exception:
            pass

    def _on_kick_reason_change(self, _event=None) -> None:
        is_manual = (self.kick_reason_var.get().strip().lower() == "manual")
        if is_manual and not self._manual_reason_visible:
            self.manual_reason_label.grid(row=self._manual_reason_row, column=0, sticky="w", pady=4, padx=(0, 8))
            self.manual_reason_entry.grid(row=self._manual_reason_row, column=1, sticky="ew", pady=4)
            self._manual_reason_visible = True
            self.manual_reason_entry.focus_set()
        elif not is_manual and self._manual_reason_visible:
            self.manual_reason_label.grid_forget()
            self.manual_reason_entry.grid_forget()
            self._manual_reason_visible = False

    def _on_special_change(self, _event=None) -> None:
        self._update_special_note()
        self._recalc_fp()

    def _update_special_note(self) -> None:
        label = self.special_var.get().strip()
        cond = get_special_condition(label)
        if cond is None or cond.key == "none":
            self.special_note_var.set("")
            return
        parts: list[str] = []
        if cond.blacklist:
            parts.append("Blacklist")
        if cond.ban_note:
            parts.append(cond.ban_note)
        note = " | ".join(parts) if parts else ""
        if note:
            note = f"FP → {cond.fp} — {note}"
        else:
            note = f"FP → {cond.fp} (overrides Rank & FW)"
        self.special_note_var.set(note)

    def _on_manual_toggle(self) -> None:
        enabled = bool(self._manual_fp_enabled.get())
        if enabled:
            self.fp_entry.configure(state="normal")
            self.fp_entry.focus_set()
        else:
            self.fp_entry.configure(state="readonly")
            self._recalc_fp()

    def _on_date_manual_toggle(self) -> None:
        enabled = bool(self._manual_date_enabled.get())
        if enabled:
            self.date_entry.configure(state="normal")
            self.date_entry.focus_set()
            try:
                self.date_entry.selection_range(0, tk.END)
            except Exception:
                pass
        else:
            self.date_var.set(self._date_default)
            self.date_entry.configure(state="readonly")

    def _validate_date(self, value: str) -> bool:
        """Strict YYYY / MM / DD — spaces required, calendar-valid."""
        import re
        from datetime import datetime as _dt
        if not re.match(r"^\d{4} / \d{2} / \d{2}$", value.strip()):
            return False
        try:
            _dt.strptime(value.strip(), "%Y / %m / %d")
            return True
        except ValueError:
            return False

    def _recalc_fp(self) -> None:
        if self._manual_fp_enabled.get():
            return
        try:
            fw = int(self._fw_var.get())
        except Exception:
            fw = 0
        fw = max(0, min(5, fw))
        special = self.special_var.get().strip()
        fp_val, _note = calculate_fp(self._rank_num, fw, special=special)
        self.fp_var.set(str(fp_val))

    def _effective_kick_reason(self) -> str:
        reason = self.kick_reason_var.get().strip()
        if reason.lower() == "manual":
            custom = self.manual_reason_var.get().strip()
            return custom if custom else "Manual"
        return reason

    def _delete_employee(self) -> None:
        """Delete this employee after confirmation."""
        try:
            from ui.notification import ask_confirm, show_notification
            from core.database import DatabaseError
        except Exception:
            return
        if not ask_confirm(self.master, self._t("title.confirm_delete"), self._t("msg.confirm_delete", name=self.employee.name)):
            return
        try:
            if getattr(self, "service", None) is not None:
                self.service.delete_employee(self.employee.id)
            else:
                # No service instance: go through one so the protected-rank
                # guard in EmployeeService still applies. Deleting straight on
                # the Database would bypass it.
                from core.database import Database
                from services.employee_service import EmployeeService

                _db = Database()
                try:
                    EmployeeService(_db).delete_employee(self.employee.id)
                finally:
                    try:
                        _db.close()
                    except Exception:
                        pass
            show_notification("success", title=self._t("title.deleted"), message=self._t("msg.deleted", name=self.employee.name))
            self.destroy()
        except DatabaseError as exc:
            show_notification("error", title=self._t("title.delete_failed"), message=str(exc))
        except Exception as exc:
            show_notification("error", title=self._t("title.database"), message=str(exc))

    def _collect_data(self) -> dict:
        if not self._manual_fp_enabled.get():
            self._recalc_fp()
        return {
            "name": self.name_var.get().strip(),
            "referral": self.referral_var.get().strip(),
            "rank": self.rank_var.get().strip(),
            "faction": self.faction_var.get().strip() or "Medic",
            "fw_count": str(int(self._fw_var.get())),
            "kick_reason": self._effective_kick_reason(),
            "fp_count": self.fp_var.get().strip(),
            "date": self.date_var.get().strip(),
            "executed_by": self.executed_by_var.get().strip(),
            "special_condition": self.special_var.get().strip(),
        }

    def _copy_form(self) -> None:
        if not self._validate_date(self.date_var.get()):
            try:
                from ui.notification import show_notification
                show_notification("error", title=self._t("kick.title"), message=self._t("kick.err_invalid_date"))
            except Exception:
                pass
            self.date_entry.focus_set()
            return
        data = self._collect_data()
        text = format_kick_form(data)
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update()
        except tk.TclError:
            pass
        try:
            logged = False
            if hasattr(self, "service") and getattr(self, "service", None) is not None:
                try:
                    self.service.log_kick(f"#Kick {data.get('name','-')} | {data.get('kick_reason','-')} | FP {data.get('fp_count','-')}")
                    logged = True
                except Exception: pass
            if not logged:
                from core.database import Database
                _db = Database()
                _db.add_log(f"#Kick {data.get('name','-')} | {data.get('kick_reason','-')} | FP {data.get('fp_count','-')}")
                try: _db.close()
                except Exception: pass
        except Exception: pass
        try:
            from ui.notification import show_notification
            show_notification("success", title=self._t("kick.copied_title"), message=self._t("kick.copied_msg"))
        except Exception:
            pass
        try:
            orig = self.copy_btn.cget("text")
            self.copy_btn.configure(text=self._t("kick.copied_btn"))
            self.after(1200, lambda: self.copy_btn.configure(text=orig))
        except Exception:
            pass

import tkinter as tk
from typing import Callable, List, Optional

import ttkbootstrap as ttk
from ttkbootstrap.constants import DANGER, INFO, PRIMARY, SECONDARY, SUCCESS

from core.constants import HAVAEE_SHIFT_MAX_DURATION, HAVAEE_SHIFT_MIN_DURATION, SHIFT_MAX_DURATION, SHIFT_MIN_DURATION
from core.database import DatabaseError
from services.employee_service import EmployeeService
from core.i18n import I18n
from core.models import Employee
from services.shift_service import SHIFT_TYPES, ShiftService, ShiftValidationError
from ui.auto_paste import auto_paste_to_target, is_windows
from ui.notification import ask_confirm, show_notification, notify_warning
from ui.widgets import label_frame

try:
    from mobile.mobile_shift_service import DEFAULT_TIMEOUT_SECONDS as _MOBILE_TIMEOUT
except Exception:
    _MOBILE_TIMEOUT = 20 * 60

class ShiftTab:
    COLUMNS = ("employee", "location", "type", "duration", "remaining", "end", "action")
    COL_KEYS = {
        "employee": "shift.col_employee",
        "location": "shift.col_location",
        "type": "shift.col_type",
        "duration": "shift.col_duration",
        "remaining": "shift.col_remaining",
        "end": "shift.col_end",
        "action": "shift.col_action",
    }
    TICK_MS = 1000

    def __init__(
        self,
        parent,
        service: EmployeeService,
        shift_service: ShiftService,
        i18n: I18n,
        on_change: Callable[[], None],
        *,
        settings=None,
        root=None,
    ):
        self.parent = parent
        self.service = service
        self.shift_service = shift_service
        self.i18n = i18n
        self.on_change = on_change
        self.settings = settings
        self.root = root
        self._timer_id: Optional[str] = None
        self.active_shifts: List = []
        self._all_employees: List[Employee] = []
        self._selected_employee: Optional[Employee] = None
        self._employee_map: dict[str, Employee] = {}
        self._expired_shift_ids: set[int] = set()
        self._notified_shift_ids: set[int] = set()
        self._auto_paste_var: Optional[tk.BooleanVar] = None
        self._assign_btn = None
        # End-tab state (member + shift type + auto-paste + bulk end)
        self._end_search_var: Optional[tk.StringVar] = None
        self._end_selected_employee: Optional[Employee] = None
        self._end_employee_map: dict[str, Employee] = {}
        self._end_member_combo = None
        self._end_badge_var: Optional[tk.StringVar] = None
        self._end_type_var: Optional[tk.StringVar] = None
        self._end_auto_paste_var: Optional[tk.BooleanVar] = None
        self._end_type_combo = None
        self._syncing_auto_paste = False
        self._end_btn = None
        # Mobile shift management — lock state
        self._mobile_service = None
        self._mobile_server = None
        self._mobile_poll_id: Optional[str] = None
        self._mobile_locked: bool = False
        self._mobile_url: str = ""
        self._mobile_token: str = ""
        self._lock_overlay: Optional[tk.Frame] = None
        self._lock_countdown_var: Optional[tk.StringVar] = None
        self._lock_countdown_label = None
        self._creating_mobile = False
        self._build()

    def _ensure_title_icons(self) -> None:
        """Generate polished lock badge for the overlay (title buttons are text-only)."""
        if getattr(self, "_title_icons_ready", False):
            return
        try:
            from PIL import Image, ImageDraw, ImageTk

            def _lock_badge(size: int = 96):
                # Work at 3x for anti-aliasing, then downscale with LANCZOS
                s = size * 3
                im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
                d = ImageDraw.Draw(im)
                pad = s // 14
                # Soft outer glow
                glow_pad = pad + s // 22
                d.ellipse([glow_pad - 10, glow_pad - 6, s - glow_pad + 10, s - glow_pad + 14], fill=(28, 52, 110, 38))
                d.ellipse([glow_pad, glow_pad, s - glow_pad, s - glow_pad], fill=(28, 52, 110, 55))
                # Main badge disc — subtle radial gradient via layered ellipses
                disc_l, disc_t, disc_r, disc_b = pad, pad, s - pad, s - pad
                d.ellipse([disc_l, disc_t, disc_r, disc_b], fill="#1a2440")
                inner_pad = s // 18
                d.ellipse([disc_l + inner_pad, disc_t + inner_pad, disc_r - inner_pad, disc_b - inner_pad], fill="#223354", outline="#2f4a7a", width=max(2, s // 140))
                # Specular highlight (top arc)
                try:
                    hp = s // 20
                    d.arc([disc_l + hp, disc_t + hp, disc_r - hp, disc_b - hp], start=200, end=340, fill="#4a6bb5", width=max(2, s // 120))
                except Exception:
                    pass
                # Shackle
                bw = max(8, s // 20)
                cx = s // 2
                sh_w = int(s * 0.34)
                lx = cx - sh_w // 2
                rx = cx + sh_w // 2
                sh_top = pad + int(s * 0.12)
                sh_mid = s // 2 - s // 30
                # Shadow under shackle
                try:
                    d.arc([lx + 2, sh_top + 2, rx + 2, sh_mid + 10], start=180, end=0, fill="#0b1020", width=bw)
                except Exception:
                    pass
                d.arc([lx, sh_top, rx, sh_mid + 8], start=180, end=0, fill="#e6edff", width=bw)
                d.rectangle([lx, sh_mid - 2, lx + bw, sh_mid + 12], fill="#e6edff")
                d.rectangle([rx - bw, sh_mid - 2, rx, sh_mid + 12], fill="#e6edff")
                # Inner shackle highlight
                hbw = max(2, bw // 3)
                try:
                    d.arc([lx + bw // 2, sh_top + hbw, rx - bw // 2, sh_mid], start=180, end=0, fill="#ffffff", width=hbw)
                except Exception:
                    pass
                # Body
                body_top = sh_mid + 6
                bw_body = int(s * 0.42)
                bl = cx - bw_body // 2
                br = cx + bw_body // 2
                bb = s - pad - int(s * 0.10)
                radius = max(14, s // 16)
                # Body shadow
                d.rounded_rectangle([bl + 3, body_top + 4, br + 3, bb + 4], radius=radius, fill=(0, 0, 0, 70))
                d.rounded_rectangle([bl, body_top, br, bb], radius=radius, fill="#2e4a82", outline="#c8d7ff", width=max(2, s // 150))
                # Bevel top edge
                d.rounded_rectangle([bl + 3, body_top + 3, br - 3, body_top + int(s * 0.07)], radius=max(6, radius - 4), fill="#3f5fa8")
                d.rounded_rectangle([bl + 3, body_top + 3 + int(s * 0.03), br - 3, body_top + int(s * 0.05)], radius=2, fill="#6b8bd6")
                # Keyhole — outer ring
                kr_outer = s // 20
                kx, ky = cx, body_top + (bb - body_top) // 2 + s // 40
                d.ellipse([kx - kr_outer - 3, ky - kr_outer - 3, kx + kr_outer + 3, ky + kr_outer + 3], fill="#0f1a33")
                d.ellipse([kx - kr_outer, ky - kr_outer, kx + kr_outer, ky + kr_outer], fill="#f0f4ff", outline="#a8bee8", width=1)
                # Keyhole stem
                sw = max(6, kr_outer // 2)
                stem_top = ky + kr_outer // 2
                stem_bot = ky + kr_outer + int(s * 0.06)
                d.polygon([(kx - sw, stem_top), (kx + sw, stem_top), (kx + max(3, sw // 2), stem_bot), (kx - max(3, sw // 2), stem_bot)], fill="#f0f4ff")
                # Keyhole inner shadow dot
                d.ellipse([kx - 3, ky - 3, kx + 5, ky + 5], fill=(160, 175, 210, 90))
                scaled = im.resize((size, size), Image.LANCZOS)
                return scaled

            badge = _lock_badge(96)
            self._lock_icon = ImageTk.PhotoImage(badge)
            self._title_icons_ready = True
        except Exception:
            try:
                import tkinter as _tk
                self._lock_icon = _tk.PhotoImage(width=1, height=1)
                self._title_icons_ready = True
            except Exception:
                pass

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        for widget in self.parent.winfo_children():
            widget.destroy()

        container = ttk.Frame(self.parent, padding=15)
        container.pack(fill="both", expand=True)

        # --- Title row (title + expired badge + mobile icon opposite) -----------
        title_row = ttk.Frame(container)
        title_row.pack(fill="x", pady=(0, 8))
        self.title_label = ttk.Label(
            title_row, text=self.i18n.t("shift.title"), font=("Segoe UI", 16, "bold")
        )
        self.title_label.pack(side="left")
        self.expired_badge = tk.Label(
            title_row,
            text="",
            bg="#C62828",
            fg="white",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=3,
        )
        # Right side of title row — mobile icon + unlock
        self._title_right = ttk.Frame(title_row)
        self._title_right.pack(side="right")
        self._mobile_status_var = tk.StringVar(value="")
        self._mobile_status_label = ttk.Label(
            self._title_right, textvariable=self._mobile_status_var,
            bootstyle=SECONDARY, font=("Segoe UI", 8)
        )
        self._mobile_status_label.pack(side="left", padx=(0, 6))
        # Unlock button (visible only while locked) — lets PC unlock even after dialog closed
        # Also reachable from inside the lock overlay itself
        self._mobile_unlock_btn = ttk.Button(
            self._title_right,
            text=self.i18n.t("shift.mobile_unlock"),
            bootstyle=DANGER,
            command=self._on_mobile_unlock_from_pc,
            width=13,
        )
        # not packed until locked
        self._mobile_btn = ttk.Button(
            self._title_right,
            text=self.i18n.t("shift.manage_via_mobile"),
            bootstyle=INFO,
            command=self._on_manage_via_mobile,
        )
        self._mobile_btn.pack(side="right")

        # Keep refs for overlay
        self._shift_container = container
        self._form_frame_ref = None  # set below

        # --- Assign Shift — Notebook with Start / End tabs ------------------
        form_frame, form_body = label_frame(container, self.i18n.t("shift.form_title"), pad=8)
        form_frame.pack(fill="x", pady=(0, 15))
        self._form_frame_ref = form_frame

        self._form_nb = ttk.Notebook(form_body)
        self._form_nb.pack(fill="both", expand=True)
        self._start_tab = ttk.Frame(self._form_nb, padding=8)
        self._end_tab = ttk.Frame(self._form_nb, padding=8)
        self._form_nb.add(self._start_tab, text=self.i18n.t("shift.tab_start"))
        self._form_nb.add(self._end_tab, text=self.i18n.t("shift.tab_end"))
        self._build_start_tab(self._start_tab)
        self._build_end_tab(self._end_tab)

        # Active shifts
        active_frame, active_body = label_frame(container, self.i18n.t("shift.active"), pad=8)
        active_frame.pack(fill="both", expand=True, pady=(0, 10))

        btn_row = ttk.Frame(active_body)
        btn_row.pack(fill="x", pady=(0, 4))
        self.refresh_btn = ttk.Button(
            btn_row,
            text=self.i18n.t("shift.refresh"),
            bootstyle=INFO,
            command=self._refresh_active,
            width=12,
        )
        self.refresh_btn.pack(side="right", padx=(0, 8))
        self.history_btn = ttk.Button(
            btn_row,
            text=self.i18n.t("shift.history"),
            bootstyle=SECONDARY,
            command=self._open_history_dialog,
            width=12,
        )
        self.history_btn.pack(side="right")

        tree_frame = ttk.Frame(active_body)
        tree_frame.pack(fill="both", expand=True)

        self.tree = ttk.Treeview(
            tree_frame,
            columns=self.COLUMNS,
            show="headings",
            selectmode="browse",
            height=8,
        )
        for col in self.COLUMNS:
            self.tree.heading(col, text=self.i18n.t(self.COL_KEYS[col]))
            if col == "employee":
                self.tree.column(col, width=150, anchor="w")
            elif col == "location":
                self.tree.column(col, width=130, anchor="center")
            elif col == "type":
                self.tree.column(col, width=80, anchor="center")
            elif col in ("duration", "remaining", "end", "action"):
                self.tree.column(col, width=90, anchor="center")
            else:
                self.tree.column(col, width=80, anchor="center")

        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self._on_delete)
        self.tree.bind("<Return>", self._on_delete)

        # Output box
        out_frame, out_body = label_frame(container, self.i18n.t("shift.output"), pad=8)
        out_frame.pack(fill="x", pady=(0, 0))
        self.output_var = tk.StringVar()
        self.output_entry = ttk.Entry(
            out_body,
            textvariable=self.output_var,
            state="readonly",
            font=("Consolas", 10),
        )
        self.output_entry.pack(fill="x")

        self._populate_employees()
        self._refresh_active()
        self._update_capacity_hint()
        self._refresh_end_tab()

    # -------------------------------------------------------- Start tab
    def _build_start_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(1, weight=1)

        ttk.Label(parent, text=self.i18n.t("shift.form_employee")).grid(
            row=0, column=0, sticky="w", pady=4
        )
        self.search_var = tk.StringVar()
        self.employee_combo = ttk.Combobox(
            parent,
            textvariable=self.search_var,
            state="normal",
            width=34,
        )
        self.employee_combo.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=4)
        self.employee_combo.bind("<KeyRelease>", lambda *_: self._on_combo_search())
        self.employee_combo.bind("<<ComboboxSelected>>", lambda *_: self._on_combo_select())
        self.employee_combo.bind("<Return>", lambda *_: self._on_combo_select())
        self._selected_employee: Optional[Employee] = None

        self.badge_var = tk.StringVar(value=self.i18n.t("shift.no_selection"))
        self.badge_label = ttk.Label(
            parent,
            textvariable=self.badge_var,
            font=("Segoe UI", 9, "italic"),
            bootstyle=SECONDARY,
        )
        self.badge_label.grid(row=1, column=0, columnspan=3, sticky="w", padx=(8, 0), pady=(0, 6))

        ttk.Label(parent, text=self.i18n.t("shift.form_type")).grid(
            row=2, column=0, sticky="w", pady=4
        )
        self.type_var = tk.StringVar(value=SHIFT_TYPES[0])
        self.type_combo = ttk.Combobox(
            parent,
            textvariable=self.type_var,
            values=list(SHIFT_TYPES),
            state="readonly",
            width=34,
        )
        self.type_combo.grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=4)
        self.type_combo.bind("<<ComboboxSelected>>", lambda *_: self._on_type_change())

        self.location_label = ttk.Label(parent, text=self.i18n.t("shift.form_location"))
        self.location_label.grid(row=3, column=0, sticky="w", pady=4)
        self.location_var = tk.StringVar()
        self.location_combo = ttk.Combobox(
            parent, textvariable=self.location_var, state="readonly", width=34
        )
        self.location_combo.grid(row=3, column=1, sticky="ew", padx=(8, 0), pady=4)
        self.location_combo.bind("<<ComboboxSelected>>", lambda *_: self._update_capacity_hint())

        self.duration_label = ttk.Label(parent, text=self.i18n.t("shift.form_duration"))
        self.duration_label.grid(row=4, column=0, sticky="w", pady=4)
        self.duration_var = tk.StringVar(value=str(SHIFT_MIN_DURATION))
        self.dur_spin = ttk.Spinbox(
            parent,
            from_=SHIFT_MIN_DURATION,
            to=SHIFT_MAX_DURATION,
            textvariable=self.duration_var,
            width=10,
        )
        self.dur_spin.grid(row=4, column=1, sticky="w", padx=(8, 0), pady=4)
        self.duration_range_label = ttk.Label(
            parent,
            text=f"({SHIFT_MIN_DURATION}-{SHIFT_MAX_DURATION})",
            bootstyle=SECONDARY,
        )
        self.duration_range_label.grid(row=4, column=2, sticky="w", padx=(6, 0))

        self._populate_locations()

        self.capacity_var = tk.StringVar()
        ttk.Label(parent, textvariable=self.capacity_var, bootstyle=INFO).grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )

        if is_windows():
            self._build_auto_paste_toggle(parent)

        btn_frame = ttk.Frame(parent)
        btn_frame.grid(row=8, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self._assign_btn = ttk.Button(
            btn_frame,
            text=self.i18n.t("shift.assign"),
            bootstyle=SUCCESS,
            command=self._assign,
        )
        self._assign_btn.pack(side="left", padx=(0, 8))
        ttk.Button(
            btn_frame,
            text=self.i18n.t("shift.clear"),
            bootstyle=SECONDARY,
            command=self._clear_form,
        ).pack(side="left")

    # ---------------------------------------------------------- End tab
    def _build_end_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(1, weight=1)

        # Member selector (same UX as Start — searchable Combobox + badge)
        ttk.Label(parent, text=self.i18n.t("shift.end_member")).grid(
            row=0, column=0, sticky="w", pady=4
        )
        self._end_search_var = tk.StringVar()
        self._end_member_combo = ttk.Combobox(
            parent,
            textvariable=self._end_search_var,
            state="normal",
            width=34,
        )
        self._end_member_combo.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=4)
        self._end_member_combo.bind("<KeyRelease>", lambda *_: self._on_end_combo_search())
        self._end_member_combo.bind("<<ComboboxSelected>>", lambda *_: self._on_end_combo_select())
        self._end_member_combo.bind("<Return>", lambda *_: self._on_end_combo_select())

        self._end_badge_var = tk.StringVar(value=self.i18n.t("shift.no_selection"))
        ttk.Label(
            parent,
            textvariable=self._end_badge_var,
            font=("Segoe UI", 9, "italic"),
            bootstyle=SECONDARY,
        ).grid(row=1, column=0, columnspan=3, sticky="w", padx=(8, 0), pady=(0, 6))

        # Shift type (Revive / Paziresh / Havaee)
        ttk.Label(parent, text=self.i18n.t("shift.end_shift_type")).grid(
            row=2, column=0, sticky="w", pady=4
        )
        self._end_type_var = tk.StringVar(value=SHIFT_TYPES[0])
        self._end_type_combo = ttk.Combobox(
            parent,
            textvariable=self._end_type_var,
            values=list(SHIFT_TYPES),
            state="readonly",
            width=34,
        )
        self._end_type_combo.grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=4)

        # Auto-paste toggle — same behaviour as Start tab (shared setting)
        self._end_auto_paste_var = tk.BooleanVar(
            value=bool(self.settings.auto_paste_enabled) if self.settings else False
        )
        ttk.Checkbutton(
            parent,
            text=self.i18n.t("shift.auto_paste_label"),
            variable=self._end_auto_paste_var,
            bootstyle="round-toggle",
            command=self._on_end_auto_paste_toggle,
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Label(
            parent,
            text=self.i18n.t("shift.auto_paste_hint"),
            bootstyle=SECONDARY,
            wraplength=480,
            font=("Segoe UI", 8),
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(0, 2))

        # Buttons like Start: End Shift + Clear
        btn_frame = ttk.Frame(parent)
        btn_frame.grid(row=5, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self._end_btn = ttk.Button(
            btn_frame,
            text=self.i18n.t("shift.end_btn"),
            bootstyle=DANGER,
            command=self._end_shift,
        )
        self._end_btn.pack(side="left", padx=(0, 8))
        ttk.Button(
            btn_frame,
            text=self.i18n.t("shift.clear"),
            bootstyle=SECONDARY,
            command=self._clear_end_form,
        ).pack(side="left")

    # ------------------------------------------------------------ employees
    def _build_auto_paste_toggle(self, form_body: ttk.Frame) -> None:
        enabled = bool(self.settings.auto_paste_enabled) if self.settings else False
        self._auto_paste_var = tk.BooleanVar(value=enabled)
        self.auto_paste_toggle = ttk.Checkbutton(
            form_body,
            text=self.i18n.t("shift.auto_paste_label"),
            variable=self._auto_paste_var,
            bootstyle="round-toggle",
            command=self._on_auto_paste_toggle,
        )
        self.auto_paste_toggle.grid(row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Label(
            form_body,
            text=self.i18n.t("shift.auto_paste_hint"),
            bootstyle=SECONDARY,
            wraplength=520,
            font=("Segoe UI", 8),
        ).grid(row=7, column=0, columnspan=3, sticky="w", pady=(0, 2))

    def _on_auto_paste_toggle(self) -> None:
        if getattr(self, "_syncing_auto_paste", False):
            return
        if self.settings is None or self._auto_paste_var is None:
            return
        self._syncing_auto_paste = True
        try:
            self.settings.auto_paste_enabled = bool(self._auto_paste_var.get())
            if getattr(self, "_end_auto_paste_var", None) is not None:
                self._end_auto_paste_var.set(bool(self._auto_paste_var.get()))
        finally:
            self._syncing_auto_paste = False

    def _on_end_auto_paste_toggle(self) -> None:
        if getattr(self, "_syncing_auto_paste", False):
            return
        if self.settings is None or getattr(self, "_end_auto_paste_var", None) is None:
            return
        self._syncing_auto_paste = True
        try:
            self.settings.auto_paste_enabled = bool(self._end_auto_paste_var.get())
            if self._auto_paste_var is not None:
                self._auto_paste_var.set(bool(self._end_auto_paste_var.get()))
        finally:
            self._syncing_auto_paste = False

    def _populate_employees(self) -> None:
        self._all_employees = self.service.get_all_employees()
        self._employee_map = {}
        self._end_employee_map = {}
        for e in self._all_employees:
            label = f"{e.name}  ({e.referral})"
            self._employee_map[label] = e
            self._end_employee_map[label] = e
        if hasattr(self, "employee_combo") and self.employee_combo is not None:
            self.employee_combo["values"] = list(self._employee_map)
        if hasattr(self, "_end_member_combo") and self._end_member_combo is not None:
            self._end_member_combo["values"] = list(self._end_employee_map.keys())

    def _on_combo_search(self) -> None:
        query = self.search_var.get().strip().lower()
        if not query:
            self.employee_combo["values"] = []
            return
        matches = [
            f"{e.name}  ({e.referral})"
            for e in self._all_employees
            if query in e.name.lower() or query in e.referral.lower()
        ]
        self.employee_combo["values"] = matches
        if len(matches) == 1 and not self.employee_combo.get() == matches[0]:
            self.employee_combo.event_generate("<<ComboboxSelected>>")

    def _on_combo_select(self) -> None:
        value = self.search_var.get().strip()
        emp = self._employee_map.get(value)
        if emp is None:
            for e in self._all_employees:
                if value and (e.name.lower() in value.lower() or value.lower() in e.name.lower()):
                    emp = e
                    break
        self._selected_employee = emp
        self._update_badge()

    def _update_badge(self) -> None:
        if self._selected_employee is None:
            self.badge_var.set(self.i18n.t("shift.no_selection"))
            self.badge_label.configure(foreground="gray")
        else:
            e = self._selected_employee
            self.badge_var.set(
                self.i18n.t("shift.selected_badge", name=e.name, referral=e.referral, rank=self.i18n.job_label(e.job_role))
            )
            self.badge_label.configure(foreground="#2E7D32")

    def _refresh_end_tab(self) -> None:
        # No-op — End member list is synced in _populate_employees from all employees
        if hasattr(self, "_end_badge_var") and self._end_badge_var is not None:
            self._update_end_badge()

    def _on_end_combo_search(self) -> None:
        if not hasattr(self, "_end_search_var") or self._end_search_var is None:
            return
        query = self._end_search_var.get().strip().lower()
        if not query:
            self._end_member_combo["values"] = list(self._end_employee_map.keys()) if hasattr(self, "_end_employee_map") else []
            return
        matches = [k for k in (self._end_employee_map.keys() if hasattr(self, "_end_employee_map") else []) if query in k.lower()]
        self._end_member_combo["values"] = matches

    def _on_end_combo_select(self) -> None:
        if not hasattr(self, "_end_search_var") or self._end_search_var is None:
            return
        value = self._end_search_var.get().strip()
        emp = (self._end_employee_map.get(value) if hasattr(self, "_end_employee_map") else None)
        if emp is None:
            for label, e in (self._end_employee_map.items() if hasattr(self, "_end_employee_map") else []):
                if value and (e.name.lower() in value.lower() or value.lower() in e.name.lower()):
                    emp = e
                    break
        self._end_selected_employee = emp
        self._update_end_badge()

    def _update_end_badge(self) -> None:
        if not hasattr(self, "_end_badge_var") or self._end_badge_var is None:
            return
        if self._end_selected_employee is None:
            self._end_badge_var.set(self.i18n.t("shift.no_selection"))
            return
        e = self._end_selected_employee
        # Show same badge format as Start tab
        self._end_badge_var.set(
            self.i18n.t("shift.selected_badge", name=e.name, referral=e.referral, rank=self.i18n.job_label(e.job_role))
        )

    def _end_shift(self) -> None:
        if self._guard_mobile_locked():
            return
        # If a member is selected, always produce End output even if they have no active shifts.
        # Else -> end ALL active shifts (bulk for everyone).
        stype_filter = self._end_type_var.get().strip() if self._end_type_var and self._end_type_var.get() else ""
        # default to End-tab type, fallback to active shift's own type
        def _end_output_for(emp_name: str, fallback_type: str = "") -> str:
            st = stype_filter or fallback_type or (self._end_type_var.get() if self._end_type_var else "") or SHIFT_TYPES[0]
            return self.shift_service.build_end_output(st.strip(), emp_name)

        if getattr(self, "_end_selected_employee", None) is not None:
            emp = self._end_selected_employee
            ids = {s.shift_id for s in self.active_shifts if s.employee_id == emp.id}
            # filter by End-tab type when meaningful
            if stype_filter and ids:
                filtered = {s.shift_id for s in self.active_shifts if s.shift_id in ids and s.shift_type == stype_filter}
                if filtered:
                    ids = filtered
            # --- No active shift? still generate End output for this member ---
            if not ids:
                output = _end_output_for(emp.name)
                self.output_var.set(output)
                self.output_entry.configure(bootstyle=SUCCESS)
                copied = self._copy_to_clipboard(output)
                notice = self.i18n.t("shift.selected_badge", name=emp.name, referral=emp.referral, rank=self.i18n.job_label(emp.job_role))
                if copied:
                    notice += "\n\n" + self.i18n.t("shift.copied")
                show_notification("success", title=self.i18n.t("title.shift_ended"), message=notice)
                self._maybe_auto_paste(output)
                return
        else:
            ids = {s.shift_id for s in self.active_shifts}
            if stype_filter and ids:
                filtered = {s.shift_id for s in self.active_shifts if s.shift_type == stype_filter}
                if not filtered:
                    # A type filter that matches nothing must NOT widen back to the
                    # whole active list — that would end everyone's shift because of
                    # an empty selection.
                    show_notification(
                        "warning",
                        title=self.i18n.t("title.shift"),
                        message=self.i18n.t("shift.end_no_members"),
                    )
                    return
                ids = filtered
        if not ids:
            show_notification("warning", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.end_no_members"))
            return
        id_to_info: dict[int, tuple[str, str]] = {}
        for sid in ids:
            m = next((s for s in self.active_shifts if s.shift_id == sid), None)
            if m is not None:
                id_to_info[sid] = (m.shift_type, m.employee_name)
        lines: list[str] = []
        ended = 0
        for sid in list(ids):
            stype, ename = id_to_info.get(sid, ("", ""))
            if stype and ename:
                lines.append(self.shift_service.build_end_output(stype, ename))
            try:
                self.shift_service.end_shift(sid)
                self._notified_shift_ids.discard(sid)
                self._expired_shift_ids.discard(sid)
                ended += 1
            except DatabaseError as exc:
                show_notification("error", title=self.i18n.t("title.database"), message=str(exc))
        if ended:
            output = "\n".join(lines) if lines else ""
            if output:
                self.output_var.set(output)
                self.output_entry.configure(bootstyle=SUCCESS)
                copied = self._copy_to_clipboard(output)
                notice = self.i18n.t("shift.end_success", count=ended)
                if copied:
                    notice += "\n\n" + self.i18n.t("shift.copied")
                show_notification("success", title=self.i18n.t("title.shift_ended"), message=notice)
                self._maybe_auto_paste(output)
            else:
                show_notification("success", title=self.i18n.t("title.shift_ended"), message=self.i18n.t("shift.end_success", count=ended))
        self._refresh_active()
        self._update_capacity_hint()
        self.on_change()

    def _clear_end_form(self) -> None:
        self._end_selected_employee = None
        if hasattr(self, "_end_search_var") and self._end_search_var is not None:
            self._end_search_var.set("")
        if hasattr(self, "_end_member_combo") and self._end_member_combo is not None:
            # keep values but clear selection
            try:
                self._end_member_combo.selection_clear()
            except Exception:
                pass
        if self._end_type_var is not None:
            self._end_type_var.set(SHIFT_TYPES[0])
        self._update_end_badge()
        # auto-paste is shared; don't reset it on Clear

    # --------------------------------------------------------------- location
    def _populate_locations(self) -> None:
        shift_type = self.type_var.get()
        locations = self.shift_service.locations_for_type(shift_type)
        if shift_type == "Havaee":
            self.location_combo.configure(values=[])
            self.location_var.set("")
            self.location_label.grid_remove()
            self.location_combo.grid_remove()
        else:
            self.location_label.grid()
            self.location_combo.grid()
            self.location_combo.configure(values=locations)
            if locations:
                self.location_var.set(locations[0])
            else:
                self.location_var.set("")
        self._update_duration_range()

    def _update_duration_range(self) -> None:
        shift_type = self.type_var.get()
        if shift_type == "Havaee":
            min_dur = HAVAEE_SHIFT_MIN_DURATION
            max_dur = HAVAEE_SHIFT_MAX_DURATION
        else:
            min_dur = SHIFT_MIN_DURATION
            max_dur = SHIFT_MAX_DURATION
        self.dur_spin.configure(from_=min_dur, to=max_dur)
        self.duration_range_label.configure(text=f"({min_dur}-{max_dur})")
        try:
            current = int(self.duration_var.get())
            if current < min_dur or current > max_dur:
                self.duration_var.set(str(min_dur))
        except (ValueError, TypeError):
            self.duration_var.set(str(min_dur))

    def _on_type_change(self) -> None:
        self._populate_locations()
        self._update_capacity_hint()

    # ------------------------------------------------------------------ assign
    def _guard_mobile_locked(self) -> bool:
        """Return True if action should be blocked because mobile holds the lock."""
        try:
            if self._mobile_locked or (self._mobile_service is not None and self._mobile_service.is_locked()):
                show_notification("warning", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.lock_hint"))
                return True
        except Exception:
            pass
        return False

    def _assign(self) -> None:
        if self._guard_mobile_locked():
            return

        employee = self._selected_employee
        if employee is None:
            show_notification("warning", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.err_employee"))
            return
        shift_type = self.type_var.get()
        location = self.location_var.get()
        duration = self.duration_var.get()
        try:
            _shift, output = self.shift_service.assign_shift(employee, location, duration, shift_type)
        except ShiftValidationError as exc:
            show_notification("error", title=self.i18n.t("title.validation"), message=str(exc))
            self._update_capacity_hint()
            return
        except DatabaseError as exc:
            show_notification("error", title=self.i18n.t("title.database"), message=str(exc))
            return

        self.output_var.set(output)
        self.output_entry.configure(bootstyle=SUCCESS)
        copied = self._copy_to_clipboard(output)
        notice = self.i18n.t("shift.added", name=employee.name, location=location)
        if copied:
            notice += "\n\n" + self.i18n.t("shift.copied")
        show_notification("success", title=self.i18n.t("title.shift"), message=notice)
        self._maybe_auto_paste(output)
        self._clear_form()
        self._refresh_active()
        self._update_capacity_hint()
        self.on_change()

    def _clear_form(self) -> None:
        self._selected_employee = None
        if hasattr(self, "search_var"):
            self.search_var.set("")
        if hasattr(self, "employee_combo"):
            self.employee_combo["values"] = []
        self._update_badge()
        self.type_var.set(SHIFT_TYPES[0])
        self.duration_var.set(str(SHIFT_MIN_DURATION))
        self.output_var.set("")
        self.output_entry.configure(bootstyle="default")
        self._populate_locations()
        self._update_capacity_hint()

    # ------------------------------------------------------------ capacity UI
    def _update_capacity_hint(self) -> None:
        location = self.location_var.get() if hasattr(self, "location_var") else ""
        if not location:
            if hasattr(self, "capacity_var"):
                self.capacity_var.set("")
            return
        try:
            count = self.shift_service.get_active_count(location)
        except Exception:
            count = 0
        self.capacity_var.set(self.i18n.t("shift.capacity_info", count=count))

    @staticmethod
    def _copy_to_clipboard(text: str) -> bool:
        try:
            root = tk._default_root
            if root is None:
                return False
            root.clipboard_clear()
            root.clipboard_append(text)
            root.update()
            return True
        except Exception:
            return False

    def _maybe_auto_paste(self, output: str) -> None:
        if not self.settings or not self.settings.auto_paste_enabled:
            return
        target = self.settings.target_window.strip()
        if not target:
            show_notification("warning", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.auto_paste_no_target"))
            return
        root = self.root if self.root is not None else tk._default_root
        def on_done(ok: bool, message: str) -> None:
            def _update() -> None:
                if ok:
                    show_notification("info", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.auto_paste_success"), timeout=3000)
                else:
                    show_notification("error", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.auto_paste_error", error=message))
            if root is not None:
                root.after(0, _update)
            else:
                _update()
        auto_paste_to_target(target, output, on_done=on_done)

    # ------------------------------------------------------------- active list
    def _refresh_active(self) -> None:
        self.active_shifts = self.shift_service.get_active_shifts()
        current_active_ids = {s.shift_id for s in self.active_shifts}
        for shift in self.active_shifts:
            if shift.remaining_seconds <= 0 and shift.shift_id not in self._notified_shift_ids:
                self._notified_shift_ids.add(shift.shift_id)
                notify_warning(title=self.i18n.t("title.shift_ended"), message=self.i18n.t("shift.expired_notified"))
        self._expired_shift_ids = {s.shift_id for s in self.active_shifts if s.remaining_seconds <= 0}
        self._update_expired_badge()
        self._notified_shift_ids &= current_active_ids
        for item in self.tree.get_children():
            self.tree.delete(item)
        if not self.active_shifts:
            self.tree.insert("", "end", iid="__placeholder__", values=("-",) * len(self.COLUMNS))
            self.tree.configure(selectmode="none")
            self._start_timer()
            # keep End tab in sync
            self._refresh_end_tab()
            return
        self.tree.configure(selectmode="browse")
        loc_counts: dict[str, int] = {}
        for s in self.active_shifts:
            if s.location:
                loc_counts[s.location] = loc_counts.get(s.location, 0) + 1
        for shift in self.active_shifts:
            remaining = self.shift_service.format_remaining(shift.remaining_seconds)
            end = shift.end_time[11:16]
            if shift.location:
                loc_text = f"{shift.location} ({loc_counts[shift.location]}/2)"
            else:
                loc_text = "-"
            self.tree.insert("", "end", iid=str(shift.shift_id), values=(shift.employee_name, loc_text, shift.shift_type, f"{shift.duration_minutes}m", remaining, end, self.i18n.t("btn.delete")))
        self._start_timer()
        self._refresh_end_tab()

    def _update_expired_badge(self) -> None:
        if self._expired_shift_ids and hasattr(self, "expired_badge"):
            self.expired_badge.configure(text=self.i18n.t("shift.expired_badge"))
            self.expired_badge.pack(side="left", padx=(12, 0))
        elif hasattr(self, "expired_badge"):
            self.expired_badge.pack_forget()

    def _start_timer(self) -> None:
        if self._timer_id:
            self.parent.after_cancel(self._timer_id)
            self._timer_id = None
        if not self.active_shifts:
            return
        self._timer_id = self.parent.after(self.TICK_MS, self._tick)

    def _tick(self) -> None:
        by_id = {s.shift_id: s for s in self.active_shifts}
        changed = False
        for row_id in self.tree.get_children():
            try:
                shift_id = int(row_id)
            except ValueError:
                continue
            match = by_id.get(shift_id)
            if match is None:
                continue
            match.remaining_seconds = max(0, match.remaining_seconds - 1)
            self.tree.set(row_id, "remaining", self.shift_service.format_remaining(match.remaining_seconds))
            if match.remaining_seconds <= 0:
                changed = True
        if changed:
            self._refresh_active()
        else:
            self._timer_id = self.parent.after(self.TICK_MS, self._tick)

    def _on_delete(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        row_id = selection[0]
        try:
            shift_id = int(row_id)
        except ValueError:
            return
        match = next((s for s in self.active_shifts if s.shift_id == shift_id), None)
        if match is None:
            return
        if not ask_confirm(self.parent, self.i18n.t("title.shift_ended"), self.i18n.t("shift.confirm_end", name=match.employee_name, location=match.location)):
            return
        try:
            self.shift_service.end_shift(shift_id)
            self._notified_shift_ids.discard(shift_id)
            self._expired_shift_ids.discard(shift_id)
            self._update_expired_badge()
            show_notification("success", title=self.i18n.t("title.shift_ended"), message=self.i18n.t("shift.ended", name=match.employee_name))
        except DatabaseError as exc:
            show_notification("error", title=self.i18n.t("title.database"), message=str(exc))
        self._refresh_active()
        self._update_capacity_hint()
        self.on_change()

    # ------------------------------------------------------------ language/i18n
    def apply_language(self) -> None:
        self._build()

    def refresh(self) -> None:
        self._populate_employees()
        self._populate_locations()
        self._refresh_active()
        self._update_capacity_hint()
        self._refresh_end_tab()
        # Re-apply lock state after rebuild
        if self._mobile_service is not None:
            try:
                locked = self._mobile_service.is_locked()
                if locked != self._mobile_locked:
                    self._set_locked(locked)
            except Exception:
                pass

    def destroy(self) -> None:
        if self._timer_id:
            self.parent.after_cancel(self._timer_id)
            self._timer_id = None
        self._stop_mobile_poll()

    def _open_history_dialog(self) -> None:
        CompletedShiftsDialog(self.parent, self.shift_service, self.i18n)

    # ================================================================
    # Mobile Shift Management — PC lock + link generation + polling
    # ================================================================
    def _apply_mobile_output(self, output: str) -> None:
        """Apply output that was generated on the phone onto the PC (clipboard + auto-paste)."""
        if not output:
            return
        try:
            self.output_var.set(output)
            try: self.output_entry.configure(bootstyle=SUCCESS)
            except Exception: pass
            self._copy_to_clipboard(output)
            self._maybe_auto_paste(output)
        except Exception:
            pass
        try:
            self._refresh_active()
            self._update_capacity_hint()
            self.on_change()
        except Exception:
            pass
        try: show_notification("success", title=self.i18n.t("title.shift"), message=output[:120])
        except Exception: pass

    def _handle_mobile_output(self, output: str) -> None:
        """Called from HTTP thread — marshal to Tk thread."""
        try:
            root = self.root if self.root is not None else tk._default_root
            if root is not None:
                root.after(0, lambda o=output: self._apply_mobile_output(o))
                return
        except Exception:
            pass
        try: self._apply_mobile_output(output)
        except Exception: pass

    def attach_mobile_services(self, mobile_service, mobile_server) -> None:
        """Inject mobile services (called from app.py after server starts)."""
        self._mobile_service = mobile_service
        self._mobile_server = mobile_server
        # Wire server -> PC auto-paste/clipboard hook: when the phone creates/ends a shift,
        # its output lands on the PC (F8/Ctrl+V/Enter if auto-paste is on).
        try:
            from mobile.mobile_shift_server import MobileShiftHandler as _MH
            _MH.on_output = self._handle_mobile_output  # type: ignore
        except Exception:
            pass
        # If a session is already active (e.g. app restarted while mobile open),
        # immediately reflect locked state.
        try:
            if mobile_service.is_locked():
                self._set_locked(True)
                st = mobile_service.get_status()
                rem = st.get("remaining_seconds", 0)
                m, s = divmod(max(0, int(rem)), 60)
                self._mobile_status_var.set(self.i18n.t("shift.mobile_locked_hint", time=f"{m:02d}:{s:02d}"))
                self._start_mobile_poll()
        except Exception:
            pass

    # Backwards-compat alias
    def bind_mobile_services(self, *a, **kw):
        return self.attach_mobile_services(*a, **kw)

    def _on_manage_via_mobile(self) -> None:
        if self._mobile_service is None or self._mobile_server is None:
            show_notification("warning", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.mobile_not_ready"))
            return
        if getattr(self, "_creating_mobile", False):
            return
        # If already locked, just re-show the current link. The status payload no
        # longer carries the token, so fall back to the copy captured when this
        # session was created.
        try:
            if self._mobile_service.is_locked():
                st = self._mobile_service.get_status()
                tok = self._mobile_token
                url = self._mobile_url or (self._mobile_server.get_url_for_token(tok) if tok else "")
                if tok and url:
                    self._show_mobile_link_dialog(url, tok, st.get("expires_at", ""))
                    return
                show_notification("warning", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.mobile_already_locked"))
                return
        except Exception:
            pass
        self._creating_mobile = True
        if hasattr(self, "_mobile_btn"):
            try: self._mobile_btn.configure(state="disabled")
            except Exception: pass
        try:
            sess = self._mobile_service.create_session()
            if not sess.get("created"):
                # A session appeared while we were waiting (another client won
                # the race). Show the existing lock state rather than inventing
                # a second link we do not hold a token for.
                self._set_locked(True)
                show_notification("warning", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.mobile_already_locked"))
                return
            tok = sess["token"]
            url = self._mobile_server.get_url_for_token(tok)
            self._mobile_url = url
            self._mobile_token = tok
            self._set_locked(True)
            self._start_mobile_poll()
            try:
                self.shift_service.db.add_log("Mobile shift link generated")
            except Exception:
                pass
            self._show_mobile_link_dialog(url, tok, sess.get("expires_at", ""))
        except Exception as exc:
            show_notification("error", title=self.i18n.t("title.database"), message=str(exc))
            self._set_locked(False)
        finally:
            self._creating_mobile = False
            if hasattr(self, "_mobile_btn"):
                try: self._mobile_btn.configure(state="normal")
                except Exception: pass

    def _show_mobile_link_dialog(self, url: str, token: str, expires_at: str = "") -> None:
        dlg = tk.Toplevel(self.parent)
        dlg.title(self.i18n.t("shift.mobile_dialog_title"))
        dlg.geometry("560x380")
        dlg.resizable(False, False)
        dlg.transient(self.parent)
        dlg.grab_set()
        from ui.dialog import center_on_parent
        center_on_parent(dlg, self.parent, default=(560, 380))
        try: dlg.attributes("-toolwindow", True)
        except tk.TclError: pass

        outer = ttk.Frame(dlg, padding=16)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text=self.i18n.t("shift.mobile_dialog_title"), font=("Segoe UI", 13, "bold")).pack(anchor="w")
        ttk.Label(outer, text=self.i18n.t("shift.mobile_dialog_hint"), wraplength=520, bootstyle=SECONDARY, font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 10))

        # If the server could not bind a LAN address the QR code is a dead link —
        # say so up front instead of letting the user scan and fail silently.
        _warn = ""
        try:
            _warn = self._mobile_server.phone_reachable_hint() or ""
        except Exception:
            _warn = ""
        if _warn:
            warn = tk.Label(
                outer, text=_warn, wraplength=520, justify="left",
                bg="#fce8e6", fg="#a50e0e", font=("Segoe UI", 9, "bold"),
                relief="solid", bd=1, padx=8, pady=6,
            )
            warn.pack(fill="x", pady=(0, 10))

        # Link + QR side-by-side
        mid = ttk.Frame(outer); mid.pack(fill="both", expand=True, pady=(4, 8))
        mid.columnconfigure(0, weight=1)

        left = ttk.Frame(mid); left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        right = ttk.Frame(mid); right.grid(row=0, column=1, sticky="n")

        # Left: URL + copy + expiry — selectable, always-visible Entry
        # (previous readonly + ttk theme made text invisible on some themes;
        # keep it "normal" but block typing and force select-all on focus/click)
        row = ttk.Frame(left); row.pack(fill="x")
        ent = tk.Entry(row, font=("Consolas", 8), bg="white", fg="#1a1a2e",
                       relief="solid", bd=1, highlightthickness=0,
                       insertbackground="#1a1a2e")
        ent.insert(0, url)
        ent.pack(side="left", fill="x", expand=True, padx=(0, 8), ipady=4)
        def _select_all(_e=None):
            try:
                ent.selection_range(0, tk.END)
                ent.icursor(tk.END)
                ent.focus_set()
            except Exception:
                pass
            return "break"
        ent.bind("<Button-1>", _select_all)
        ent.bind("<FocusIn>", _select_all)
        ent.bind("<Key>", lambda e: "break" if len(e.keysym) == 1 or e.keysym in ("BackSpace", "Delete") else None)
        def _copy():
            try:
                dlg.clipboard_clear(); dlg.clipboard_append(url); dlg.update()
                show_notification("success", title=self.i18n.t("shift.mobile_copied_title"), message=self.i18n.t("shift.mobile_copied_msg"))
                copy_btn.configure(text=self.i18n.t("shift.mobile_copied_btn"))
                dlg.after(1600, lambda: copy_btn.configure(text=self.i18n.t("shift.mobile_copy")))
            except Exception:
                pass
        copy_btn = ttk.Button(row, text=self.i18n.t("shift.mobile_copy"), bootstyle=SECONDARY, command=_copy, width=9)
        copy_btn.pack(side="right")
        if expires_at:
            ttk.Label(left, text=self.i18n.t("shift.mobile_expires", time=expires_at[11:16] if len(expires_at) >= 16 else expires_at), bootstyle=SECONDARY, font=("Segoe UI", 8)).pack(anchor="w", pady=(8, 0))
        # Small URL label for reference
        ttk.Label(left, text=url, font=("Consolas", 7), bootstyle=SECONDARY, wraplength=340).pack(anchor="w", pady=(6, 0))

        # Right: QR code — try local `qrcode` first (offline), fallback to remote API
        qr_box = ttk.Frame(right)
        qr_box.pack()
        qr_holder = tk.Frame(qr_box, bg="white", bd=1, relief="solid")
        qr_holder.pack()
        qr_label = tk.Label(qr_holder, text="QR…", bg="white", fg="#888", font=("Segoe UI", 8), width=18, height=9)
        qr_label.pack(padx=4, pady=4)

        def _set_qr_image(photo):
            try:
                dlg._qr_img = photo  # type: ignore keep ref
                qr_label.configure(image=photo, text="", width=160, height=160)
            except Exception:
                pass

        def _load_qr_local():
            # Try local qrcode library (no internet needed)
            try:
                import qrcode as _qr  # type: ignore
                from PIL import Image, ImageTk  # type: ignore
                img = _qr.make(url)
                img = img.resize((160, 160))
                photo = ImageTk.PhotoImage(img)
                dlg.after(0, lambda: _set_qr_image(photo))
                return True
            except Exception:
                return False

        def _load_qr_remote():
            # PIL decodes the PNG bytes properly; tk.PhotoImage needs a Tk
            # photo format and cannot read raw PNG data directly.
            try:
                import urllib.request as _rq
                from PIL import Image as _PILImage, ImageTk as _PILImageTk
                import io
                qr_url = "https://api.qrserver.com/v1/create-qr-code/?size=160x160&data=" + __import__("urllib.parse").parse.quote(url, safe="")
                data = _rq.urlopen(qr_url, timeout=6).read()
                photo = _PILImageTk.PhotoImage(_PILImage.open(io.BytesIO(data)).convert("RGB").resize((160, 160)))
                dlg.after(0, lambda: _set_qr_image(photo))
            except Exception:
                dlg.after(0, lambda: qr_label.configure(text="QR failed"))

        import threading as _th
        def _qr_thread():
            if not _load_qr_local():
                _load_qr_remote()
        _th.Thread(target=_qr_thread, daemon=True).start()

        btn_row = ttk.Frame(outer); btn_row.pack(fill="x", pady=(10, 0))
        ttk.Button(btn_row, text=self.i18n.t("btn.close"), bootstyle=PRIMARY, command=dlg.destroy).pack(side="right")
        def _unlock():
            try:
                self._mobile_service.release(token=token)
                self._set_locked(False); self._stop_mobile_poll()
                show_notification("success", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.mobile_unlocked"))
            except Exception as exc:
                show_notification("error", title=self.i18n.t("title.database"), message=str(exc))
            dlg.destroy()
        ttk.Button(btn_row, text=self.i18n.t("shift.mobile_unlock"), bootstyle=DANGER, command=_unlock).pack(side="right", padx=(0, 8))

        dlg.update_idletasks()
        try:
            dw, dh = 560, 380
            if _warn:
                dh += 60
            px, py = self.parent.winfo_rootx(), self.parent.winfo_rooty()
            pw, ph = self.parent.winfo_width(), self.parent.winfo_height()
            dlg.geometry(f"{dw}x{dh}+{px+max(0,(pw-dw)//2)}+{py+max(0,(ph-dh)//2)}")
        except Exception:
            pass
        dlg.bind("<Escape>", lambda _e: dlg.destroy())

    def _on_mobile_unlock_from_pc(self) -> None:
        """Unlock directly from the PC title bar (works even after dialog closed)."""
        if self._mobile_service is None:
            return
        try:
            if not self._mobile_service.is_locked():
                self._set_locked(False)
                return
        except Exception:
            pass
        tok = ""
        try:
            st = self._mobile_service.get_status()
            tok = st.get("token") or self._mobile_token
        except Exception:
            tok = self._mobile_token
        try:
            self._mobile_service.release(token=tok or None)
        except Exception:
            try: self._mobile_service.release()
            except Exception: pass
        self._set_locked(False)
        self._stop_mobile_poll()
        show_notification("success", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.mobile_unlocked"))

    def _refresh_mobile_status_hint(self) -> None:
        """Restore status hint after hover leaves the icon."""
        if self._mobile_locked:
            try:
                st = self._mobile_service.get_status() if self._mobile_service else {}
                rem = int(st.get("remaining_seconds", 0))
                m, s = divmod(max(0, rem), 60)
                self._mobile_status_var.set(self.i18n.t("shift.mobile_locked_hint", time=f"{m:02d}:{s:02d}"))
                return
            except Exception:
                pass
        try: self._mobile_status_var.set("")
        except Exception: pass

    # -- Lock overlay --------------------------------------------------
    def _set_locked(self, locked: bool) -> None:
        self._mobile_locked = bool(locked)
        if locked:
            self._show_lock_overlay()
            self._disable_shift_controls(True)
            # Icon stays, just disabled + dimmed
            if hasattr(self, "_mobile_btn"):
                try: self._mobile_btn.configure(bootstyle=SECONDARY, state="disabled")
                except Exception: pass
            # Show unlock button in title bar so user can unlock after dialog closed
            if hasattr(self, "_mobile_unlock_btn"):
                try: self._mobile_unlock_btn.pack(side="left", padx=(6, 0))
                except Exception: pass
            try:
                st = self._mobile_service.get_status() if self._mobile_service else {}
                rem = int(st.get("remaining_seconds", 0))
                m, s = divmod(max(0, rem), 60)
                self._mobile_status_var.set(self.i18n.t("shift.mobile_locked_hint", time=f"{m:02d}:{s:02d}"))
            except Exception:
                pass
        else:
            self._hide_lock_overlay()
            self._disable_shift_controls(False)
            if hasattr(self, "_mobile_btn"):
                try: self._mobile_btn.configure(bootstyle=INFO, state="normal")
                except Exception: pass
            if hasattr(self, "_mobile_unlock_btn"):
                try: self._mobile_unlock_btn.pack_forget()
                except Exception: pass
            if hasattr(self, "_mobile_status_var"):
                try: self._mobile_status_var.set("")
                except Exception: pass
            self._mobile_url = ""; self._mobile_token = ""

    def _show_lock_overlay(self) -> None:
        if self._lock_overlay is not None:
            try:
                if self._lock_overlay.winfo_exists():
                    return
            except tk.TclError:
                pass
            self._lock_overlay = None
        parent = getattr(self, "_shift_container", self.parent)
        try:
            OVERLAY_BG = "#0e1020"
            CARD_BG = "#1b2136"
            CARD_BORDER = "#2b3658"
            overlay = tk.Frame(parent, bg=OVERLAY_BG)
            overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
            overlay.lift()

            # Centered card with simulated border + accent top bar
            card_outer = tk.Frame(overlay, bg=CARD_BORDER, bd=0)
            card_outer.place(relx=0.5, rely=0.5, anchor="center")
            card = tk.Frame(card_outer, bg=CARD_BG, bd=0)
            card.pack(padx=1, pady=1)

            # Accent bar
            tk.Frame(card, bg="#4a7bff", height=3).pack(fill="x")

            # Card content
            pad = tk.Frame(card, bg=CARD_BG)
            pad.pack(padx=28, pady=(22, 22))

            # Badge icon
            try:
                _lock_img = getattr(self, "_lock_icon", None)
                if _lock_img is None:
                    self._ensure_title_icons()
                    _lock_img = getattr(self, "_lock_icon", None)
                if _lock_img is not None:
                    tk.Label(pad, image=_lock_img, bg=CARD_BG, bd=0).pack()
                    overlay._lock_img = _lock_img
                else:
                    tk.Label(pad, text="⬢", font=("Segoe UI", 38), bg=CARD_BG, fg="#4a7bff").pack()
            except Exception:
                tk.Label(pad, text="⬢", font=("Segoe UI", 38), bg=CARD_BG, fg="#4a7bff").pack()

            # Subtle glow dot under badge
            try:
                tk.Label(pad, text="━", font=("Segoe UI", 7), bg=CARD_BG, fg="#2b3658").pack(pady=(2, 0))
            except Exception:
                pass

            tk.Label(pad, text=self.i18n.t("shift.lock_title"), font=("Segoe UI", 15, "bold"), bg=CARD_BG, fg="white").pack(pady=(10, 4))
            # Divider
            tk.Frame(pad, bg=CARD_BORDER, height=1).pack(fill="x", pady=(2, 10))
            tk.Label(pad, text=self.i18n.t("shift.lock_hint"), font=("Segoe UI", 10), bg=CARD_BG, fg="#c2cde0", wraplength=380, justify="center").pack()
            tk.Label(pad, text=self.i18n.t("shift.lock_hint2"), font=("Segoe UI", 9), bg=CARD_BG, fg="#7f8cb0", wraplength=380, justify="center").pack(pady=(8, 0))

            # Live countdown — pill badge
            if self._lock_countdown_var is None:
                self._lock_countdown_var = tk.StringVar(value="")
            # pill frame
            self._lock_countdown_frame = tk.Frame(pad, bg="#23304d", bd=0, highlightthickness=0)
            self._lock_countdown_label = tk.Label(self._lock_countdown_frame, textvariable=self._lock_countdown_var, font=("Consolas", 9, "bold"), bg="#23304d", fg="#8ab4ff", padx=10, pady=2)
            self._lock_countdown_label.pack()
            try:
                st = self._mobile_service.get_status() if self._mobile_service else {}
                rem = int(st.get("remaining_seconds", 0))
                if rem > 0:
                    m, s = divmod(max(0, rem), 60)
                    self._lock_countdown_var.set("⏱  " + self.i18n.t("shift.mobile_locked_hint", time=f"{m:02d}:{s:02d}"))
                    self._lock_countdown_frame.pack(pady=(10, 0))
                else:
                    self._lock_countdown_var.set("")
            except Exception:
                self._lock_countdown_var.set("")

            btn_holder = tk.Frame(pad, bg=CARD_BG)
            btn_holder.pack(pady=(18, 0))
            try:
                ttk.Button(btn_holder, text=self.i18n.t("shift.mobile_unlock"), bootstyle=DANGER, command=self._on_mobile_unlock_from_pc).pack()
            except Exception:
                tk.Button(btn_holder, text="Unlock", bg="#c62828", fg="white", relief="flat", padx=18, pady=6, command=self._on_mobile_unlock_from_pc).pack()

            self._lock_overlay = overlay
            for seq in ("<Button-1>", "<Button-2>", "<Button-3>", "<Key>", "<MouseWheel>"):
                try: overlay.bind(seq, lambda e: "break")
                except Exception: pass
        except Exception:
            pass

    def _hide_lock_overlay(self) -> None:
        if self._lock_overlay is not None:
            try:
                self._lock_overlay.place_forget()
                self._lock_overlay.destroy()
            except Exception:
                pass
            self._lock_overlay = None
        # clear countdown refs so next show recreates clean
        try:
            self._lock_countdown_label = None
            if hasattr(self, "_lock_countdown_frame"):
                self._lock_countdown_frame = None
        except Exception:
            pass

    def _disable_shift_controls(self, disabled: bool) -> None:
        state = "disabled" if disabled else "normal"
        # Use tk state for ttk widgets where possible
        for attr in ("_assign_btn", "_end_btn", "refresh_btn", "history_btn"):
            w = getattr(self, attr, None)
            if w is not None:
                try: w.configure(state=state)
                except Exception: pass
        for attr in ("employee_combo", "type_combo", "location_combo", "dur_spin", "_end_member_combo", "_end_type_combo"):
            w = getattr(self, attr, None)
            if w is not None:
                try: w.configure(state=state if attr != "dur_spin" else state)
                except Exception: pass
        # Tree: disable selection when locked
        try:
            if disabled:
                self.tree.configure(selectmode="none")
                self.tree.unbind("<Double-1>"); self.tree.unbind("<Return>")
            else:
                self.tree.configure(selectmode="browse")
                self.tree.bind("<Double-1>", self._on_delete)
                self.tree.bind("<Return>", self._on_delete)
        except Exception:
            pass

    # -- Polling (real-time UI update via short-polling on shared DB state)
    def _start_mobile_poll(self) -> None:
        self._stop_mobile_poll()
        self._mobile_poll_id = self.parent.after(2000, self._poll_mobile_status)

    def _stop_mobile_poll(self) -> None:
        if self._mobile_poll_id is not None:
            try: self.parent.after_cancel(self._mobile_poll_id)
            except Exception: pass
            self._mobile_poll_id = None

    def _poll_mobile_status(self) -> None:
        self._mobile_poll_id = None
        if self._mobile_service is None:
            return
        try:
            locked = self._mobile_service.is_locked()
            if locked != self._mobile_locked:
                self._set_locked(locked)
                if locked:
                    st = self._mobile_service.get_status()
                    rem = st.get("remaining_seconds", 0)
                    m, s = divmod(max(0, int(rem)), 60)
                    try:
                        hint = self.i18n.t("shift.mobile_locked_hint", time=f"{m:02d}:{s:02d}")
                        self._mobile_status_var.set(hint)
                        if getattr(self, "_lock_countdown_var", None) is not None:
                            self._lock_countdown_var.set("⏱  " + hint)
                    except Exception: pass
                else:
                    # Auto-unlocked (timeout/heartbeat missed)
                    show_notification("warning", title=self.i18n.t("title.shift"), message=self.i18n.t("shift.mobile_auto_unlocked"))
                    self._refresh_active()
                    self.on_change()
                    return  # don't reschedule — now unlocked
            elif locked:
                # Update countdown hints (title + card)
                try:
                    st = self._mobile_service.get_status()
                    rem = st.get("remaining_seconds", 0)
                    m, s = divmod(max(0, int(rem)), 60)
                    hint = self.i18n.t("shift.mobile_locked_hint", time=f"{m:02d}:{s:02d}")
                    self._mobile_status_var.set(hint)
                    if getattr(self, "_lock_countdown_var", None) is not None:
                        self._lock_countdown_var.set("⏱  " + hint)
                        # ensure pill is visible
                        if getattr(self, "_lock_countdown_frame", None) is not None:
                            try:
                                if not self._lock_countdown_frame.winfo_ismapped():
                                    self._lock_countdown_frame.pack(pady=(10, 0))
                            except Exception:
                                pass
                except Exception:
                    pass
        except Exception:
            pass
        # Reschedule only while locked; also keep polling when unlocked to catch
        # an external lock (e.g. mobile opened from another path) — lightweight.
        delay = 2000 if self._mobile_locked else 3000
        try:
            self._mobile_poll_id = self.parent.after(delay, self._poll_mobile_status)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Completed shifts history dialog
# ---------------------------------------------------------------------------
class CompletedShiftsDialog(tk.Toplevel):
    COLUMNS = ("employee", "location", "type", "duration", "start", "end")
    def __init__(self, parent, shift_service: ShiftService, i18n: I18n):
        super().__init__(parent)
        self.parent = parent
        self.shift_service = shift_service
        self.i18n = i18n
        self.transient(parent)
        self.grab_set()
        self.title(i18n.t("dialog.history_title"))
        self.geometry("720x420")
        self.bind("<Map>", self._on_first_map)
        self._build()
    def _on_first_map(self, _event=None) -> None:
        self.unbind("<Map>")
        self._apply_center()
    def _apply_center(self) -> None:
        try:
            self.update_idletasks()
            wh = self.geometry().split("+")[0].split("-")[0]
            dw, dh = (int(p) for p in wh.split("x")) if "x" in wh else (720, 420)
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
        ttk.Label(container, text=self.i18n.t("dialog.history_title"), font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(0, 10))
        tree_frame = ttk.Frame(container)
        tree_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tree_frame, columns=self.COLUMNS, show="headings", selectmode="browse", height=12)
        for col in self.COLUMNS:
            key = f"history.col_{col}"
            self.tree.heading(col, text=self.i18n.t(key))
            self.tree.column(col, width=110, anchor="center")
            if col == "employee":
                self.tree.column(col, width=150, anchor="w")
        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        ttk.Button(container, text=self.i18n.t("btn.close"), bootstyle=SECONDARY, command=self.destroy).pack(anchor="e", pady=(10, 0))
        self._populate()
    def _populate(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        shifts = self.shift_service.get_completed_shifts()
        for shift in shifts:
            loc = shift.location if shift.location else "-"
            start = shift.start_time[11:16]
            end = shift.end_time[11:16]
            sid = shift.id
            self.tree.insert("", "end", iid=str(sid), values=(shift.employee_name, loc, shift.shift_type, f"{shift.duration_minutes}m", start, end))

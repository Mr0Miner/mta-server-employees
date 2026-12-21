import json
import os
import time
import tkinter as tk
from typing import Callable, List, Optional

import ttkbootstrap as ttk
from ttkbootstrap.constants import DANGER, INFO, PRIMARY, SECONDARY, SUCCESS

from core.i18n import I18n
from core.paths import data_path
from ui.auto_paste import auto_paste_to_target, is_windows
from ui.dialog import center_on_parent
from ui.notification import show_notification
from ui.widgets import label_frame


# Anchored next to the app/exe so saved messages are found regardless of CWD.
MESSAGES_FILE = data_path("messages.json")


class MessagesTab:
    """Tab for managing predefined messages that can be inserted into chat/input fields.

    Matches Shift tab functionality: auto-paste to target window, clipboard copy,
    double-click editing, recently used panel, and insertion tracking.
    """

    def __init__(
        self,
        parent,
        i18n: I18n,
        on_change: Callable[[], None],
        *,
        settings=None,
        root=None,
    ):
        self.parent = parent
        self.i18n = i18n
        self.on_change = on_change
        self.settings = settings
        self.root = root

        self.messages: List[dict] = []  # each dict: {'id', 'name', 'content', 'insert_count', 'last_used'}
        self._selected_id: Optional[int] = None
        self._next_id = 1
        self._recent_messages: List[dict] = []  # last 5 inserted messages
        self._auto_paste_var: Optional[tk.BooleanVar] = None
        self._build()
        self._load_messages()

    def _build(self) -> None:
        for widget in self.parent.winfo_children():
            widget.destroy()

        container = ttk.Frame(self.parent, padding=15)
        container.pack(fill="both", expand=True)

        # Title
        ttk.Label(
            container,
            text=self.i18n.t("messages.title"),
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w", pady=(0, 10))

        # Toolbar
        toolbar = ttk.Frame(container)
        toolbar.pack(fill="x", pady=(0, 8))
        self.btn_add = ttk.Button(
            toolbar,
            text=self.i18n.t("messages.add"),
            bootstyle=PRIMARY,
            command=self._add_message,
        )
        self.btn_add.pack(side="left", padx=(0, 8))
        self.btn_edit = ttk.Button(
            toolbar,
            text=self.i18n.t("messages.edit"),
            bootstyle=SECONDARY,
            command=self._edit_message,
            state="disabled",
        )
        self.btn_edit.pack(side="left", padx=(0, 8))
        self.btn_delete = ttk.Button(
            toolbar,
            text=self.i18n.t("messages.delete"),
            bootstyle=DANGER,
            command=self._delete_message,
            state="disabled",
        )
        self.btn_delete.pack(side="left")

        # Messages list
        list_frame, list_body = label_frame(container, self.i18n.t("messages.title"), pad=8)
        list_frame.pack(fill="both", expand=True, pady=(0, 8))

        self.tree = ttk.Treeview(
            list_body,
            columns=("name", "content"),
            show="headings",
            selectmode="browse",
            height=10,
        )
        self.tree.heading("name", text=self.i18n.t("messages.name"))
        self.tree.heading("content", text=self.i18n.t("messages.content"))
        self.tree.column("name", width=180, anchor="w", stretch=True)
        self.tree.column("content", width=500, anchor="w", stretch=True)
        self.tree.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", lambda _e: self._edit_message())

        scroll = ttk.Scrollbar(list_body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")

        # Output field (read-only) showing selected message content
        output_frame, output_body = label_frame(container, self.i18n.t("messages.content"), pad=8)
        output_frame.pack(fill="x", pady=(0, 8))
        self.output_var = tk.StringVar()
        self.output_entry = ttk.Entry(
            output_body,
            textvariable=self.output_var,
            state="readonly",
            font=("Consolas", 10),
        )
        self.output_entry.pack(fill="x")

        # Bottom buttons
        bottom = ttk.Frame(container)
        bottom.pack(fill="x", pady=(8, 0))
        self.btn_insert = ttk.Button(
            bottom,
            text=self.i18n.t("messages.insert"),
            bootstyle=SUCCESS,
            command=self._insert_message,
            state="disabled",
        )
        self.btn_insert.pack(side="left")
        self.btn_clear = ttk.Button(
            bottom,
            text=self.i18n.t("btn.clear_form"),
            bootstyle=SECONDARY,
            command=self._clear_form,
        )
        self.btn_clear.pack(side="left", padx=(8, 0))

        # Auto-paste toggle (shared setting with the Shift tab)
        if is_windows():
            self._build_auto_paste_toggle(container)

        # Recently Used panel
        self._build_recently_used(container)

    def _build_auto_paste_toggle(self, container: ttk.Frame) -> None:
        """Add the auto-paste toggle, mirroring the Shift tab."""
        enabled = bool(self.settings.auto_paste_enabled) if self.settings else False
        self._auto_paste_var = tk.BooleanVar(value=enabled)
        toggle_frame = ttk.Frame(container)
        toggle_frame.pack(fill="x", pady=(0, 4))
        ttk.Checkbutton(
            toggle_frame,
            text=self.i18n.t("messages.auto_paste_label"),
            variable=self._auto_paste_var,
            bootstyle="round-toggle",
            command=self._on_auto_paste_toggle,
        ).pack(anchor="w")
        ttk.Label(
            toggle_frame,
            text=self.i18n.t("messages.auto_paste_hint"),
            bootstyle=SECONDARY,
            wraplength=520,
            font=("Segoe UI", 8),
        ).pack(anchor="w")

    def _on_auto_paste_toggle(self) -> None:
        if self.settings is None or self._auto_paste_var is None:
            return
        self.settings.auto_paste_enabled = bool(self._auto_paste_var.get())

    def _build_recently_used(self, container: ttk.Frame) -> None:
        """Build the recently used messages panel."""
        recent_frame, recent_body = label_frame(
            container, self.i18n.t("messages.recently_used"), pad=8
        )
        recent_frame.pack(fill="x", pady=(8, 0))

        # Create a small frame for the recent message buttons
        self.recent_container = ttk.Frame(recent_body)
        self.recent_container.pack(fill="x")
        self._refresh_recent_panel()

    def _refresh_recent_panel(self) -> None:
        """Refresh the recently used message buttons."""
        for widget in self.recent_container.winfo_children():
            widget.destroy()

        if not self._recent_messages:
            ttk.Label(
                self.recent_container,
                text=self.i18n.t("messages.no_recent"),
                bootstyle=SECONDARY,
                font=("Segoe UI", 9),
            ).pack(side="left")
            return

        for msg in self._recent_messages:
            btn = ttk.Button(
                self.recent_container,
                text=f"[{self.i18n.t('messages.insert')}] {msg['name']}",
                bootstyle="outline-secondary",
                command=lambda m=msg: self._insert_recent_message(m),
            )
            btn.pack(side="left", padx=(0, 6), pady=2)

    def _insert_recent_message(self, msg: dict) -> None:
        """Insert a recently used message."""
        self.output_var.set(msg['content'])
        copied = self._copy_to_clipboard(msg['content'])
        self._maybe_auto_paste(msg['content'])
        self._record_insertion(msg['id'])
        notice = self.i18n.t("messages.inserted")
        if copied:
            notice += "\n" + self.i18n.t("messages.copied")
        show_notification("success", title=self.i18n.t("title.messages"), message=notice)

    def _load_messages(self) -> None:
        """Load messages from the JSON file."""
        if os.path.isfile(MESSAGES_FILE):
            try:
                with open(MESSAGES_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    self.messages = data
                    if self.messages:
                        self._next_id = max(m['id'] for m in self.messages) + 1
            except (OSError, json.JSONDecodeError) as e:
                print(f"WARNING: Failed to load messages from {MESSAGES_FILE}: {e}")
                self.messages = []
        else:
            self.messages = []

        # Ensure all messages have the new fields
        for msg in self.messages:
            msg.setdefault('insert_count', 0)
            msg.setdefault('last_used', 0)

        self._load_recent_messages()
        self._refresh_tree()

    def _load_recent_messages(self) -> None:
        """Load the 5 most recently used messages."""
        sorted_msgs = sorted(
            [m for m in self.messages if m.get('last_used', 0) > 0],
            key=lambda m: m['last_used'],
            reverse=True
        )
        self._recent_messages = sorted_msgs[:5]

    def _save_messages(self) -> None:
        """Save messages to the JSON file."""
        try:
            with open(MESSAGES_FILE, "w", encoding="utf-8") as f:
                json.dump(self.messages, f, indent=2, ensure_ascii=False)
        except OSError:
            pass

    def _refresh_tree(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        for msg in self.messages:
            self.tree.insert(
                "",
                "end",
                iid=str(msg['id']),
                values=(msg['name'], msg['content']),
            )

    def _on_select(self, _event=None) -> None:
        selection = self.tree.selection()
        if selection:
            try:
                msg_id = int(selection[0])
                self._selected_id = msg_id
                msg = next((m for m in self.messages if m['id'] == msg_id), None)
                if msg:
                    self.output_var.set(msg['content'])
                self._set_button_states(True)
            except ValueError:
                self._selected_id = None
                self.output_var.set("")
                self._set_button_states(False)
        else:
            self._selected_id = None
            self.output_var.set("")
            self._set_button_states(False)

    def _set_button_states(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.btn_edit.configure(state=state)
        self.btn_delete.configure(state=state)
        self.btn_insert.configure(state=state)

    def _clear_form(self) -> None:
        self._selected_id = None
        self.tree.selection_remove(self.tree.selection())
        self.output_var.set("")
        self._set_button_states(False)

    def _add_message(self) -> None:
        self._open_message_dialog(is_edit=False)

    def _edit_message(self) -> None:
        if self._selected_id is not None:
            self._open_message_dialog(is_edit=True)

    def _delete_message(self) -> None:
        if self._selected_id is None:
            return
        msg = next((m for m in self.messages if m['id'] == self._selected_id), None)
        if not msg:
            return
        if not self._confirm_delete(msg['name']):
            return
        self.messages = [m for m in self.messages if m['id'] != self._selected_id]
        self._save_messages()
        self._load_recent_messages()
        self._refresh_tree()
        self._refresh_recent_panel()
        self._clear_form()
        show_notification("success", title=self.i18n.t("title.success"), message=self.i18n.t("messages.deleted"))
        self.on_change()

    def _confirm_delete(self, name: str) -> bool:
        dlg = tk.Toplevel(self.parent)
        dlg.title(self.i18n.t("messages.delete"))
        dlg.geometry("350x120")
        dlg.resizable(False, False)
        dlg.transient(self.parent)
        dlg.grab_set()
        center_on_parent(dlg, self.parent, default=(350, 120))
        try: dlg.attributes("-toolwindow", True)
        except tk.TclError: pass

        ttk.Label(
            dlg,
            text=self.i18n.t("messages.confirm_delete", name=name),
            wraplength=320
        ).pack(padx=16, pady=16)
        btn_row = ttk.Frame(dlg)
        btn_row.pack(pady=(0, 16))
        result = {"ok": False}
        def _yes():
            result["ok"] = True
            dlg.destroy()
        def _no():
            dlg.destroy()
        ttk.Button(btn_row, text=self.i18n.t("confirm.yes"), width=10, command=_yes).pack(side="left", padx=8)
        ttk.Button(btn_row, text=self.i18n.t("confirm.no"), width=10, command=_no).pack(side="left")
        dlg.bind("<Escape>", lambda _e: _no())
        dlg.wait_window()
        return result["ok"]

    def _open_message_dialog(self, is_edit: bool = False) -> None:
        dlg = tk.Toplevel(self.parent)
        title = self.i18n.t("messages.edit") if is_edit else self.i18n.t("messages.add")
        dlg.title(title)
        dlg.geometry("480x400")
        dlg.resizable(False, False)
        dlg.transient(self.parent)
        dlg.grab_set()
        center_on_parent(dlg, self.parent)

        frm = ttk.Frame(dlg, padding=16)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text=self.i18n.t("messages.name")).pack(anchor="w")
        name_var = tk.StringVar()
        name_entry = ttk.Entry(frm, textvariable=name_var)
        name_entry.pack(fill="x", pady=(0, 4))
        ttk.Label(frm, text=self.i18n.t("messages.name_hint"), bootstyle=SECONDARY, font=("Segoe UI", 8)).pack(anchor="w", pady=(0, 8))

        ttk.Label(frm, text=self.i18n.t("messages.content")).pack(anchor="w")
        content_text = tk.Text(frm, height=6, wrap="word", font=("Segoe UI", 10))
        content_text.pack(fill="both", expand=True, pady=(0, 4))
        ttk.Label(frm, text=self.i18n.t("messages.content_hint"), bootstyle=SECONDARY, font=("Segoe UI", 8)).pack(anchor="w", pady=(0, 8))

        if is_edit and self._selected_id is not None:
            msg = next((m for m in self.messages if m['id'] == self._selected_id), None)
            if msg:
                name_var.set(msg['name'])
                content_text.insert("1.0", msg['content'])

        name_entry.focus_set()
        name_entry.selection_range(0, tk.END)

        result = {"name": None, "content": None}

        def _save():
            name = name_var.get().strip()
            content = content_text.get("1.0", "end-1c").strip()
            if not name:
                show_notification("error", title=self.i18n.t("title.validation"), message=self.i18n.t("messages.err_name"))
                return
            if not content:
                show_notification("error", title=self.i18n.t("title.validation"), message=self.i18n.t("messages.err_content"))
                return
            # Check for duplicate name (excluding current if editing)
            for m in self.messages:
                if m['name'] == name and (not is_edit or m['id'] != self._selected_id):
                    show_notification("error", title=self.i18n.t("title.validation"), message=self.i18n.t("messages.err_duplicate"))
                    return
            result["name"] = name
            result["content"] = content
            dlg.destroy()

        def _cancel():
            dlg.destroy()

        btn_row = ttk.Frame(frm)
        btn_row.pack(fill="x", pady=(10, 0))
        ttk.Button(btn_row, text=self.i18n.t("messages.save"), width=10, command=_save).pack(side="right", padx=(6, 0))
        ttk.Button(btn_row, text=self.i18n.t("messages.cancel"), width=10, command=_cancel).pack(side="right")

        dlg.bind("<Return>", lambda _e: _save())
        dlg.bind("<Escape>", lambda _e: _cancel())
        dlg.wait_window()

        if result["name"] is not None:
            if is_edit and self._selected_id is not None:
                for m in self.messages:
                    if m['id'] == self._selected_id:
                        m['name'] = result["name"]
                        m['content'] = result["content"]
                        break
            else:
                new_msg = {
                    'id': self._next_id,
                    'name': result["name"],
                    'content': result["content"],
                    'insert_count': 0,
                    'last_used': 0,
                }
                self._next_id += 1
                self.messages.append(new_msg)
            self._save_messages()
            self._load_recent_messages()
            self._refresh_tree()
            self._refresh_recent_panel()
            self._clear_form()
            show_notification("success", title=self.i18n.t("title.success"), message=self.i18n.t("messages.saved"))
            self.on_change()

    def _insert_message(self) -> None:
        """Insert the selected message content - copy to clipboard and auto-paste if enabled."""
        if self._selected_id is None:
            return
        msg = next((m for m in self.messages if m['id'] == self._selected_id), None)
        if not msg:
            return
        content = msg['content']
        self.output_var.set(content)
        # Copy to clipboard
        copied = self._copy_to_clipboard(content)
        # Try to auto-paste if enabled in settings
        self._maybe_auto_paste(content)
        # Record insertion
        self._record_insertion(msg['id'])
        notice = self.i18n.t("messages.inserted")
        if copied:
            notice += "\n" + self.i18n.t("messages.copied")
        show_notification("success", title=self.i18n.t("title.messages"), message=notice)

    def _record_insertion(self, msg_id: int) -> None:
        """Record that a message was inserted (for recently used tracking)."""
        for msg in self.messages:
            if msg['id'] == msg_id:
                msg['insert_count'] = msg.get('insert_count', 0) + 1
                msg['last_used'] = time.time()
                break
        self._save_messages()
        self._load_recent_messages()
        self._refresh_recent_panel()

    def _copy_to_clipboard(self, text: str) -> bool:
        try:
            root = self.parent.winfo_toplevel()
            root.clipboard_clear()
            root.clipboard_append(text)
            root.update()
            return True
        except Exception as e:
            print(f"WARNING: Clipboard copy failed: {e}")
            return False

    def _maybe_auto_paste(self, output: str) -> None:
        """Auto-paste the message into the target window (same as Shift tab)."""
        if self.settings is None:
            return
        if not self.settings.auto_paste_enabled:
            return
        target = self.settings.target_window.strip()
        if not target:
            show_notification(
                "warning",
                title=self.i18n.t("title.messages"),
                message=self.i18n.t("messages.auto_paste_no_target"),
            )
            return
        root = self.root if self.root is not None else self.parent.winfo_toplevel()

        def on_done(ok: bool, message: str) -> None:
            def _update() -> None:
                if ok:
                    show_notification(
                        "info",
                        title=self.i18n.t("title.messages"),
                        message=self.i18n.t("messages.auto_paste_success"),
                        timeout=3000,
                    )
                else:
                    show_notification(
                        "error",
                        title=self.i18n.t("title.messages"),
                        message=self.i18n.t("messages.auto_paste_error", error=message),
                    )
            if root is not None:
                root.after(0, _update)
            else:
                _update()

        auto_paste_to_target(target, output, on_done=on_done)

    def apply_language(self) -> None:
        current_lang = self.i18n.language
        self._build()
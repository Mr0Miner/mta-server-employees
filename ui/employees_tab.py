import threading
import tkinter as tk
from typing import Callable, List, Optional

import ttkbootstrap as ttk
from ttkbootstrap.constants import DANGER, PRIMARY, SECONDARY, WARNING

from core.database import DatabaseError
from services.employee_service import EmployeeService, ValidationError
from core.i18n import I18n
from core.models import Employee
from ui.add_employee_dialog import AddEmployeeDialog
from ui.notification import ask_confirm, show_notification
from ui.rank_progress_dialog import RankProgressDialog
from ui.widgets import EditEmployeeDialog, label_frame

class EmployeesTab:
    COLUMNS = ("id", "name", "referral", "job_role", "join_date")
    COL_KEYS = {
        "id": "col.id",
        "name": "col.name",
        "referral": "col.referral",
        "job_role": "col.job_role",
        "join_date": "col.join_date",
    }
    DETAIL_KEYS = ["col.id", "col.name", "col.referral", "col.job_role", "col.join_date"]

    def __init__(
        self,
        parent,
        service: EmployeeService,
        i18n: I18n,
        on_change: Callable[[], None],
    ):
        self.parent = parent
        self.service = service
        self.i18n = i18n
        self.on_change = on_change
        self.employees: List[Employee] = []
        self.sort_column = "name"
        self.sort_ascending = True
        self.search_var = tk.StringVar()
        self.detail_vars = {}
        self.detail_labels = []
        self._build()

    def _build(self) -> None:
        for widget in self.parent.winfo_children():
            widget.destroy()

        container = ttk.Frame(self.parent, padding=15)
        container.pack(fill="both", expand=True)

        toolbar = ttk.Frame(container)
        toolbar.pack(fill="x", pady=(0, 10))

        self.search_label = ttk.Label(toolbar, text=self.i18n.t("label.search"))
        self.search_label.pack(side="left")
        self._search_after_id: str | None = None
        def _on_search_change(*_a):
            if self._search_after_id is not None:
                try: self.parent.after_cancel(self._search_after_id)
                except Exception: pass
            self._search_after_id = self.parent.after(220, self.refresh_list)
        self.search_var.trace_add("write", _on_search_change)
        ttk.Entry(toolbar, textvariable=self.search_var, width=30).pack(side="left", padx=(8, 15))

        self.add_btn = ttk.Button(
            toolbar,
            text=self.i18n.t("btn.add_employee"),
            bootstyle=PRIMARY,
            command=self._show_add_dialog,
        )
        self.add_btn.pack(side="right", padx=(8, 0))
        self.auto_sync_btn = ttk.Button(
            toolbar,
            text=self.i18n.t("btn.auto_sync"),
            bootstyle=WARNING,
            command=self._on_auto_sync,
        )
        self.auto_sync_btn.pack(side="right", padx=(8, 0))
        self.refresh_btn = ttk.Button(
            toolbar, text=self.i18n.t("btn.refresh"), bootstyle=SECONDARY, command=self.refresh_list
        )
        self.refresh_btn.pack(side="right")

        paned = ttk.Panedwindow(container, orient="horizontal")
        paned.pack(fill="both", expand=True)

        self.list_frame, list_body = label_frame(paned, self.i18n.t("label.employee_list"), pad=8)
        paned.add(self.list_frame, weight=3)

        self.tree = ttk.Treeview(
            list_body,
            columns=self.COLUMNS,
            show="headings",
            selectmode="browse",
        )
        for col in self.COLUMNS:
            self.tree.heading(
                col,
                text=self.i18n.t(self.COL_KEYS[col]),
                command=lambda c=col: self._sort_by(c),
            )
            width = 80 if col == "id" else 140
            self.tree.column(col, width=width, anchor="center" if col == "id" else "w")

        scroll = ttk.Scrollbar(list_body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-3>", self._on_right_click)

        self._build_context_menu()

        self.detail_frame, detail_body = label_frame(
            paned, self.i18n.t("label.employee_details"), pad=12
        )
        paned.add(self.detail_frame, weight=1)

        keys = ["id", "name", "referral", "job_role", "join_date"]
        self.detail_vars = {key: tk.StringVar(value="-") for key in keys}
        self.detail_labels = []
        for row, key in enumerate(keys):
            label = ttk.Label(detail_body, text=f"{self.i18n.t(self.DETAIL_KEYS[row])}:")
            label.grid(row=row, column=0, sticky="w", pady=4)
            self.detail_labels.append(label)
            ttk.Label(detail_body, textvariable=self.detail_vars[key]).grid(
                row=row, column=1, sticky="w", padx=(10, 0), pady=4
            )

        btn_frame = ttk.Frame(detail_body)
        btn_frame.grid(row=len(keys), column=0, columnspan=2, sticky="ew", pady=(15, 0))
        self.edit_btn = ttk.Button(
            btn_frame, text=self.i18n.t("btn.edit"), bootstyle=PRIMARY, command=self._edit
        )
        self.edit_btn.pack(fill="x", pady=2)
        self.delete_btn = ttk.Button(
            btn_frame, text=self.i18n.t("btn.delete"), bootstyle=DANGER, command=self._delete
        )
        self.delete_btn.pack(fill="x", pady=2)
        self.kick_btn = ttk.Button(
            btn_frame, text=self.i18n.t("btn.kick"), bootstyle=WARNING, command=self._kick
        )
        self.kick_btn.pack(fill="x", pady=2)

        self.refresh_list()

    def _build_context_menu(self) -> None:
        self.context_menu = tk.Menu(self.tree, tearoff=0)
        self.context_menu.add_command(
            label=self.i18n.t("menu.rank_progress"), command=self._show_rank_progress
        )
        self.context_menu.add_separator()
        self.context_menu.add_command(label=self.i18n.t("menu.edit_employee"), command=self._edit)
        self.context_menu.add_command(
            label=self.i18n.t("menu.delete_employee"), command=self._delete
        )
        self.context_menu.add_command(
            label=self.i18n.t("btn.kick"), command=self._kick
        )
        self.context_menu.add_command(
            label=self.i18n.t("menu.view_details"), command=self._focus_details
        )

    def apply_language(self) -> None:
        search = self.search_var.get()
        sort_column = self.sort_column
        sort_ascending = self.sort_ascending
        selection = self.tree.selection() if hasattr(self, "tree") else ()
        self._build()
        self.search_var.set(search)
        self.sort_column = sort_column
        self.sort_ascending = sort_ascending
        self.refresh_list()
        if selection:
            item = selection[0]
            if self.tree.exists(item):
                self.tree.selection_set(item)
                self._on_select()

    def _sort_by(self, column: str) -> None:
        if self.sort_column == column:
            self.sort_ascending = not self.sort_ascending
        else:
            self.sort_column = column
            self.sort_ascending = True
        self.refresh_list()

    def _load_employees(self) -> List[Employee]:
        employees = self.service.search_employees(self.search_var.get())
        return self.service.sort_employees(employees, self.sort_column, self.sort_ascending)

    def refresh_list(self) -> None:
        self.employees = self._load_employees()
        for item in self.tree.get_children():
            self.tree.delete(item)

        for emp in self.employees:
            job_text = f"{emp.job_role} - {self.i18n.job_label(emp.job_role)}"
            self.tree.insert(
                "",
                "end",
                iid=str(emp.id),
                values=(emp.id, emp.name, emp.referral, job_text, emp.join_date),
            )
        self._clear_details()

    def _clear_details(self) -> None:
        for var in self.detail_vars.values():
            var.set("-")

    def _get_selected_employee(self) -> Optional[Employee]:
        selection = self.tree.selection()
        if not selection:
            return None
        return self.service.get_employee_by_id(int(selection[0]))

    def _on_select(self, _event=None) -> None:
        employee = self._get_selected_employee()
        if not employee:
            self._clear_details()
            return
        self.detail_vars["id"].set(str(employee.id))
        self.detail_vars["name"].set(employee.name)
        self.detail_vars["referral"].set(employee.referral)
        self.detail_vars["job_role"].set(
            f"{employee.job_role} - {self.i18n.job_label(employee.job_role)}"
        )
        self.detail_vars["join_date"].set(employee.join_date)

    def _on_right_click(self, event) -> None:
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return
        self.tree.selection_set(row_id)
        self.tree.focus(row_id)
        self._on_select()
        try:
            self.context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.context_menu.grab_release()

    def _show_add_dialog(self) -> None:
        AddEmployeeDialog(self.parent, self.service, self.i18n, self.on_change)

    def _focus_details(self) -> None:
        if self._get_selected_employee():
            self._on_select()

    def _show_rank_progress(self) -> None:
        employee = self._get_selected_employee()
        if not employee:
            show_notification(
                "warning",
                title=self.i18n.t("title.rank_progress"),
                message=self.i18n.t("msg.select_employee"),
            )
            return
        RankProgressDialog(self.parent, employee, self.i18n)

    def _edit(self) -> None:
        employee = self._get_selected_employee()
        if not employee:
            show_notification(
                "warning",
                title=self.i18n.t("title.edit_employee"),
                message=self.i18n.t("msg.select_edit"),
            )
            return

        def after_save() -> None:
            self.refresh_list()
            self.on_change()

        EditEmployeeDialog(self.parent, self.service, self.i18n, employee, after_save)

    def _kick(self) -> None:
        employee = self._get_selected_employee()
        if not employee:
            show_notification(
                "warning",
                title=self.i18n.t("btn.kick"),
                message=self.i18n.t("msg.select_employee"),
            )
            return
        if int(employee.job_role) >= 7:
            show_notification(
                "error",
                title=self.i18n.t("btn.kick"),
                message=self.i18n.t("kick.err_rank_protected", rank=employee.job_role),
            )
            return
        from ui.kick_dialog import KickFormDialog
        KickFormDialog(self.parent, employee, self.i18n, self.service)

    def _delete(self) -> None:
        employee = self._get_selected_employee()
        if not employee:
            show_notification(
                "warning",
                title=self.i18n.t("title.delete_employee"),
                message=self.i18n.t("msg.select_delete"),
            )
            return

        if not ask_confirm(
            self.parent,
            self.i18n.t("title.confirm_delete"),
            self.i18n.t("msg.confirm_delete", name=employee.name),
        ):
            return

        try:
            self.service.delete_employee(employee.id)
            show_notification(
                "success",
                title=self.i18n.t("title.deleted"),
                message=self.i18n.t("msg.deleted", name=employee.name),
            )
            self.refresh_list()
            self.on_change()
        except ValidationError as exc:
            show_notification(
                "error",
                title=self.i18n.t("title.delete_failed"),
                message=str(exc),
            )
        except DatabaseError as exc:
            show_notification(
                "error",
                title=self.i18n.t("title.delete_failed"),
                message=self.i18n.translate_error(str(exc)),
            )

    # ------------------------------------------------------------------
    # Auto-Sync Members  (browser automation → two-way DB sync)
    # ------------------------------------------------------------------

    def _ensure_browser_component(self) -> bool:
        """Make sure a drivable browser exists, downloading it if needed.

        Returns False when the user declines or the download fails, so the sync
        is skipped rather than crashing on a missing driver.  System Chrome and
        Edge satisfy this without any download at all.
        """
        try:
            from updates import content_packages
        except Exception:
            return True  # component system unavailable — let Auto-Sync try

        if content_packages.playwright_available():
            content_packages.activate_playwright_path()
            return True

        try:
            from ui.update_dialog import ensure_package_installed

            return ensure_package_installed(self.parent, self.i18n, "playwright")
        except Exception as exc:
            show_notification(
                "error", title=self.i18n.t("content.title"), message=str(exc)
            )
            return False

    def _on_auto_sync(self) -> None:
        """Entry point for the 'Auto-Sync' toolbar button.

        Uses the internal persistent browser (``browser_data/auto_sync``).
        No browser-choice dialog — user logs in once, session is saved forever.
        Closing the browser window cancels the whole sync.
        """
        from ui.auto_sync_dialogs import DatabaseChoiceDialog, SyncProgressDialog

        # The core build ships without Playwright (its bundled node.exe alone is
        # ~89 MB).  Offer it as a one-time download before the first sync.
        if not self._ensure_browser_component():
            return

        # 1) Open a user-friendly progress dialog (stepper + status cards)
        #    via the internal browser.  No BrowserChoiceDialog anymore.
        progress = SyncProgressDialog(self.parent, self.i18n)
        progress.set_status(self.i18n.t("autosync.status_browser"))
        progress.set_detail(self.i18n.t("autosync.status_browser_detail"))
        progress.set_icon("⏳")
        progress.set_phase("browser")

        # phase callbacks (drive stepper from worker thread)
        def _on_phase(phase: str):
            phase_map = {
                "browser": (self.i18n.t("autosync.status_browser"), self.i18n.t("autosync.status_browser_detail"), "🌐"),
                "login": (self.i18n.t("autosync.status_login"), self.i18n.t("autosync.status_login_detail"), "🔑"),
                "fetch": (self.i18n.t("autosync.status_fetch"), self.i18n.t("autosync.status_fetch_detail"), "📥"),
                "sync": (self.i18n.t("autosync.status_syncing"), "", "🔄"),
            }
            if phase in phase_map:
                title, detail, icon = phase_map[phase]
                progress.set_phase(phase)
                progress.set_status(title)
                progress.set_detail(detail)
                progress.set_icon(icon)

        def _do_scrape():
            try:
                from services.auto_sync_service import AutoSyncCancelled, scrape_members

                scraped = scrape_members(on_log=progress.log, on_phase=_on_phase)
                # fetch done — keep phase as fetch until DB sync starts
                progress.set_phase("fetch")
            except Exception as exc:
                # Browser closed → CANCEL, not error
                try:
                    from services.auto_sync_service import AutoSyncCancelled as _ASC
                    is_cancel = isinstance(exc, _ASC)
                except Exception:
                    is_cancel = False
                # Fallback by name in case of stale import
                if not is_cancel and "AutoSyncCancelled" in type(exc).__name__:
                    is_cancel = True
                if is_cancel:
                    progress.log("[cancelled] Browser was closed — sync cancelled.")

                    def _cancel2():
                        show_notification(
                            "info",
                            title=self.i18n.t("autosync.cancelled"),
                            message=self.i18n.t("autosync.msg_cancelled"),
                        )
                        progress.set_status(self.i18n.t("autosync.status_cancelled"))
                        progress.set_detail("")
                        progress.set_icon("🚫")
                        progress.mark_cancelled()
                    try:
                        self.parent.after(0, _cancel2)
                    except tk.TclError:
                        pass
                    return

                err = str(exc)
                progress.log(f"[error] {err}")

                def _show_err():
                    progress.set_status(self.i18n.t("autosync.err_scrape_failed", error=err))
                    progress.set_detail("")
                    progress.set_icon("❌")
                    progress.mark_error(self.i18n.t("autosync.err_scrape_failed", error=err))
                    show_notification(
                        "error",
                        title=self.i18n.t("title.database"),
                        message=self.i18n.t("autosync.err_scrape_failed", error=err),
                    )
                try:
                    self.parent.after(0, _show_err)
                except tk.TclError:
                    pass
                return

            if not scraped:
                def _empty():
                    progress.set_status(self.i18n.t("autosync.msg_no_members"))
                    progress.set_detail("")
                    progress.set_icon("⚠️")
                    progress.mark_error(self.i18n.t("autosync.msg_no_members"))
                    show_notification(
                        "warning",
                        title=self.i18n.t("autosync.progress_title"),
                        message=self.i18n.t("autosync.msg_no_members"),
                    )
                try:
                    self.parent.after(0, _empty)
                except tk.TclError:
                    pass
                return

            # Fetch done — show count, then ask DB on main thread
            def _after_fetch():
                progress.set_status(self.i18n.t("autosync.status_done"))
                progress.set_detail(self.i18n.t("autosync.db_hint", count=len(scraped)))
                progress.set_icon("✅")
                # keep stepper on fetch until DB phase starts
                progress.set_phase("fetch")
            try:
                self.parent.after(0, _after_fetch)
            except tk.TclError:
                pass

            # 3) DB choice must run on the Tk main thread
            def _ask_db():
                # Hide progress behind the DB dialog, but keep it alive
                try:
                    progress.withdraw()
                except tk.TclError:
                    pass

                db_dlg = DatabaseChoiceDialog(self.parent, self.i18n, scraped_count=len(scraped))
                self.parent.wait_window(db_dlg)
                db_choice = db_dlg.result

                # Restore progress
                try:
                    progress.deiconify()
                    progress.lift()
                except tk.TclError:
                    pass

                if not db_choice:
                    progress.set_status(self.i18n.t("autosync.err_no_db"))
                    progress.set_detail("")
                    progress.set_icon("⚠️")
                    progress.mark_error(self.i18n.t("autosync.err_no_db"))
                    return

                progress.set_phase("sync")
                progress.set_status(self.i18n.t("autosync.status_syncing"))
                progress.set_detail("")
                progress.set_icon("🔄")
                threading.Thread(
                    target=lambda: self._do_sync(scraped, db_choice, progress),
                    daemon=True,
                ).start()

            try:
                self.parent.after(0, _ask_db)
            except tk.TclError:
                pass

        threading.Thread(target=_do_scrape, daemon=True).start()

    def _do_sync(self, scraped, db_choice: str, progress) -> None:
        """Run on a worker thread: perform the two-way DB sync."""
        # Resolve the target DB
        try:
            # Try to pass AppSettings so online config is honoured
            settings = None
            try:
                from core.app_settings import AppSettings
                settings = AppSettings()
            except Exception:
                pass

            # Local: reuse the tab's own DB connection (same SQLite file).
            # Online: delegate to auto_sync_service.get_target_database
            if (db_choice or "local").strip().lower() == "local":
                target_db = self.service.db  # reuse — thread-safety: SQLite is single-threaded
                # For safety, for local sync from a worker thread we open a
                # short-lived second connection instead of sharing the main one.
                from core.database import Database
                target_db = Database()
                close_after = True
            else:
                from services.auto_sync_service import get_target_database
                target_db = get_target_database(db_choice, settings=settings)
                close_after = True  # type: ignore

        except Exception as exc:
            err = str(exc)

            def _db_fail():
                progress.log(f"[error] {err}")
                progress.set_status(self.i18n.t("autosync.err_sync_failed", error=err))
                progress.set_detail("")
                progress.set_icon("❌")
                progress.mark_error(err)
                show_notification(
                    "error",
                    title=self.i18n.t("title.database"),
                    message=err,
                )
            try:
                self.parent.after(0, _db_fail)
            except tk.TclError:
                pass
            return

        # Optional: confirm bulk cleanup
        #
        # Deleting local employees because they were absent from a scrape is the
        # most destructive thing this flow can do, and an incomplete scrape is
        # indistinguishable from a genuine departure. Two guards:
        #   1. A partial read (far fewer rows than we already know about) is
        #      treated as a scrape failure — nothing is removed.
        #   2. If the confirmation dialog cannot be shown at all, default to NOT
        #      deleting rather than silently proceeding.
        try:
            existing_emps = target_db.get_all_employees()
            existing_refs = {str(getattr(e, "referral", "")).strip() for e in existing_emps}
            scraped_refs = {m.referral for m in scraped}
            to_remove = existing_refs - scraped_refs
            to_remove.discard("")

            known_count = len(existing_refs - {""})
            found_known = len(scraped_refs & (existing_refs - {""}))
            partial = bool(known_count >= 3 and found_known < known_count * 0.5)

            def _abort_sync(message_key: str, **fmt) -> None:
                err = self.i18n.t(message_key, **fmt)

                def _show_abort():
                    progress.set_status(err)
                    progress.set_detail("")
                    progress.set_icon("⚠️")
                    progress.mark_error(err)
                    show_notification("error", title=self.i18n.t("title.database"), message=err)

                try:
                    self.parent.after(0, _show_abort)
                except tk.TclError:
                    pass

            if partial:
                # Likely an incomplete scrape — abort rather than delete.
                _abort_sync(
                    "autosync.err_scrape_incomplete",
                    found=found_known,
                    existing=known_count,
                )
                return

            if to_remove:
                # Surface a confirmation on the main thread before deleting
                names_preview = ", ".join(list(to_remove)[:8])
                if len(to_remove) > 8:
                    names_preview += f" … (+{len(to_remove) - 8} more)"

                confirmed_holder: dict = {"value": None}
                done_evt = threading.Event()

                def _confirm():
                    confirmed_holder["value"] = ask_confirm(
                        self.parent,
                        self.i18n.t("title.confirm_delete"),
                        self.i18n.t("autosync.confirm_cleanup", count=len(to_remove), names=names_preview),
                    )
                    done_evt.set()

                try:
                    self.parent.after(0, _confirm)
                except tk.TclError:
                    # Cannot ask. Default to NOT deleting — never treat a failed
                    # prompt as consent.
                    done_evt.set()
                    confirmed_holder["value"] = None

                done_evt.wait(timeout=120)
                if confirmed_holder["value"] is None:
                    _abort_sync("autosync.err_cleanup_failed")
                    return
                if confirmed_holder["value"] is False:
                    # User declined cleanup — keep those records by adding them to
                    # the scraped set so the "not on site" diff comes out empty.
                    for ref in to_remove:
                        from services.auto_sync_service import ScrapedMember
                        scraped.append(ScrapedMember(name=f"keep:{ref}", referral=ref, rank=1))
                    progress.log(f"Cleanup declined — keeping {len(to_remove)} existing records.")
        except Exception:
            pass  # non-fatal

        try:
            from services.auto_sync_service import sync_to_database

            result = sync_to_database(scraped, target_db, on_log=progress.log)
        except Exception as exc:
            err = str(exc)

            def _sync_fail():
                progress.set_status(self.i18n.t("autosync.err_sync_failed", error=err))
                progress.set_detail("")
                progress.set_icon("❌")
                progress.mark_error(err)
                show_notification("error", title=self.i18n.t("title.database"), message=err)
            try:
                self.parent.after(0, _sync_fail)
            except tk.TclError:
                pass
            return
        finally:
            try:
                if 'close_after' in locals() and close_after:
                    # Only close if we opened a second connection (local path)
                    # Don't close self.service.db which is the app's main handle.
                    if target_db is not self.service.db:
                        target_db.close()
            except Exception:
                pass

        # Surface result on main thread — use the new visual summary
        def _done():
            progress.set_phase("sync")
            progress.set_status(self.i18n.t("autosync.status_done"))
            progress.set_detail("")
            progress.set_icon("✅")
            progress.show_result(result.added, result.skipped, result.removed)
            for e in result.errors[:4]:
                progress.log(f"[warn] {e}")

            # Notify + refresh
            if result.added or result.removed:
                show_notification(
                    "success",
                    title=self.i18n.t("autosync.progress_title"),
                    message=self.i18n.t(
                        "autosync.msg_result",
                        added=result.added,
                        skipped=result.skipped,
                        removed=result.removed,
                    ),
                )
                try: self.refresh_list()
                except Exception: pass
                try: self.on_change()
                except Exception: pass
            else:
                show_notification(
                    "info",
                    title=self.i18n.t("autosync.progress_title"),
                    message=self.i18n.t(
                        "autosync.msg_result",
                        added=result.added,
                        skipped=result.skipped,
                        removed=result.removed,
                    ),
                )
            progress.mark_done()

        try:
            self.parent.after(0, _done)
        except tk.TclError:
            pass

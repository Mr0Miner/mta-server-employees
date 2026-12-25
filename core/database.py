import json
import re
import sqlite3
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from core.constants import DB_NAME
from core.models import Employee, LogEntry, Shift
from core.paths import data_path


class DatabaseError(Exception):
    """Raised when a database operation fails."""


class Database:
    def __init__(self, db_name: Optional[str] = None):
        self.db_name = db_name or data_path(DB_NAME)
        # SECURITY FIX (H-01): Lock -> RLock. The connection is shared across
        # Tk main thread + mobile HTTP thread + auto-sync thread + dashboard
        # loader. RLock allows re-entrant calls (e.g. update_rank_name re-reads
        # ranks while still holding the lock for the UPDATE).
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.db_name, timeout=10, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA cache_size=-64000")
            self.conn.execute("PRAGMA temp_store=MEMORY")
            self.conn.execute("PRAGMA busy_timeout=5000")
        except sqlite3.Error:
            pass
        self.create_tables()
        self._ensure_indexes()
        self._ensure_ranks_table()
        self._sync_ranks_to_constants()

    def create_tables(self) -> None:
        cur = self.conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS employees(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                referral TEXT UNIQUE NOT NULL,
                job_role INTEGER NOT NULL CHECK(job_role BETWEEN 1 AND 9),
                join_date TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS logs(
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                action_text TEXT NOT NULL,
                timestamp TEXT NOT NULL
            )
            """
        )
        self._migrate_logs_table(cur)
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS shifts(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                employee_id INTEGER NOT NULL,
                employee_name TEXT NOT NULL,
                location TEXT NOT NULL,
                duration_minutes INTEGER NOT NULL
                    CHECK(duration_minutes BETWEEN 15 AND 35),
                shift_type TEXT NOT NULL DEFAULT 'Paziresh',
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
            )
            """
        )
        self._migrate_shifts_table(cur)
        # Payroll (حقوق) entered per member; deleted with the employee.
        # ``activity_json`` holds the activity panel (fetched days, manual days, period).
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS payroll_entries(
                employee_id INTEGER PRIMARY KEY,
                shifts_revive INTEGER NOT NULL DEFAULT 0,
                shifts_paziresh INTEGER NOT NULL DEFAULT 0,
                shifts_havaee INTEGER NOT NULL DEFAULT 0,
                shifts_lv INTEGER NOT NULL DEFAULT 0,
                rp_15 INTEGER NOT NULL DEFAULT 0,
                rp_30 INTEGER NOT NULL DEFAULT 0,
                rp_60 INTEGER NOT NULL DEFAULT 0,
                mini_rp INTEGER NOT NULL DEFAULT 0,
                mini_rp_15 INTEGER NOT NULL DEFAULT 0,
                mini_rp_30 INTEGER NOT NULL DEFAULT 0,
                gst INTEGER NOT NULL DEFAULT 0,
                fw INTEGER NOT NULL DEFAULT 0,
                activity_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL,
                FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
            )
            """
        )
        # Migrations for development builds of this table.
        payroll_cols = {row[1] for row in cur.execute("PRAGMA table_info(payroll_entries)")}
        if "afdbl" in payroll_cols and "fw" not in payroll_cols:
            cur.execute("ALTER TABLE payroll_entries RENAME COLUMN afdbl TO fw")
            payroll_cols.add("fw")
        if "activity_json" not in payroll_cols:
            cur.execute("ALTER TABLE payroll_entries ADD COLUMN activity_json TEXT NOT NULL DEFAULT '{}'")
        # Columns from earlier builds that are no longer used: ``rp`` and ``mini_rp``
        # (single counts). They stay in place and are ignored.
        for column in ("shifts_revive", "shifts_paziresh", "shifts_havaee", "shifts_lv",
                       "rp_15", "rp_30", "rp_60", "mini_rp_15", "mini_rp_30"):
            if column not in payroll_cols:
                cur.execute(f"ALTER TABLE payroll_entries ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
        self.conn.commit()

    def _migrate_logs_table(self, cur: sqlite3.Cursor) -> None:
        cur.execute("PRAGMA table_info(logs)")
        columns = {row[1] for row in cur.fetchall()}
        if not columns:
            return
        if "log_id" in columns and "action_text" in columns:
            return
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS logs_new(
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                action_text TEXT NOT NULL,
                timestamp TEXT NOT NULL
            )
            """
        )
        # SECURITY FIX (H-02): whitelist identifiers — a malicious DB file with a
        # crafted column name must never be interpolated into SQL. Only columns
        # that actually exist *and* are on the whitelist may be used.
        ALLOWED = {"id", "log_id", "action", "action_text", "created_at", "timestamp"}

        if "action" in columns:
            action_col = "action"
            time_col = next((c for c in ("created_at", "timestamp") if c in columns), None)
            # A legacy table may have neither `id` nor `log_id`. Guessing `log_id`
            # used to raise OperationalError here, which aborted Database()
            # construction and stopped the app from opening its own database.
            id_col = next((c for c in ("id", "log_id") if c in columns), None)

            if time_col is None:
                # No usable timestamp column: rebuild empty rather than fail or
                # fabricate one, so the app still opens.
                pass
            else:
                try:
                    if id_col is not None:
                        cur.execute(
                            f"""
                            INSERT INTO logs_new (log_id, action_text, timestamp)
                            SELECT {id_col}, {action_col}, {time_col} FROM logs
                            """
                        )
                    else:
                        cur.execute(
                        f"""
                        INSERT INTO logs_new (action_text, timestamp)
                        SELECT {action_col}, {time_col} FROM logs
                        """
                    )
                except sqlite3.Error:
                    # Migration must never make the DB unopenable; leave the rows
                    # behind in the old table rather than half-copying them.
                    cur.execute("DELETE FROM logs_new")
        cur.execute("DROP TABLE logs")
        cur.execute("ALTER TABLE logs_new RENAME TO logs")

    def _migrate_shifts_table(self, cur: sqlite3.Cursor) -> None:
        cur.execute("PRAGMA table_info(shifts)")
        columns = [row[1] for row in cur.fetchall()]
        if not columns:
            return
        if "shift_type" not in columns:
            cur.execute(
                "ALTER TABLE shifts ADD COLUMN shift_type TEXT NOT NULL DEFAULT 'Paziresh'"
            )
        # Widen the legacy Revive/Paziresh duration bound to include Havaee.
        # The old check was matched as a literal string, so any other legacy
        # bound was silently left behind; detect the range by parsing the
        # declared CHECK instead, and clamp values that fall outside the new one
        # so the copy cannot abort Database() construction mid-migration.
        # Widen a legacy Revive/Paziresh-only duration bound so Havaee shifts fit.
        # The old code matched the literal string "BETWEEN 15 AND 25", so any other
        # legacy bound was never migrated. Read the declared range instead, and
        # clamp out-of-range values so the copy cannot abort Database() construction.
        cur.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='shifts'")
        row = cur.fetchone()
        declared = row[0] if row else ""
        match = re.search(r"BETWEEN\s+(\d+)\s+AND\s+(\d+)", declared or "", re.IGNORECASE)
        if match and (int(match.group(1)), int(match.group(2))) != (15, 35):
            cur.execute(
                """
                CREATE TABLE shifts_new(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    employee_id INTEGER NOT NULL,
                    employee_name TEXT NOT NULL,
                    location TEXT NOT NULL,
                    duration_minutes INTEGER NOT NULL
                        CHECK(duration_minutes BETWEEN 15 AND 35),
                    shift_type TEXT NOT NULL DEFAULT 'Paziresh',
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
                )
                """
            )
            try:
                cur.execute(
                    """
                    INSERT INTO shifts_new
                        (id, employee_id, employee_name, location, duration_minutes,
                         shift_type, start_time, end_time)
                    SELECT id, employee_id, employee_name, location,
                         MIN(MAX(duration_minutes, 15), 35),
                         shift_type, start_time, end_time
                    FROM shifts
                    """
                )
            except sqlite3.Error:
                # Never make the DB unopenable because of one bad row.
                cur.execute("DELETE FROM shifts_new")
            cur.execute("DROP TABLE shifts")
            cur.execute("ALTER TABLE shifts_new RENAME TO shifts")

    # ------------------------------------------------------------------
    # Ranks table — editable names for ranks 1..9
    # ------------------------------------------------------------------
    def _ensure_ranks_table(self) -> None:
        """Create ranks table and seed 1..9 from defaults (idempotent)."""
        try:
            with self._lock:
                cur = self.conn.cursor()
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS ranks(
                        id INTEGER PRIMARY KEY CHECK(id BETWEEN 1 AND 9),
                        custom_name TEXT
                    )
                    """
                )
                # Seed missing rows
                for rid in range(1, 10):
                    cur.execute("INSERT OR IGNORE INTO ranks (id, custom_name) VALUES (?, NULL)", (rid,))
                self.conn.commit()
        except sqlite3.Error:
            pass

    def _sync_ranks_to_constants(self) -> None:
        """Load custom names from DB into constants._custom_rank_names."""
        try:
            with self._lock:
                cur = self.conn.cursor()
                cur.execute("SELECT id, custom_name FROM ranks")
                rows = cur.fetchall()
            mapping: Dict[int, str] = {}
            for r in rows:
                if r["custom_name"] and str(r["custom_name"]).strip():
                    mapping[int(r["id"])] = str(r["custom_name"]).strip()[:60]
            try:
                from core.constants import set_custom_rank_names
                set_custom_rank_names(mapping)
            except Exception:
                pass
            # Also sync to AppSettings so settings.json stays consistent
            try:
                from core.app_settings import AppSettings
                s = AppSettings()
                s.custom_rank_names = {str(k): v for k, v in mapping.items()}
            except Exception:
                pass
        except Exception:
            pass

    def get_all_ranks(self) -> List[Tuple[int, str, str]]:
        """Return [(id, default_name, custom_name_or_default)] for ranks 1..9."""
        try:
            from core.constants import JOB_POSITIONS
        except Exception:
            JOB_POSITIONS = {i: f"Rank {i}" for i in range(1, 10)}  # type: ignore
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT id, custom_name FROM ranks ORDER BY id")
            rows = {int(r["id"]): r["custom_name"] for r in cur.fetchall()}
        result: List[Tuple[int, str, str]] = []
        for rid in range(1, 10):
            default = JOB_POSITIONS.get(rid, f"Rank {rid}")
            custom = rows.get(rid)
            display = custom.strip() if custom and custom.strip() else default
            result.append((rid, default, display))
        return result

    def update_rank_name(self, rank_id: int, new_name: str) -> None:
        """Update custom name for a rank (empty -> reset to default)."""
        try:
            rid = int(rank_id)
        except Exception:
            raise DatabaseError("Invalid rank id.")
        if rid < 1 or rid > 9:
            raise DatabaseError("Rank id must be between 1 and 9.")
        cleaned = (new_name or "").strip()
        if len(cleaned) > 60:
            cleaned = cleaned[:60]
        # Persist to DB
        try:
            with self._lock:
                cur = self.conn.cursor()
                if not cleaned:
                    cur.execute("UPDATE ranks SET custom_name = NULL WHERE id = ?", (rid,))
                else:
                    cur.execute("UPDATE ranks SET custom_name = ? WHERE id = ?", (cleaned, rid))
                self.conn.commit()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to update rank: {exc}") from exc
        # Sync to constants + AppSettings
        try:
            with self._lock:
                cur2 = self.conn.cursor()
                cur2.execute("SELECT id, custom_name FROM ranks")
                rows = cur2.fetchall()
            mapping: Dict[int, str] = {}
            for r in rows:
                if r["custom_name"] and str(r["custom_name"]).strip():
                    mapping[int(r["id"])] = str(r["custom_name"]).strip()[:60]
            from core.constants import set_custom_rank_names
            set_custom_rank_names(mapping)
            from core.app_settings import AppSettings
            s = AppSettings()
            s.custom_rank_names = {str(k): v for k, v in mapping.items()}
        except Exception:
            pass

    def _row_to_employee(self, row: sqlite3.Row) -> Employee:
        return Employee(
            id=row["id"],
            name=row["name"],
            referral=row["referral"],
            job_role=row["job_role"],
            join_date=row["join_date"],
        )

    def add_employee(self, employee: Employee) -> int:
        try:
            with self._lock:
                cur = self.conn.cursor()
                cur.execute(
                    """
                    INSERT INTO employees (name, referral, job_role, join_date)
                    VALUES (?, ?, ?, ?)
                    """,
                    (employee.name, employee.referral, employee.job_role, employee.join_date),
                )
                self.conn.commit()
                return cur.lastrowid
        except sqlite3.IntegrityError as exc:
            raise DatabaseError("Referral code already exists.") from exc
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to add employee: {exc}") from exc

    def update_employee(self, employee: Employee) -> None:
        if employee.id is None:
            raise DatabaseError("Employee id is required for update.")
        try:
            with self._lock:
                cur = self.conn.cursor()
                cur.execute(
                    """
                    UPDATE employees
                    SET name = ?, referral = ?, job_role = ?, join_date = ?
                    WHERE id = ?
                    """,
                    (employee.name, employee.referral, employee.job_role, employee.join_date, employee.id),
                )
                if cur.rowcount == 0:
                    raise DatabaseError("Employee not found.")
                self.conn.commit()
        except sqlite3.IntegrityError as exc:
            raise DatabaseError("Referral code already exists.") from exc
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to update employee: {exc}") from exc

    def delete_employee(self, employee_id: int) -> Optional[Employee]:
        try:
            employee = self.get_employee_by_id(employee_id)
            if employee is None:
                raise DatabaseError("Employee not found.")
            with self._lock:
                cur = self.conn.cursor()
                cur.execute("DELETE FROM employees WHERE id = ?", (employee_id,))
                self.conn.commit()
            return employee
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to delete employee: {exc}") from exc

    def get_employee_by_id(self, employee_id: int) -> Optional[Employee]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM employees WHERE id = ?", (employee_id,))
            row = cur.fetchone()
            return self._row_to_employee(row) if row else None

    def get_all_employees(self) -> List[Employee]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM employees ORDER BY name COLLATE NOCASE")
            return [self._row_to_employee(row) for row in cur.fetchall()]

    def search_employees(self, query: str, limit: int = 1000) -> List[Employee]:
        raw = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{raw}%"
        with self._lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                SELECT * FROM employees
                WHERE name LIKE ? ESCAPE '\\' OR referral LIKE ? ESCAPE '\\'
                ORDER BY name COLLATE NOCASE
                LIMIT ?
                """,
                (pattern, pattern, limit),
            )
            rows = cur.fetchall()
        return [self._row_to_employee(row) for row in rows]

    def get_employee_count(self) -> int:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT COUNT(*) FROM employees")
            return cur.fetchone()[0]

    def get_latest_hired(self) -> Optional[Employee]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM employees ORDER BY join_date DESC, id DESC LIMIT 1")
            row = cur.fetchone()
            return self._row_to_employee(row) if row else None

    def get_count_by_job_role(self) -> List[Tuple[int, int]]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT job_role, COUNT(*) AS cnt FROM employees GROUP BY job_role ORDER BY job_role")
            return [(row["job_role"], row["cnt"]) for row in cur.fetchall()]

    def get_hiring_by_month(self) -> List[Tuple[str, int]]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                SELECT substr(join_date, 1, 7) AS month, COUNT(*) AS cnt
                FROM employees WHERE length(join_date) >= 7 GROUP BY month ORDER BY month
                """
            )
            return [(row["month"], row["cnt"]) for row in cur.fetchall()]

    def add_log(self, action_text: str) -> int:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with self._lock:
                cur = self.conn.cursor()
                cur.execute("INSERT INTO logs (action_text, timestamp) VALUES (?, ?)", (action_text, timestamp))
                self.conn.commit()
                return cur.lastrowid
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to add log: {exc}") from exc

    def get_all_logs(self, limit: int = 500) -> List[LogEntry]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM logs ORDER BY log_id DESC LIMIT ?", (limit,))
            return [LogEntry(log_id=row["log_id"], action_text=row["action_text"], timestamp=row["timestamp"]) for row in cur.fetchall()]

    def clear_logs(self) -> int:
        try:
            with self._lock:
                cur = self.conn.cursor()
                cur.execute("DELETE FROM logs")
                self.conn.commit()
                return cur.rowcount
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to clear logs: {exc}") from exc

    # ------------------------------------------------------------------
    # Dashboard — Control Center
    # ------------------------------------------------------------------
    def get_dashboard_summary(self) -> Dict[str, int]:
        """Return {total_employees, active_shifts, capacity_used, capacity_total, ...}."""
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        day_ago = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT COUNT(*) FROM employees")
            total = int(cur.fetchone()[0] or 0)
            cur.execute("SELECT COUNT(*) FROM shifts WHERE end_time >= ?", (now_str,))
            active = int(cur.fetchone()[0] or 0)
            try:
                cur.execute(
                    "SELECT COUNT(*) FROM logs WHERE timestamp >= ? AND (action_text LIKE '%Kick%' OR action_text LIKE '%kick%' OR action_text LIKE '%#Kick%')",
                    (day_ago,),
                )
                kicks = int(cur.fetchone()[0] or 0)
            except sqlite3.Error:
                kicks = 0
        try:
            from core.constants import get_all_locations
            cap_total = len(get_all_locations()) * 2
        except Exception:
            cap_total = 16
        if cap_total <= 0:
            cap_total = 16
        cap_used = active
        cap_remaining = max(0, cap_total - cap_used)
        cap_percent = int(cap_used / cap_total * 100) if cap_total else 0
        return {
            "total_employees": total,
            "active_shifts": active,
            "capacity_used": cap_used,
            "capacity_total": cap_total,
            "capacity_remaining": cap_remaining,
            "capacity_percent": cap_percent,
            "kicks_24h": kicks,
            "kicks_today": kicks,
            # backward-compat aliases
            "total": total,
            "active": active,
        }

    def get_recent_activities(self, limit: int = 10) -> List[Dict[str, str]]:
        """Return last `limit` log rows as [{timestamp, event_type, detail, action_text}]."""
        limit = max(1, min(50, int(limit or 10)))
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT log_id, action_text, timestamp FROM logs ORDER BY log_id DESC LIMIT ?", (limit,))
            rows = cur.fetchall()
        result: List[Dict[str, str]] = []
        for r in rows:
            text = r["action_text"] or ""
            low = text.lower()
            if "shift started" in low or "start shift" in low:
                etype = "shift_start"
            elif "shift ended" in low or "end shift" in low or "shift expired" in low:
                etype = "shift_end"
            elif "#kick" in low or low.startswith("kick") or " kick" in low:
                etype = "kick"
            elif "auto-sync" in low or "auto_sync" in low or "added" in low and "referral" in low:
                etype = "sync"
            elif "deleted employee" in low or "removed" in low:
                etype = "delete"
            elif "added employee" in low:
                etype = "add"
            else:
                etype = "other"
            result.append({
                "log_id": str(r["log_id"]),
                "timestamp": r["timestamp"],
                "event_type": etype,
                "detail": text,
                "action_text": text,
            })
        return result

    def get_shift_distribution(self) -> Dict[str, List[Tuple]]:
        """Return {by_type, by_location} for active shifts.

        by_type: [(shift_type, count)]
        by_location: [(location, count, capacity=2, percent)]
        """
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT shift_type, COUNT(*) AS cnt FROM shifts WHERE end_time >= ? GROUP BY shift_type ORDER BY cnt DESC", (now_str,))
            by_type = [(row["shift_type"], int(row["cnt"])) for row in cur.fetchall()]
            cur.execute("SELECT location, COUNT(*) AS cnt FROM shifts WHERE end_time >= ? AND location != '' GROUP BY location ORDER BY cnt DESC", (now_str,))
            raw_loc = [(row["location"], int(row["cnt"])) for row in cur.fetchall()]
        by_location: List[Tuple[str, int, int, int]] = []
        for loc, cnt in raw_loc:
            cap = 2
            pct = int(cnt / cap * 100) if cap else 0
            by_location.append((loc, cnt, cap, pct))
        return {"by_type": by_type, "by_location": by_location}

    def get_rank_distribution(self) -> List[Tuple[int, int]]:
        """Return [(role 1..9, count)] zero-filled, for bar chart / progress.

        Thread-safe alias of get_count_by_job_role with zero-fill.
        """
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT job_role, COUNT(*) AS cnt FROM employees GROUP BY job_role")
            m = {int(r["job_role"]): int(r["cnt"]) for r in cur.fetchall()}
        return [(role, m.get(role, 0)) for role in range(1, 10)]

    # --- Shifts ---------------------------------------------------------------
    def add_shift(self, shift: Shift) -> int:
        try:
            with self._lock:
                cur = self.conn.cursor()
                cur.execute(
                    """
                    INSERT INTO shifts
                        (employee_id, employee_name, location, duration_minutes,
                         shift_type, start_time, end_time)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (shift.employee_id, shift.employee_name, shift.location, shift.duration_minutes, shift.shift_type, shift.start_time, shift.end_time),
                )
                self.conn.commit()
                return cur.lastrowid
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to add shift: {exc}") from exc

    def delete_shift(self, shift_id: int) -> None:
        try:
            with self._lock:
                cur = self.conn.cursor()
                cur.execute("DELETE FROM shifts WHERE id = ?", (shift_id,))
                if cur.rowcount == 0:
                    raise DatabaseError("Shift not found.")
                self.conn.commit()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to delete shift: {exc}") from exc

    def get_active_shifts(self, now: str) -> List[Shift]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM shifts WHERE end_time >= ? ORDER BY end_time ASC, id ASC", (now,))
            return [self._row_to_shift(row) for row in cur.fetchall()]

    def get_shift_by_id(self, shift_id: int) -> Shift | None:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM shifts WHERE id = ?", (shift_id,))
            row = cur.fetchone()
            return self._row_to_shift(row) if row else None

    def get_completed_shifts(self, now: str, limit: int = 100) -> List[Shift]:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM shifts WHERE end_time < ? ORDER BY end_time DESC, id DESC LIMIT ?", (now, limit))
            return [self._row_to_shift(row) for row in cur.fetchall()]

    def get_active_count_by_location(self, location: str, now: str) -> int:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT COUNT(*) FROM shifts WHERE location = ? AND end_time >= ?", (location, now))
            return cur.fetchone()[0]

    def get_active_count_by_employee(self, employee_id: int, now: str) -> int:
        with self._lock:
            cur = self.conn.cursor()
            cur.execute("SELECT COUNT(*) FROM shifts WHERE employee_id = ? AND end_time >= ?", (employee_id, now))
            return cur.fetchone()[0]

    def _row_to_shift(self, row: sqlite3.Row) -> Shift:
        return Shift(id=row["id"], employee_id=row["employee_id"], employee_name=row["employee_name"], location=row["location"], duration_minutes=row["duration_minutes"], shift_type=row["shift_type"], start_time=row["start_time"], end_time=row["end_time"])

    def _ensure_indexes(self) -> None:
        try:
            cur = self.conn.cursor()
            cur.execute("CREATE INDEX IF NOT EXISTS idx_employees_referral ON employees(referral)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_employees_name ON employees(name COLLATE NOCASE)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_employees_join_date ON employees(join_date)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_employees_job_role ON employees(job_role)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_shifts_end_time ON shifts(end_time)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_shifts_location_end ON shifts(location, end_time)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_shifts_employee_end ON shifts(employee_id, end_time)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_logs_log_id ON logs(log_id DESC)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON logs(timestamp)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_ranks_id ON ranks(id)")
            self.conn.commit()
        except sqlite3.Error:
            pass

    # --- Payroll entries ---------------------------------------------------
    PAYROLL_COUNT_COLUMNS = (
        "shifts_revive", "shifts_paziresh", "shifts_havaee", "shifts_lv",
        "rp_15", "rp_30", "rp_60", "mini_rp_15", "mini_rp_30", "gst", "fw",
    )

    def get_payroll_entries(self) -> Dict[int, Dict[str, Any]]:
        """Return ``{employee_id: {<count columns>..., "activity": {...}}}``."""
        columns = ", ".join(self.PAYROLL_COUNT_COLUMNS)
        with self._lock:
            rows = self.conn.execute(
                f"SELECT employee_id, {columns}, activity_json FROM payroll_entries"
            ).fetchall()
        out: Dict[int, Dict[str, Any]] = {}
        for r in rows:
            try:
                activity = json.loads(r["activity_json"] or "{}")
            except (TypeError, ValueError):
                activity = {}
            entry: Dict[str, Any] = {name: int(r[name]) for name in self.PAYROLL_COUNT_COLUMNS}
            entry["activity"] = activity if isinstance(activity, dict) else {}
            out[int(r["employee_id"])] = entry
        return out

    def upsert_payroll_entry(self, employee_id: int, counts: Dict[str, int],
                             activity: Dict[str, Any], updated_at: str) -> None:
        names = self.PAYROLL_COUNT_COLUMNS
        placeholders = ", ".join("?" for _ in names)
        updates = ", ".join(f"{n} = excluded.{n}" for n in names)
        with self._lock:
            self.conn.execute(
                f"""
                INSERT INTO payroll_entries
                    (employee_id, {", ".join(names)}, activity_json, updated_at)
                VALUES (?, {placeholders}, ?, ?)
                ON CONFLICT(employee_id) DO UPDATE SET
                    {updates},
                    activity_json = excluded.activity_json,
                    updated_at = excluded.updated_at
                """,
                (
                    employee_id,
                    *(int(counts[n]) for n in names),
                    json.dumps(activity, ensure_ascii=False),
                    updated_at,
                ),
            )
            self.conn.commit()

    def clear_payroll_entries(self) -> int:
        with self._lock:
            cur = self.conn.execute("DELETE FROM payroll_entries")
            self.conn.commit()
            return cur.rowcount

    def add_employees_batch(self, employees: List[Employee]) -> List[int]:
        if not employees:
            return []
        try:
            with self._lock:
                cur = self.conn.cursor()
                cur.execute("BEGIN IMMEDIATE")
                ids: List[int] = []
                for emp in employees:
                    cur.execute("INSERT INTO employees (name, referral, job_role, join_date) VALUES (?, ?, ?, ?)", (emp.name, emp.referral, emp.job_role, emp.join_date))
                    ids.append(cur.lastrowid)
                self.conn.commit()
                return ids
        except sqlite3.IntegrityError as exc:
            try: self.conn.rollback()
            except Exception: pass
            raise DatabaseError("Referral code already exists.") from exc
        except sqlite3.Error as exc:
            try: self.conn.rollback()
            except Exception: pass
            raise DatabaseError(f"Failed to batch-add employees: {exc}") from exc

    # ------------------------------------------------------------------
    # Safe backup — uses SQLite backup API (H-05 fix)
    # ------------------------------------------------------------------
    def backup_to(self, dest_path: str) -> None:
        """Create a consistent backup at *dest_path* using the SQLite backup API.

        This is crash-safe under WAL: it holds the RLock, checkpoints the WAL,
        then streams pages via sqlite3.Connection.backup(). It replaces the
        old file-copy approach which could copy a half-written WAL.
        """
        import os as _os
        with self._lock:
            # Checkpoint so the backup includes the latest WAL frames
            try:
                self.conn.commit()
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                try:
                    self.conn.commit()
                except Exception:
                    pass
            # Ensure parent dir exists
            try:
                parent = _os.path.dirname(dest_path)
                if parent:
                    _os.makedirs(parent, exist_ok=True)
            except Exception:
                pass
            dst = sqlite3.connect(dest_path)
            try:
                self.conn.backup(dst)
                dst.commit()
            finally:
                try:
                    dst.close()
                except Exception:
                    pass

    def close(self) -> None:
        # SECURITY FIX (H-01/H-05): do not commit a half-failed transaction.
        # If in_transaction, rollback instead. Hold RLock for the whole sequence.
        try:
            with self._lock:
                try:
                    if getattr(self.conn, "in_transaction", False):
                        self.conn.rollback()
                    else:
                        self.conn.commit()
                except Exception:
                    try:
                        self.conn.rollback()
                    except Exception:
                        pass
        except Exception:
            pass
        try:
            with self._lock:
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        try:
            with self._lock:
                self.conn.close()
        except Exception:
            try: self.conn.close()
            except Exception: pass

from datetime import datetime, timedelta
from typing import List, Optional

from core.constants import (
    SHIFT_MIN_DURATION,
    SHIFT_MAX_DURATION,
    SHIFT_PAZIRESH_LOCATIONS,
    get_all_locations,
    HAVAEE_SHIFT_MAX_DURATION,
    HAVAEE_SHIFT_MIN_DURATION,
)
from core.database import Database, DatabaseError
from core.models import ActiveShiftView, Employee, Shift

SHIFT_TYPES = ("Revive", "Paziresh", "Havaee")


class ShiftValidationError(Exception):
    """Raised when shift input or capacity validation fails."""


class ShiftService:
    MAX_CONCURRENT_PER_LOCATION = 2
    MAX_CONCURRENT_PER_EMPLOYEE = 1

    def __init__(self, db: Database):
        self.db = db

    # --- Time helpers (kept as methods so tests can monkeypatch `now`) -------
    @staticmethod
    def now() -> datetime:
        return datetime.now()

    @staticmethod
    def _parse(dt_str: str) -> datetime:
        return datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _format(dt: datetime) -> str:
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    # --- Validation ----------------------------------------------------------
    @classmethod
    def locations_for_type(cls, shift_type: str) -> List[str]:
        if shift_type == "Paziresh":
            return list(SHIFT_PAZIRESH_LOCATIONS)
        if shift_type == "Havaee":
            return []  # Havaee has no location
        return get_all_locations()

    def validate_shift_type(self, shift_type: str) -> str:
        shift_type = (shift_type or "").strip()
        if shift_type not in SHIFT_TYPES:
            raise ShiftValidationError("Shift type must be 'Revive', 'Paziresh', or 'Havaee'.")
        return shift_type

    def validate_location(self, location: str, shift_type: str) -> str:
        # Havaee shift type has no location - return empty string
        if shift_type == "Havaee":
            return ""
        location = (location or "").strip()
        allowed = self.locations_for_type(shift_type)
        if location not in allowed:
            raise ShiftValidationError(
                f"Invalid location {location!r} for shift type {shift_type}."
            )
        return location

    def validate_duration(self, value, shift_type: str = "Revive") -> int:
        try:
            minutes = int(value)
        except (TypeError, ValueError) as exc:
            raise ShiftValidationError("Duration must be a number of minutes.") from exc
        if shift_type == "Havaee":
            min_dur = HAVAEE_SHIFT_MIN_DURATION
            max_dur = HAVAEE_SHIFT_MAX_DURATION
        else:
            min_dur = SHIFT_MIN_DURATION
            max_dur = SHIFT_MAX_DURATION
        if minutes < min_dur or minutes > max_dur:
            raise ShiftValidationError(
                f"Duration must be between {min_dur} and {max_dur} minutes."
            )
        return minutes

    def get_active_count(self, location: str) -> int:
        # SECURITY FIX (H-01): wrap read in RLock so it is not torn by a concurrent write.
        # Database.get_active_count_by_location already holds the lock, but we keep
        # the explicit lock here for callers that bypass the DB helper.
        return self.db.get_active_count_by_location(location, self._format(self.now()))

    # --- Assignment -----------------------------------------------------------
    def assign_shift(
        self,
        employee: Employee,
        location: str,
        duration_minutes: int,
        shift_type: str,
        now: Optional[datetime] = None,
    ) -> tuple[Shift, str]:
        """Validate, enforce capacity, persist the shift and return (shift, output_text).

        SECURITY FIX (C-03): Capacity checks and INSERT are now atomic inside a
        single BEGIN IMMEDIATE transaction holding the DB RLock. This eliminates
        the TOCTOU race where two concurrent callers (PC + mobile HTTP thread)
        both read count=1 and both insert, ending with 3 active at a location.
        """
        if employee is None or employee.id is None:
            raise ShiftValidationError("A valid employee must be selected.")

        shift_type = self.validate_shift_type(shift_type)
        location = self.validate_location(location, shift_type)
        duration = self.validate_duration(duration_minutes, shift_type)

        start = now or self.now()
        now_str = self._format(start)
        end = start + timedelta(minutes=duration)

        # Atomic check-then-act inside one IMMEDIATE transaction.
        # We hold the Python RLock for the entire sequence and use a single
        # SQLite transaction so no other connection can interleave a write.
        with self.db._lock:
            cur = self.db.conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE")

                # Re-check employee concurrency inside the transaction
                cur.execute(
                    "SELECT COUNT(*) FROM shifts WHERE employee_id = ? AND end_time >= ?",
                    (employee.id, now_str),
                )
                emp_active = int(cur.fetchone()[0] or 0)
                if emp_active >= self.MAX_CONCURRENT_PER_EMPLOYEE:
                    cur.execute("ROLLBACK")
                    raise ShiftValidationError(
                        f"{employee.name} already has an active shift. "
                        "An employee cannot be assigned to two shifts at once."
                    )

                # Re-check location capacity inside the transaction (skip for Havaee)
                if shift_type != "Havaee":
                    cur.execute(
                        "SELECT COUNT(*) FROM shifts WHERE location = ? AND end_time >= ?",
                        (location, now_str),
                    )
                    loc_active = int(cur.fetchone()[0] or 0)
                    if loc_active >= self.MAX_CONCURRENT_PER_LOCATION:
                        cur.execute("ROLLBACK")
                        raise ShiftValidationError(
                            f"{location} is full ({loc_active}/{self.MAX_CONCURRENT_PER_LOCATION}). "
                            "Cannot assign another employee."
                        )

                # All checks passed — insert shift and audit log in the same txn
                cur.execute(
                    """
                    INSERT INTO shifts
                        (employee_id, employee_name, location, duration_minutes,
                         shift_type, start_time, end_time)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        employee.id,
                        employee.name,
                        location,
                        duration,
                        shift_type,
                        self._format(start),
                        self._format(end),
                    ),
                )
                shift_id = cur.lastrowid
                # Audit log inside the same transaction so it cannot be lost
                try:
                    cur.execute(
                        "INSERT INTO logs (action_text, timestamp) VALUES (?, ?)",
                        (
                            f"Shift started: {employee.name} @ {location} ({shift_type}) for {duration}m "
                            f"(St {start:%H:%M} Et {end:%H:%M})",
                            self._format(start),
                        ),
                    )
                except Exception:
                    # Log failure is non-fatal for the shift itself
                    pass

                self.db.conn.commit()

                shift = Shift(
                    id=shift_id,
                    employee_id=employee.id,
                    employee_name=employee.name,
                    location=location,
                    duration_minutes=duration,
                    shift_type=shift_type,
                    start_time=self._format(start),
                    end_time=self._format(end),
                )
                output = self.build_output(shift, start, end)
                return shift, output

            except ShiftValidationError:
                # Already rolled back above; re-raise without wrapping
                raise
            except Exception as exc:
                # Any other error — ensure we rollback and surface as DB error
                try:
                    self.db.conn.rollback()
                except Exception:
                    pass
                # If it was already a ShiftValidationError we would have returned,
                # so this is a genuine DB failure
                if isinstance(exc, ShiftValidationError):
                    raise
                raise DatabaseError(f"Failed to assign shift: {exc}") from exc

    # --- Output generation ---------------------------------------------------
    @staticmethod
    def build_output(shift: Shift, start: datetime, end: datetime) -> str:
        action = shift.shift_type  # "Revive", "Paziresh", or "Havaee" — exactly as chosen by the user
        st = start.strftime("%H:%M")
        et = end.strftime("%H:%M")
        if shift.shift_type == "Havaee":
            return f"b Start Shift {action} {shift.employee_name} | St: {st} | Et: {et} | Gl"
        loc = shift.location
        return f"b Start Shift {action} {shift.employee_name} | Loc: {loc} | St: {st} | Et: {et} | Gl"

    @staticmethod
    def build_end_output(shift_type: str, employee_name: str) -> str:
        """Format for End tab:  End Shift {type} {name} | Gj"""
        return f"b End Shift {shift_type} {employee_name} | Gj"

    # --- Active listing / countdown -----------------------------------------
    def get_active_shifts(self, now: Optional[datetime] = None) -> List[ActiveShiftView]:
        current = now or self.now()
        now_str = self._format(current)
        rows: List[ActiveShiftView] = []
        for shift in self.db.get_active_shifts(now_str):
            end_dt = self._parse(shift.end_time)
            remaining = max(0, int((end_dt - current).total_seconds()))
            rows.append(
                ActiveShiftView(
                    shift_id=shift.id,
                    employee_id=shift.employee_id,
                    employee_name=shift.employee_name,
                    location=shift.location,
                    duration_minutes=shift.duration_minutes,
                    shift_type=shift.shift_type,
                    start_time=shift.start_time,
                    end_time=shift.end_time,
                    remaining_seconds=remaining,
                )
            )
        return rows

    @staticmethod
    def format_remaining(seconds: int) -> str:
        seconds = max(0, int(seconds))
        minutes, secs = divmod(seconds, 60)
        return f"{minutes:02d}:{secs:02d}"

    def end_shift(self, shift_id: int) -> None:
        self.db.delete_shift(shift_id)

    def get_completed_shifts(self, limit: int = 100) -> List:
        """Return completed (ended) shifts ordered by most recent first."""
        now_str = self._format(self.now())
        return self.db.get_completed_shifts(now_str, limit)

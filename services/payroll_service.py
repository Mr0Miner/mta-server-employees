"""Payroll orchestration: members, validated entries, calculation and the final list."""

from __future__ import annotations

from datetime import date, datetime
from typing import Dict, List, Mapping, Optional, Tuple

from core.database import Database
from core.models import Employee
from core.payroll import (
    COUNT_FIELDS,
    FW_FIELD,
    FW_MAX,
    LEADER_RANK,
    PERIOD_END_KEY,
    PayrollInput,
    PayrollResult,
    PayrollRow,
    calculate,
    fixed_salary_for,
    parse_count,
    period_for,
    sort_rows,
    top_members,
)


class PayrollValidationError(ValueError):
    """Raised when an entered payroll value is missing, not a whole number, or too large.

    ``field`` is one of ``COUNT_FIELDS`` so the UI can show a localized label.
    ``reason`` is ``"empty"``, ``"invalid"`` or ``"too_many"`` (FW above ``FW_MAX``).
    """

    def __init__(self, field: str, reason: str):
        super().__init__(f"{field}: {reason}")
        self.field = field
        self.reason = reason


class PayrollService:
    def __init__(self, db: Database, settings) -> None:
        self.db = db
        self.settings = settings

    # --- settings ----------------------------------------------------------
    def current_settings(self) -> dict:
        """Latest payroll amounts (re-read so Settings changes apply immediately)."""
        return self.settings.payroll

    # --- members -----------------------------------------------------------
    def payable_members(self) -> List[Employee]:
        """All members except the leader (rank 9), ordered by rank then name."""
        members = [e for e in self.db.get_all_employees() if int(e.job_role) != LEADER_RANK]
        return sorted(members, key=lambda e: (-int(e.job_role), e.name.casefold()))

    # --- entries -----------------------------------------------------------
    def get_entries(self) -> Dict[int, PayrollInput]:
        out: Dict[int, PayrollInput] = {}
        for emp_id, values in self.db.get_payroll_entries().items():
            counts = {f: int(values.get(f, 0)) for f in COUNT_FIELDS}
            out[emp_id] = PayrollInput(counts=counts, activity=values.get("activity") or {})
        return out

    def get_entry(self, employee_id: int) -> Optional[PayrollInput]:
        return self.get_entries().get(employee_id)

    @staticmethod
    def parse_values(raw: Mapping[str, str]) -> Dict[str, int]:
        """Validate raw form text. Every count must be a whole number (0 allowed).

        FW is also capped at ``FW_MAX``.
        """
        parsed: Dict[str, int] = {}
        for field in COUNT_FIELDS:
            text = str(raw.get(field, "") or "").strip()
            if not text:
                raise PayrollValidationError(field, "empty")
            try:
                parsed[field] = parse_count(text)
            except ValueError as exc:
                raise PayrollValidationError(field, "invalid") from exc
        if parsed[FW_FIELD] > FW_MAX:
            raise PayrollValidationError(FW_FIELD, "too_many")
        return parsed

    def activity_period(self, today: Optional[date] = None) -> Tuple[date, date]:
        """The 7-day window currently used for the activity panel."""
        end_weekday = int(self.current_settings()[PERIOD_END_KEY])
        return period_for(today or date.today(), end_weekday)

    def save_entry(self, employee: Employee, raw: Mapping[str, str],
                   activity: Optional[Dict] = None,
                   today: Optional[date] = None) -> PayrollResult:
        """Validate, persist and return the calculated result for one member.

        ``activity`` is the full activity payload to store. When ``None`` the
        member's existing activity panel is kept, so changing only the counts
        never discards fetched or manual activity data.
        """
        if int(employee.job_role) == LEADER_RANK:
            raise PermissionError("leader")
        counts = self.parse_values(raw)
        if activity is None:
            existing = self.get_entry(int(employee.id))
            activity = existing.activity if existing is not None else {}
        self.db.upsert_payroll_entry(
            int(employee.id),
            counts,
            activity,
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        return self.calculate_for(employee, PayrollInput(counts=counts, activity=activity), today)

    # --- calculation -------------------------------------------------------
    def calculate_for(self, employee: Employee, values: PayrollInput,
                      today: Optional[date] = None) -> PayrollResult:
        settings = self.current_settings()
        return calculate(values, settings, fixed_salary_for(settings, int(employee.job_role)), today)

    def build_rows(self, today: Optional[date] = None) -> List[PayrollRow]:
        """Calculated rows for every member that has saved entries (leader excluded)."""
        entries = self.get_entries()
        rows: List[PayrollRow] = []
        for employee in self.payable_members():
            values = entries.get(int(employee.id))
            if values is None:
                continue
            rows.append(
                PayrollRow(
                    employee_id=int(employee.id),
                    name=employee.name,
                    rank=int(employee.job_role),
                    result=self.calculate_for(employee, values, today),
                )
            )
        return sort_rows(rows)

    def pending_count(self) -> int:
        """Number of payable members that still have no saved entry."""
        entries = self.get_entries()
        return sum(1 for e in self.payable_members() if int(e.id) not in entries)

    def top_three(self, rows: List[PayrollRow]) -> List[PayrollRow]:
        return top_members(rows)

    def clear_all_entries(self) -> int:
        return self.db.clear_payroll_entries()

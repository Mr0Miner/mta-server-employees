"""Payroll orchestration: members, validated entries, calculation and the final list."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Mapping, Optional

from core.database import Database
from core.models import Employee
from core.payroll import (
    COUNT_FIELDS,
    LEADER_RANK,
    PayrollInput,
    PayrollResult,
    PayrollRow,
    calculate,
    fixed_salary_for,
    parse_count,
    sort_rows,
    top_members,
)


class PayrollValidationError(ValueError):
    """Raised when an entered payroll value is missing or not a whole number.

    ``field`` is one of ``COUNT_FIELDS`` so the UI can show a localized label.
    ``reason`` is ``"empty"`` or ``"invalid"``.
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
        return {
            emp_id: PayrollInput(**values)
            for emp_id, values in self.db.get_payroll_entries().items()
        }

    def get_entry(self, employee_id: int) -> Optional[PayrollInput]:
        return self.get_entries().get(employee_id)

    @staticmethod
    def parse_values(raw: Mapping[str, str]) -> PayrollInput:
        """Validate raw form text. Every field must be a whole number (0 allowed)."""
        parsed: Dict[str, int] = {}
        for field in COUNT_FIELDS:
            text = str(raw.get(field, "") or "").strip()
            if not text:
                raise PayrollValidationError(field, "empty")
            try:
                parsed[field] = parse_count(text)
            except ValueError as exc:
                raise PayrollValidationError(field, "invalid") from exc
        return PayrollInput(**parsed)

    def save_entry(self, employee: Employee, raw: Mapping[str, str]) -> PayrollResult:
        """Validate, persist and return the calculated result for one member."""
        if int(employee.job_role) == LEADER_RANK:
            raise PermissionError("leader")
        values = self.parse_values(raw)
        self.db.upsert_payroll_entry(
            int(employee.id),
            {field: getattr(values, field) for field in COUNT_FIELDS},
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        return self.calculate_for(employee, values)

    def clear_all_entries(self) -> int:
        return self.db.clear_payroll_entries()

    # --- calculation -------------------------------------------------------
    def calculate_for(self, employee: Employee, values: PayrollInput) -> PayrollResult:
        settings = self.current_settings()
        return calculate(values, settings, fixed_salary_for(settings, int(employee.job_role)))

    def build_rows(self) -> List[PayrollRow]:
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
                    result=self.calculate_for(employee, values),
                )
            )
        return sort_rows(rows)

    def pending_count(self) -> int:
        """Number of payable members that still have no saved entry."""
        entries = self.get_entries()
        return sum(1 for e in self.payable_members() if int(e.id) not in entries)

    def top_three(self, rows: List[PayrollRow]) -> List[PayrollRow]:
        return top_members(rows)

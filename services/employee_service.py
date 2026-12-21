import re
from datetime import datetime
from typing import Callable, List, Optional, Tuple

from core.constants import JOB_POSITIONS, get_rank_name
from core.database import Database, DatabaseError
from core.models import Employee, LogEntry


class ValidationError(Exception):
    """Raised when employee input validation fails."""


class EmployeeService:
    DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    # Ranks 7+ are protected and must not be deletable from the UI.
    PROTECTED_RANK_MESSAGE = "This employee holds a protected rank and cannot be deleted."

    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def job_label(role: int) -> str:
        name = get_rank_name(role)
        return name if name != str(role) else f"Unknown ({role})"

    @staticmethod
    def validate_name(name: str) -> str:
        name = name.strip()
        if not name:
            raise ValidationError("Name is required.")
        if len(name) > 100:
            raise ValidationError("Name must be 100 characters or fewer.")
        return name

    @staticmethod
    def validate_referral(referral: str) -> str:
        referral = referral.strip()
        if not referral:
            raise ValidationError("Referral code is required.")
        if len(referral) > 50:
            raise ValidationError("Referral must be 50 characters or fewer.")
        return referral

    def validate_job_role(self, role) -> int:
        try:
            role_int = int(role)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Job position must be a number between 1 and 9.") from exc
        if role_int not in JOB_POSITIONS:
            raise ValidationError("Job position must be between 1 and 9.")
        return role_int

    def validate_join_date(self, join_date: str) -> str:
        join_date = join_date.strip()
        if not self.DATE_PATTERN.match(join_date):
            raise ValidationError("Join date must be in YYYY-MM-DD format.")
        try:
            datetime.strptime(join_date, "%Y-%m-%d")
        except ValueError as exc:
            raise ValidationError("Join date is not a valid calendar date.") from exc
        return join_date

    def build_employee(
        self,
        name: str,
        referral: str,
        job_role,
        join_date: str,
        employee_id: Optional[int] = None,
    ) -> Employee:
        return Employee(
            id=employee_id,
            name=self.validate_name(name),
            referral=self.validate_referral(referral),
            job_role=self.validate_job_role(job_role),
            join_date=self.validate_join_date(join_date),
        )

    def add_employee(self, name: str, referral: str, job_role, join_date: str) -> Employee:
        employee = self.build_employee(name, referral, job_role, join_date)
        try:
            new_id = self.db.add_employee(employee)
            employee.id = new_id
            self.db.add_log(
                f"Added employee: {employee.name} (referral: {employee.referral})"
            )
            return employee
        except DatabaseError:
            raise

    def update_employee(
        self,
        employee_id: int,
        name: str,
        referral: str,
        job_role,
        join_date: str,
    ) -> Employee:
        employee = self.build_employee(name, referral, job_role, join_date, employee_id)
        try:
            self.db.update_employee(employee)
            self.db.add_log(
                f"Updated employee: {employee.name} (referral: {employee.referral})"
            )
            return employee
        except DatabaseError:
            raise

    def delete_employee(self, employee_id: int) -> Employee:
        # The rank guard lives here, not in the calling tab, so every path that
        # removes an employee is protected — the Kick dialog has its own Delete
        # button and would otherwise bypass the rule the Employees tab enforces.
        try:
            existing = self.db.get_employee_by_id(employee_id)
            if existing is not None and int(existing.job_role) >= 7:
                raise ValidationError(
                    self.PROTECTED_RANK_MESSAGE + f" (rank {existing.job_role})"
                )
            removed = self.db.delete_employee(employee_id)
            if removed:
                self.db.add_log(
                    f"Deleted employee: {removed.name} (referral: {removed.referral})"
                )
            return removed
        except DatabaseError:
            raise

    def get_all_employees(self) -> List[Employee]:
        return self.db.get_all_employees()

    def search_employees(self, query: str) -> List[Employee]:
        if not query.strip():
            return self.get_all_employees()
        return self.db.search_employees(query)

    def get_employee_by_id(self, employee_id: int) -> Optional[Employee]:
        return self.db.get_employee_by_id(employee_id)

    def get_dashboard_stats(self) -> dict:
        return {
            "total": self.db.get_employee_count(),
            "latest_hired": self.db.get_latest_hired(),
            "by_job_role": self.db.get_count_by_job_role(),
            "hiring_trend": self.db.get_hiring_by_month(),
        }

    # --- Dashboard Control Center (thread-safe wrappers) -------------------
    def get_dashboard_summary(self) -> dict:
        return self.db.get_dashboard_summary()

    def get_recent_activities(self, limit: int = 10) -> list:
        return self.db.get_recent_activities(limit)

    def get_shift_distribution(self) -> dict:
        return self.db.get_shift_distribution()

    def get_rank_distribution(self) -> list:
        return self.db.get_rank_distribution()

    def get_all_ranks(self) -> list:
        return self.db.get_all_ranks()

    def update_rank_name(self, rank_id: int, new_name: str) -> None:
        return self.db.update_rank_name(rank_id, new_name)

    def log_kick(self, detail: str) -> None:
        try:
            self.db.add_log(detail)
        except Exception:
            pass

    def get_logs(self) -> List[LogEntry]:
        return self.db.get_all_logs()

    def clear_logs(self) -> int:
        return self.db.clear_logs()

    def sort_employees(
        self,
        employees: List[Employee],
        column: str,
        ascending: bool = True,
    ) -> List[Employee]:
        key_map: dict[str, Callable[[Employee], object]] = {
            "id": lambda e: e.id or 0,
            "name": lambda e: e.name.lower(),
            "referral": lambda e: e.referral.lower(),
            "job_role": lambda e: e.job_role,
            "join_date": lambda e: e.join_date,
        }
        key_fn = key_map.get(column, key_map["name"])
        return sorted(employees, key=key_fn, reverse=not ascending)

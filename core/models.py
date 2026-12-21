from dataclasses import dataclass
from typing import Optional


@dataclass
class Employee:
    name: str
    referral: str
    job_role: int
    join_date: str
    id: Optional[int] = None


@dataclass
class LogEntry:
    log_id: int
    action_text: str
    timestamp: str


@dataclass
class Shift:
    employee_id: int
    employee_name: str
    location: str
    duration_minutes: int
    shift_type: str  # "Revive" or "Paziresh"
    start_time: str  # "YYYY-MM-DD HH:MM:SS"
    end_time: str  # "YYYY-MM-DD HH:MM:SS"
    id: Optional[int] = None


@dataclass
class ActiveShiftView:
    shift_id: int
    employee_id: int
    employee_name: str
    location: str
    duration_minutes: int
    shift_type: str
    start_time: str
    end_time: str
    remaining_seconds: int

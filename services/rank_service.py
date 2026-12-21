from dataclasses import dataclass
from datetime import date, datetime
from typing import List, Optional

from core.constants import JOB_POSITIONS, get_rank_name
from core.models import Employee

RANK_PROMOTION_DAYS = {
    2: 7,
    3: 28,
    4: 56,
    5: 91,
    6: 133,
}

MAX_RANK = 6


@dataclass
class RankStep:
    rank: int
    name: str
    min_days: int
    reached: bool
    days_remaining: int


@dataclass
class RankSegment:
    from_rank: int
    to_rank: int
    required_days: int
    days_passed: int
    days_remaining: int
    is_green: bool


@dataclass
class RankProgress:
    employee_name: str
    join_date: date
    days_employed: int
    current_rank: int
    current_rank_name: str
    eligible_rank: int
    eligible_rank_name: str
    next_rank: Optional[int]
    days_until_next: int
    green_days_passed: int
    red_days_remaining: int
    steps: List[RankStep]
    segments: List[RankSegment]


class RankService:
    # Precomputed prefix sums so cumulative lookup is O(1) instead of O(n) per call
    _CUMULATIVE_CACHE: dict[int, int] = {1: 0}
    for _r in range(2, MAX_RANK + 1):
        _CUMULATIVE_CACHE[_r] = _CUMULATIVE_CACHE[_r - 1] + RANK_PROMOTION_DAYS[_r]

    @classmethod
    def cumulative_days_for_rank(cls, rank: int) -> int:
        if rank <= 1:
            return 0
        if rank in cls._CUMULATIVE_CACHE:
            return cls._CUMULATIVE_CACHE[rank]
        # fallback for ranks beyond MAX_RANK
        return cls._CUMULATIVE_CACHE[MAX_RANK] + sum(
            RANK_PROMOTION_DAYS.get(r, 0) for r in range(MAX_RANK + 1, rank + 1)
        )

    @classmethod
    def eligible_rank_by_days(cls, days_employed: int) -> int:
        eligible = 1
        for rank in range(2, MAX_RANK + 1):
            if days_employed >= cls._CUMULATIVE_CACHE[rank]:
                eligible = rank
            else:
                break
        return eligible

    @classmethod
    def days_until_rank(cls, days_employed: int, target_rank: int) -> int:
        required = cls.cumulative_days_for_rank(target_rank)
        return max(0, required - days_employed)

    @classmethod
    def _segment_progress(
        cls, days_employed: int, from_rank: int, to_rank: int
    ) -> tuple[int, int]:
        required = RANK_PROMOTION_DAYS[to_rank]
        segment_start = cls.cumulative_days_for_rank(from_rank)
        days_in_segment = max(0, days_employed - segment_start)
        passed = min(days_in_segment, required)
        remaining = max(0, required - days_in_segment)
        return passed, remaining

    @classmethod
    def calculate_progress(cls, employee: Employee, today: Optional[date] = None) -> RankProgress:
        today = today or date.today()
        join = datetime.strptime(employee.join_date, "%Y-%m-%d").date()
        days_employed = max(0, (today - join).days)

        display_rank = min(employee.job_role, MAX_RANK) if employee.job_role >= 1 else 1
        eligible = cls.eligible_rank_by_days(days_employed)

        steps: List[RankStep] = []
        for rank in range(1, MAX_RANK + 1):
            min_days = cls.cumulative_days_for_rank(rank)
            reached = days_employed >= min_days
            remaining = 0 if reached else min_days - days_employed
            steps.append(
                RankStep(
                    rank=rank,
                    name=get_rank_name(rank),
                    min_days=min_days,
                    reached=reached,
                    days_remaining=remaining,
                )
            )

        segments: List[RankSegment] = []
        green_total = 0
        red_total = 0
        for from_rank in range(1, 6):
            to_rank = from_rank + 1
            required = RANK_PROMOTION_DAYS[to_rank]
            passed, remaining = cls._segment_progress(days_employed, from_rank, to_rank)
            is_green = to_rank <= display_rank
            if is_green:
                green_total += passed
            else:
                red_total += remaining
            segments.append(
                RankSegment(
                    from_rank=from_rank,
                    to_rank=to_rank,
                    required_days=required,
                    days_passed=passed,
                    days_remaining=remaining,
                    is_green=is_green,
                )
            )

        next_rank = display_rank + 1 if display_rank < MAX_RANK else None
        days_until_next = (
            cls.days_until_rank(days_employed, next_rank) if next_rank else 0
        )

        return RankProgress(
            employee_name=employee.name,
            join_date=join,
            days_employed=days_employed,
            current_rank=display_rank,
            current_rank_name=get_rank_name(employee.job_role),
            eligible_rank=eligible,
            eligible_rank_name=get_rank_name(eligible),
            next_rank=next_rank,
            days_until_next=days_until_next,
            green_days_passed=green_total,
            red_days_remaining=red_total,
            steps=steps,
            segments=segments,
        )

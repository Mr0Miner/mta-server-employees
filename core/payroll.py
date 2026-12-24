"""Payroll (حقوق) rules — pure logic with no UI, database or browser access.

All money values are whole numbers in the app's configured currency unit.
Counts (activity panel, mini RP, GST, shifts, AFDBL) are whole numbers too.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List

# The leader (rank 9) is excluded from payroll entirely.
LEADER_RANK = 9
# Ranks that receive payroll (1..8).
PAYABLE_RANKS = tuple(range(1, LEADER_RANK))
# How many members are highlighted at the top of the final list.
TOP_N = 3

# Per-unit rate keys stored in settings (``AppSettings.payroll``).
RATE_KEYS = ("shift_amount", "mini_rp_amount", "gst_amount", "afdbl_amount")
# Count fields entered per member (activity panel is informational only).
COUNT_FIELDS = ("activity_panel", "mini_rp", "gst", "shifts", "afdbl")

DEFAULT_PAYROLL_SETTINGS: Dict[str, Any] = {
    "shift_amount": 0,
    "mini_rp_amount": 0,
    "gst_amount": 0,
    "afdbl_amount": 0,
    "fixed_salaries": {str(rank): 0 for rank in PAYABLE_RANKS},
    "activity_url": "",
}

_DIGIT_MAP = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)
_THOUSANDS = (",", "٬", "،", " ", "\u200c")


def parse_count(text: Any) -> int:
    """Parse a user-entered whole number (Persian/Arabic digits and separators allowed).

    Raises ``ValueError`` for empty, negative, decimal or non-numeric input.
    """
    raw = "" if text is None else str(text)
    cleaned = raw.translate(_DIGIT_MAP)
    for sep in _THOUSANDS:
        cleaned = cleaned.replace(sep, "")
    cleaned = cleaned.strip()
    if not cleaned or not cleaned.isdigit():
        raise ValueError(f"not a whole number: {raw!r}")
    return int(cleaned)


def _lenient_int(value: Any, default: int = 0) -> int:
    """Settings-file values: anything unusable falls back to ``default``."""
    if isinstance(value, bool):
        return default
    try:
        number = int(str(value).translate(_DIGIT_MAP).replace(",", "").strip())
    except (TypeError, ValueError):
        return default
    return max(0, number)


def normalize_payroll_settings(raw: Any) -> Dict[str, Any]:
    """Return a clean payroll-settings dict, filling any missing or invalid value."""
    data = raw if isinstance(raw, dict) else {}
    out: Dict[str, Any] = {}
    for key in RATE_KEYS:
        out[key] = _lenient_int(data.get(key))

    fixed_raw = data.get("fixed_salaries")
    if not isinstance(fixed_raw, dict):
        fixed_raw = {}
    out["fixed_salaries"] = {
        str(rank): _lenient_int(fixed_raw.get(str(rank), fixed_raw.get(rank)))
        for rank in PAYABLE_RANKS
    }

    url = data.get("activity_url")
    out["activity_url"] = url.strip()[:500] if isinstance(url, str) else ""
    return out


def fixed_salary_for(settings: Dict[str, Any], rank: int) -> int:
    """Fixed salary of a rank. The leader and unknown ranks receive nothing."""
    if rank not in PAYABLE_RANKS:
        return 0
    return int(settings.get("fixed_salaries", {}).get(str(rank), 0))


@dataclass(frozen=True)
class PayrollInput:
    """Activity data entered for one member."""

    activity_panel: int = 0
    mini_rp: int = 0
    gst: int = 0
    shifts: int = 0
    afdbl: int = 0


@dataclass(frozen=True)
class PayrollResult:
    """Full calculated payroll for one member (all money in configured units)."""

    activity_panel: int
    mini_rp: int
    gst: int
    shifts: int
    afdbl: int
    shifts_pay: int
    mini_rp_pay: int
    gst_pay: int
    afdbl_pay: int
    calculated: int
    fixed: int
    total: int


@dataclass(frozen=True)
class PayrollRow:
    """One line of the final list."""

    employee_id: int
    name: str
    rank: int
    result: PayrollResult


def calculate(values: PayrollInput, settings: Dict[str, Any], fixed: int) -> PayrollResult:
    """Apply the configured rates to ``values`` and add the fixed salary."""
    shifts_pay = values.shifts * int(settings["shift_amount"])
    mini_rp_pay = values.mini_rp * int(settings["mini_rp_amount"])
    gst_pay = values.gst * int(settings["gst_amount"])
    afdbl_pay = values.afdbl * int(settings["afdbl_amount"])
    calculated = shifts_pay + mini_rp_pay + gst_pay + afdbl_pay
    return PayrollResult(
        activity_panel=values.activity_panel,
        mini_rp=values.mini_rp,
        gst=values.gst,
        shifts=values.shifts,
        afdbl=values.afdbl,
        shifts_pay=shifts_pay,
        mini_rp_pay=mini_rp_pay,
        gst_pay=gst_pay,
        afdbl_pay=afdbl_pay,
        calculated=calculated,
        fixed=int(fixed),
        total=calculated + int(fixed),
    )


def sort_rows(rows: Iterable[PayrollRow]) -> List[PayrollRow]:
    """Final-list order: highest total first, then name."""
    return sorted(rows, key=lambda r: (-r.result.total, r.name.casefold()))


def top_members(rows: Iterable[PayrollRow], n: int = TOP_N) -> List[PayrollRow]:
    """The ``n`` members with the highest final total (leader already excluded)."""
    return sort_rows([r for r in rows if r.rank != LEADER_RANK])[:n]


def format_amount(value: int) -> str:
    """Thousands-separated display of a whole-number amount (e.g. 1,250,000)."""
    return f"{int(value):,}"

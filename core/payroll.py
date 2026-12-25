"""Payroll (حقوق) rules — pure logic with no UI, database or browser access.

All money values are whole numbers in the app's configured currency unit.

The activity panel (پنل اکتیویتی) is not a single number: the site shows one row per
day with six categories for the selected range (7 days by default). It is stored as
the list of daily rows and summarised into per-category totals.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

# The leader (rank 9) is excluded from payroll entirely.
LEADER_RANK = 9
# Ranks that receive payroll (1..8).
PAYABLE_RANKS = tuple(range(1, LEADER_RANK))
# How many members are highlighted at the top of the final list.
TOP_N = 3

# Per-unit rate keys stored in settings (``AppSettings.payroll``).
RATE_KEYS = ("shift_amount", "mini_rp_amount", "gst_amount", "fw_amount")
# Count fields entered per member for payroll.
COUNT_FIELDS = ("mini_rp", "gst", "shifts", "fw")

# Activity panel categories, in the order the site shows them. The keys are
# internal; the labels are the site's own column names.
ACTIVITY_LABELS: Dict[str, str] = {
    "duty": "Faction Duty Time",
    "accept": "Accept Service",
    "revive": "Revive Other Player",
    "heal": "Heal Other Player",
    "op_ambulance": "OP Ambulance",
    "tasfie": "Tasfie Other Player",
}
ACTIVITY_KEYS = tuple(ACTIVITY_LABELS)

DEFAULT_PAYROLL_SETTINGS: Dict[str, Any] = {
    "shift_amount": 0,
    "mini_rp_amount": 0,
    "gst_amount": 0,
    "fw_amount": 0,
    "fixed_salaries": {str(rank): 0 for rank in PAYABLE_RANKS},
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


def parse_site_number(text: Any) -> int:
    """A cell from the activity table: "-" (or blank) means 0."""
    raw = "" if text is None else str(text).strip()
    if raw in ("", "-", "—", "–"):
        return 0
    return parse_count(raw)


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
    return out


def fixed_salary_for(settings: Dict[str, Any], rank: int) -> int:
    """Fixed salary of a rank. The leader and unknown ranks receive nothing."""
    if rank not in PAYABLE_RANKS:
        return 0
    return int(settings.get("fixed_salaries", {}).get(str(rank), 0))


# ---------------------------------------------------------------------------
# Activity panel
# ---------------------------------------------------------------------------

_HEADER_TO_KEY = {label.casefold(): key for key, label in ACTIVITY_LABELS.items()}


def parse_activity_rows(rows: Sequence[Sequence[str]]) -> List[Dict[str, Any]]:
    """Turn the panel table (header row + one row per day) into daily records.

    Columns are matched by the site's header names. If no header matches, the
    six categories are taken by position after the date column. Rows whose
    numbers cannot be read are skipped; the date column is kept as shown.
    """
    if not rows:
        return []

    column_keys: Optional[List[Optional[str]]] = None
    data_rows: List[Sequence[str]] = []
    for row in rows:
        cells = [str(c or "").strip() for c in row]
        if column_keys is None and any(c.casefold() in _HEADER_TO_KEY for c in cells):
            column_keys = [_HEADER_TO_KEY.get(c.casefold()) for c in cells]
            continue
        if column_keys is None and cells and cells[0].startswith("تاریخ"):
            # Header row that does not name the categories: positional mapping.
            column_keys = [None] + list(ACTIVITY_KEYS)
            continue
        if cells and cells[0]:
            data_rows.append(cells)

    if column_keys is None:
        column_keys = [None] + list(ACTIVITY_KEYS)

    days: List[Dict[str, Any]] = []
    for cells in data_rows:
        record: Dict[str, Any] = {"date": cells[0]}
        ok = True
        for index, key in enumerate(column_keys):
            if key is None or index >= len(cells):
                continue
            try:
                record[key] = parse_site_number(cells[index])
            except ValueError:
                ok = False
                break
        if not ok or any(key not in record for key in ACTIVITY_KEYS):
            continue
        days.append(record)
    return days


def activity_totals(activity: Optional[Dict[str, Any]]) -> Dict[str, int]:
    """Per-category totals for a member's stored activity.

    Fetched daily rows take precedence; otherwise the manually entered totals
    are used; otherwise every category is 0.
    """
    totals = {key: 0 for key in ACTIVITY_KEYS}
    if not isinstance(activity, dict):
        return totals
    days = activity.get("days") or []
    if days:
        for record in days:
            for key in ACTIVITY_KEYS:
                totals[key] += int(record.get(key, 0) or 0)
        return totals
    manual = activity.get("manual") or {}
    for key in ACTIVITY_KEYS:
        totals[key] = int(manual.get(key, 0) or 0)
    return totals


def make_activity(days: Optional[List[Dict[str, Any]]] = None,
                  manual: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """Build the stored activity payload."""
    clean_manual = None
    if manual is not None:
        clean_manual = {key: int(manual.get(key, 0) or 0) for key in ACTIVITY_KEYS}
    return {"days": list(days or []), "manual": clean_manual}


# ---------------------------------------------------------------------------
# Calculation
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PayrollInput:
    """Values entered for one member: payroll counts plus the activity payload."""

    mini_rp: int = 0
    gst: int = 0
    shifts: int = 0
    fw: int = 0
    activity: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PayrollResult:
    """Full calculated payroll for one member (all money in configured units)."""

    mini_rp: int
    gst: int
    shifts: int
    fw: int
    shifts_pay: int
    mini_rp_pay: int
    gst_pay: int
    fw_pay: int
    calculated: int
    fixed: int
    total: int
    activity: Dict[str, int] = field(default_factory=dict)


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
    fw_pay = values.fw * int(settings["fw_amount"])
    calculated = shifts_pay + mini_rp_pay + gst_pay + fw_pay
    return PayrollResult(
        mini_rp=values.mini_rp,
        gst=values.gst,
        shifts=values.shifts,
        fw=values.fw,
        shifts_pay=shifts_pay,
        mini_rp_pay=mini_rp_pay,
        gst_pay=gst_pay,
        fw_pay=fw_pay,
        calculated=calculated,
        fixed=int(fixed),
        total=calculated + int(fixed),
        activity=activity_totals(values.activity),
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


def format_activity_summary(totals: Dict[str, int]) -> str:
    """Compact one-line summary of the activity totals for the final list."""
    short = {
        "duty": "Duty", "accept": "Accept", "revive": "Revive",
        "heal": "Heal", "op_ambulance": "OP", "tasfie": "Tasfie",
    }
    return " · ".join(f"{short[k]} {format_amount(totals.get(k, 0))}" for k in ACTIVITY_KEYS)

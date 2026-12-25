"""Payroll (حقوق) rules — pure logic with no UI, database or browser access.

All money values are whole numbers in the app's configured currency unit.

Activity panel (پنل اکتیویتی)
    The site shows one row per day with six categories. The app keeps the rows
    and shows totals for a 7-day period. By default the period ends on the most
    recent Tuesday (configurable), so «از سه‌شنبه تا چهارشنبهٔ هفتهٔ قبل» is
    the window used. The user can switch a member to manual mode and edit the
    day rows directly.

FW
    Each FW lowers the member's calculated salary by ``fw_percent`` (10 by
    default) of that calculated salary. At most ``FW_MAX`` (5) FW are counted.
    The fixed salary is not reduced.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from core.jalali import parse_site_date

# The leader (rank 9) is excluded from payroll entirely.
LEADER_RANK = 9
# Ranks that receive payroll (1..8).
PAYABLE_RANKS = tuple(range(1, LEADER_RANK))
# How many members are highlighted at the top of the final list.
TOP_N = 3

# Shift types paid in payroll. Each has its own count and rate. (LV is payroll-only;
# core.constants.SHIFT_TYPES, which the shift log uses, is unchanged.)
SHIFT_FIELDS = ("shifts_revive", "shifts_paziresh", "shifts_havaee", "shifts_lv")
# RP comes in three kinds (15, 30 and 60 minutes), each with its own rate.
RP_FIELDS = ("rp_15", "rp_30", "rp_60")
# Mini RP comes in two kinds (15 and 30), each with its own rate.
MINI_FIELDS = ("mini_rp_15", "mini_rp_30")
GST_FIELD = "gst"
FW_FIELD = "fw"
# Count fields entered per member for payroll.
COUNT_FIELDS = SHIFT_FIELDS + RP_FIELDS + MINI_FIELDS + (GST_FIELD, FW_FIELD)
# Per-unit money rate (settings key) for each count field that has one. FW is
# a percentage deduction instead and is handled separately.
RATE_FOR_FIELD = {
    "shifts_revive": "shift_revive_amount",
    "shifts_paziresh": "shift_paziresh_amount",
    "shifts_havaee": "shift_havaee_amount",
    "shifts_lv": "shift_lv_amount",
    "rp_15": "rp_15_amount",
    "rp_30": "rp_30_amount",
    "rp_60": "rp_60_amount",
    "mini_rp_15": "mini_rp_15_amount",
    "mini_rp_30": "mini_rp_30_amount",
    GST_FIELD: "gst_amount",
}
RATE_KEYS = tuple(RATE_FOR_FIELD.values())
# Key of the pay line that holds the activity panel's money (not a count).
ACTIVITY_PAY_KEY = "activity"
# Settings key holding the price of each activity column (per point).
ACTIVITY_PRICES_KEY = "activity_prices"
FW_MAX = 5
DEFAULT_FW_PERCENT = 10
FW_PERCENT_KEY = "fw_percent"

# Activity period: weekday (Python numbering, Monday=0) on which the 7-day window ends.
PERIOD_END_KEY = "activity_period_end"
DEFAULT_PERIOD_END_WEEKDAY = 1  # Tuesday
PERIOD_DAYS = 7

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
    **{key: 0 for key in RATE_KEYS},
    FW_PERCENT_KEY: DEFAULT_FW_PERCENT,
    PERIOD_END_KEY: DEFAULT_PERIOD_END_WEEKDAY,
    ACTIVITY_PRICES_KEY: {key: 0 for key in ACTIVITY_KEYS},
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
    """A cell from the activity table: \"-\" (or blank) means 0."""
    raw = "" if text is None else str(text).strip()
    if raw in ("", "-", "—", "–"):
        return 0
    return parse_count(raw)


def _lenient_int(value: Any, default: int = 0) -> int:
    """Settings-file values: anything unusable falls back to ``default``."""
    if isinstance(value, bool) or value is None:
        return default
    try:
        number = int(str(value).translate(_DIGIT_MAP).replace(",", "").strip())
    except (TypeError, ValueError):
        return default
    return max(0, number)


_LEGACY_SHIFT_KEYS = ("shift_revive_amount", "shift_paziresh_amount", "shift_havaee_amount")


def normalize_payroll_settings(raw: Any) -> Dict[str, Any]:
    """Return a clean payroll-settings dict, filling any missing or invalid value."""
    data = raw if isinstance(raw, dict) else {}
    out: Dict[str, Any] = {}
    for key in RATE_KEYS:
        value = data.get(key)
        # Earlier builds had one shared shift rate, one RP rate and one mini RP
        # rate. Use them for the new keys that are not set yet.
        # The old shared shift rate covered only Revive, Paziresh and Havaee (not LV).
        if value is None and key in _LEGACY_SHIFT_KEYS and "shift_amount" in data:
            value = data.get("shift_amount")
        if value is None and key.startswith("rp_") and "rp_amount" in data:
            value = data.get("rp_amount")
        if value is None and key.startswith("mini_rp_") and "mini_rp_amount" in data:
            value = data.get("mini_rp_amount")
        out[key] = _lenient_int(value)

    prices_raw = data.get(ACTIVITY_PRICES_KEY)
    if not isinstance(prices_raw, dict):
        prices_raw = {}
    out[ACTIVITY_PRICES_KEY] = {key: _lenient_int(prices_raw.get(key)) for key in ACTIVITY_KEYS}

    out[FW_PERCENT_KEY] = min(100, _lenient_int(data.get(FW_PERCENT_KEY), DEFAULT_FW_PERCENT))
    period_end = _lenient_int(data.get(PERIOD_END_KEY), DEFAULT_PERIOD_END_WEEKDAY)
    out[PERIOD_END_KEY] = period_end if period_end <= 6 else DEFAULT_PERIOD_END_WEEKDAY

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
# Activity period
# ---------------------------------------------------------------------------

def period_for(today: date, end_weekday: int = DEFAULT_PERIOD_END_WEEKDAY) -> Tuple[date, date]:
    """The 7-day window ending on the most recent ``end_weekday`` (on or before today).

    With today = Thursday and the default Tuesday, this is Wednesday of the
    previous week through that Tuesday.
    """
    end = today.fromordinal(today.toordinal() - ((today.weekday() - end_weekday) % 7))
    start = end.fromordinal(end.toordinal() - (PERIOD_DAYS - 1))
    return start, end


def period_payload(start: date, end: date) -> Dict[str, str]:
    return {"start": start.isoformat(), "end": end.isoformat()}


def _period_from(activity: Dict[str, Any]) -> Optional[Tuple[date, date]]:
    raw = activity.get("period")
    if not isinstance(raw, dict):
        return None
    try:
        return date.fromisoformat(str(raw["start"])), date.fromisoformat(str(raw["end"]))
    except (KeyError, TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Activity panel
# ---------------------------------------------------------------------------

_HEADER_TO_KEY = {label.casefold(): key for key, label in ACTIVITY_LABELS.items()}


def parse_activity_rows(rows: Sequence[Sequence[str]]) -> List[Dict[str, Any]]:
    """Turn the panel table (header row + one row per day) into daily records.

    Columns are matched by the site's header names. If no header matches, the
    six categories are taken by position after the date column. Dates are kept
    as ISO (``YYYY-MM-DD``) when they can be read, otherwise as shown. Rows
    whose numbers cannot be read are skipped.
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
            column_keys = [None] + list(ACTIVITY_KEYS)
            continue
        if cells and cells[0]:
            data_rows.append(cells)

    if column_keys is None:
        column_keys = [None] + list(ACTIVITY_KEYS)

    days: List[Dict[str, Any]] = []
    for cells in data_rows:
        parsed_date = parse_site_date(cells[0])
        record: Dict[str, Any] = {
            "date": parsed_date.isoformat() if parsed_date else cells[0],
        }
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


def _record_date(record: Dict[str, Any]) -> Optional[date]:
    try:
        return date.fromisoformat(str(record.get("date", "")))
    except ValueError:
        return None


def activity_days(activity: Optional[Dict[str, Any]], today: Optional[date] = None,
                  end_weekday: int = DEFAULT_PERIOD_END_WEEKDAY) -> List[Dict[str, Any]]:
    """The day rows that count for a member.

    * manual mode: every manual row (the user chose them).
    * auto mode: the fetched rows inside the period. A stored period (saved with
      the entry) is used so the numbers do not move later; otherwise the period
      is the current one.
    """
    if not isinstance(activity, dict):
        return []
    if activity.get("mode") == "manual":
        return [dict(r) for r in (activity.get("manual_days") or []) if isinstance(r, dict)]

    fetched = [r for r in (activity.get("days") or []) if isinstance(r, dict)]
    window = _period_from(activity)
    if window is None:
        window = period_for(today or date.today(), end_weekday)
    start, end = window
    rows = []
    for record in fetched:
        day = _record_date(record)
        if day is not None and start <= day <= end:
            rows.append(record)
    return rows


def activity_totals(activity: Optional[Dict[str, Any]], today: Optional[date] = None,
                    end_weekday: int = DEFAULT_PERIOD_END_WEEKDAY) -> Dict[str, int]:
    """Per-category totals of the rows that count (see ``activity_days``).

    Entries saved by earlier builds with only manual totals keep those totals.
    """
    totals = {key: 0 for key in ACTIVITY_KEYS}
    if not isinstance(activity, dict):
        return totals
    rows = activity_days(activity, today, end_weekday)
    if not rows and not activity.get("days") and not activity.get("manual_days"):
        legacy = activity.get("manual") or {}
        for key in ACTIVITY_KEYS:
            totals[key] = int(legacy.get(key, 0) or 0)
        return totals
    for record in rows:
        for key in ACTIVITY_KEYS:
            totals[key] += int(record.get(key, 0) or 0)
    return totals


def make_activity(days: Optional[List[Dict[str, Any]]] = None,
                  manual_days: Optional[List[Dict[str, Any]]] = None,
                  mode: str = "auto",
                  period: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Build the stored activity payload.

    ``days``: rows fetched from the site. ``manual_days``: rows the user typed.
    ``period``: the window shown when saving in auto mode (kept so totals stay fixed).
    """
    return {
        "mode": "manual" if mode == "manual" else "auto",
        "days": [dict(r) for r in (days or [])],
        "manual_days": [dict(r) for r in (manual_days or [])],
        "period": dict(period) if period else None,
    }


# ---------------------------------------------------------------------------
# Calculation
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PayrollInput:
    """Values entered for one member: payroll counts plus the activity payload."""

    counts: Dict[str, int] = field(default_factory=dict)
    activity: Dict[str, Any] = field(default_factory=dict)

    def count(self, name: str) -> int:
        return int(self.counts.get(name, 0) or 0)


@dataclass(frozen=True)
class PayrollResult:
    """Full calculated payroll for one member (all money in configured units).

    ``pays[\"fw\"]`` is the deduction as a negative number.
    """

    counts: Dict[str, int]
    pays: Dict[str, int]
    calculated: int
    fixed: int
    total: int
    activity: Dict[str, int] = field(default_factory=dict)

    @property
    def shifts_total(self) -> int:
        return sum(self.counts[f] for f in SHIFT_FIELDS)

    @property
    def shifts_pay(self) -> int:
        return sum(self.pays[f] for f in SHIFT_FIELDS)

    @property
    def activity_pay(self) -> int:
        return int(self.pays.get(ACTIVITY_PAY_KEY, 0))

    @property
    def fw_deduction(self) -> int:
        return -int(self.pays.get(FW_FIELD, 0))


@dataclass(frozen=True)
class PayrollRow:
    """One line of the final list."""

    employee_id: int
    name: str
    rank: int
    result: PayrollResult


def fw_deduction(base: int, fw_count: int, fw_percent: int) -> int:
    """Deduction for ``fw_count`` FW: ``fw_percent`` % of ``base`` per FW, rounded half up.

    The count is capped at ``FW_MAX``; the deduction never exceeds ``base``.
    """
    count = max(0, min(int(fw_count), FW_MAX))
    percent = max(0, int(fw_percent)) * count
    deduction = (base * percent + 50) // 100
    return min(deduction, base)


def calculate(values: PayrollInput, settings: Dict[str, Any], fixed: int,
              today: Optional[date] = None) -> PayrollResult:
    """Apply each rate, add the activity panel's priced points, deduct FW, add the fixed salary.

    The calculated salary is the sum of every earned pay line (counts × rates, plus
    the activity pay), minus the FW reduction. The fixed salary is added on top.
    """
    counts = {f: values.count(f) for f in COUNT_FIELDS}
    pays: Dict[str, int] = {f: counts[f] * int(settings[RATE_FOR_FIELD[f]]) for f in RATE_FOR_FIELD}
    end_weekday = int(settings.get(PERIOD_END_KEY, DEFAULT_PERIOD_END_WEEKDAY))
    totals = activity_totals(values.activity, today, end_weekday)
    prices = settings.get(ACTIVITY_PRICES_KEY) or {}
    pays[ACTIVITY_PAY_KEY] = sum(totals[k] * int(prices.get(k, 0) or 0) for k in ACTIVITY_KEYS)

    base = sum(pays.values())
    deduction = fw_deduction(base, counts[FW_FIELD], int(settings.get(FW_PERCENT_KEY, DEFAULT_FW_PERCENT)))
    pays[FW_FIELD] = -deduction
    calculated = base - deduction
    return PayrollResult(
        counts=counts,
        pays=pays,
        calculated=calculated,
        fixed=int(fixed),
        total=calculated + int(fixed),
        activity=totals,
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


def format_shift_summary(counts: Dict[str, int]) -> str:
    """Compact shift counts for the final list: R (Revive) · P (Paziresh) · H (Havaee) · LV."""
    return " · ".join(
        f"{letter} {format_amount(counts.get(field, 0))}"
        for letter, field in (("R", "shifts_revive"), ("P", "shifts_paziresh"),
                              ("H", "shifts_havaee"), ("LV", "shifts_lv"))
    )


def format_activity_summary(totals: Dict[str, int]) -> str:
    """Compact one-line summary of the activity totals for the final list."""
    short = {
        "duty": "Duty", "accept": "Accept", "revive": "Revive",
        "heal": "Heal", "op_ambulance": "OP", "tasfie": "Tasfie",
    }
    return " · ".join(f"{short[k]} {format_amount(totals.get(k, 0))}" for k in ACTIVITY_KEYS)

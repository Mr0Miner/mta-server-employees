"""Persian (Jalali / شمسی) calendar helpers for the payroll activity panel.

The site shows its daily table with Persian dates such as «۴ دی ۱۴۰۵ (امروز)».
Everything here is pure: no UI, database or network access.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Optional, Tuple

PERSIAN_MONTHS = (
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
)

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_CHAR_FIX = str.maketrans({"ي": "ی", "ك": "ک", "\u200c": " ", "\u200f": " ", "\u200e": " "})
_MONTH_INDEX = {name: index + 1 for index, name in enumerate(PERSIAN_MONTHS)}
_TEXT_DATE_RE = re.compile(r"(\d{1,2})\s+(\S+)\s+(\d{4})")
_SLASH_DATE_RE = re.compile(r"(\d{4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})")


def _gregorian_to_jalali_tuple(gd: date) -> Tuple[int, int, int]:
    g_days = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy, gm, gday = gd.year, gd.month, gd.day
    gy2 = gy + 1 if gm > 2 else gy
    days = (355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100
            + (gy2 + 399) // 400 + gday + g_days[gm - 1])
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + days % 31
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + (days - 186) % 30
    return jy, jm, jd


def gregorian_to_jalali(gd: date) -> Tuple[int, int, int]:
    """Return ``(year, month, day)`` in the Persian calendar."""
    return _gregorian_to_jalali_tuple(gd)


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> date:
    """Convert a Persian date to a Gregorian ``date``.

    The conversion is monotonic, so a binary search over the Gregorian dates
    that straddle the year finds the exact day. Raises ``ValueError`` for
    impossible Persian dates.
    """
    if not (1 <= jm <= 12 and 1 <= jd <= 31):
        raise ValueError("invalid Persian date")
    target = (jy, jm, jd)
    low = date(jy + 621, 1, 1) - timedelta(days=2)
    high = date(jy + 622, 12, 31) + timedelta(days=2)
    while low < high:
        mid = low + (high - low) // 2
        if _gregorian_to_jalali_tuple(mid) < target:
            low = mid + timedelta(days=1)
        else:
            high = mid
    if _gregorian_to_jalali_tuple(low) != target:
        raise ValueError("invalid Persian date")
    return low


def _normalize(text: str) -> str:
    return str(text or "").translate(_DIGITS).translate(_CHAR_FIX)


def parse_site_date(text: str) -> Optional[date]:
    """Read a date from a site cell or a typed value.

    Accepts «۴ دی ۱۴۰۵», «۴ دی ۱۴۰۵ (امروز)», «1405/10/04», «1405-10-04» and the
    ISO form «2026-12-25». Returns ``None`` when no date can be read.
    """
    cleaned = _normalize(text)
    cleaned = re.sub(r"\(.*?\)", " ", cleaned).strip()
    if not cleaned:
        return None
    iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", cleaned)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    slash = _SLASH_DATE_RE.search(cleaned)
    if slash:
        try:
            return jalali_to_gregorian(int(slash.group(1)), int(slash.group(2)), int(slash.group(3)))
        except ValueError:
            return None
    named = _TEXT_DATE_RE.search(cleaned)
    if named and named.group(2) in _MONTH_INDEX:
        try:
            return jalali_to_gregorian(int(named.group(3)), _MONTH_INDEX[named.group(2)],
                                       int(named.group(1)))
        except ValueError:
            return None
    return None


def format_jalali(gd: date) -> str:
    """Display form: «۴ دی ۱۴۰۵» (Persian digits)."""
    jy, jm, jd = gregorian_to_jalali(gd)
    text = f"{jd} {PERSIAN_MONTHS[jm - 1]} {jy}"
    return text.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def format_jalali_input(gd: date) -> str:
    """Typed form for the editor: «1405/10/04»."""
    jy, jm, jd = gregorian_to_jalali(gd)
    return f"{jy}/{jm:02d}/{jd:02d}"

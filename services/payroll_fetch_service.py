"""Auto-fetch a member's payroll numbers from the website (best effort).

The website has no direct link to a member's activity data. The fetch therefore:

1. opens the members list in the internal browser (the same profile Auto-Sync
   uses, so a login made there is reused; if not logged in the user logs in in
   that window, as with Auto-Sync),
2. finds the member's card by RSID digits,
3. opens the member's inspect/details view (or the card itself),
4. reads the labelled numbers from the card and the opened view.

Nothing here is required for manual entry: anything that cannot be read stays
empty for the user to type.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

from core.payroll import COUNT_FIELDS, parse_count
from services.auto_sync_service import fa_to_en

_SEP = r"[\s\u200c\-_]*"  # spaces, ZWNJ (نیم‌فاصله), hyphen or underscore between words


def _phrase(*words: str) -> str:
    return _SEP.join(re.escape(w) for w in words)


# Label patterns per field. Each must be followed (within a short gap) by a number.
_LABELS: Dict[str, str] = {
    "activity_panel": r"(?:" + _phrase("پنل", "اکتیویتی") + "|" + _phrase("اکتیویتی") + "|" + _phrase("activity") + ")",
    "mini_rp": r"(?:" + _phrase("مینی", "آرپی") + "|" + _phrase("mini", "rp") + ")",
    "gst": r"(?:" + _phrase("جی", "اس", "تی") + "|" + _phrase("gst") + ")",
    "shifts": r"(?:" + _phrase("شیفت", "ها") + "|" + _phrase("شیفت") + "|" + _phrase("shifts") + "|" + _phrase("shift") + ")",
    # "FW", "FW Count (Tedad Fw)" as used on the kick form, or "تعداد FW".
    "fw": r"(?:\bFW\b|\btedad\s*fw\b|تعداد\s*FW)(?:[ \t]*(?:count|\(?tedad\s*fw\)?))*",
}

_NUMBER = r"([0-9۰-۹٠-٩]+(?:[,٬،][0-9۰-۹٠-٩]{3})*)"
_GAP = r"[^\w\n]{0,12}"  # punctuation/space only (e.g. ':' or ' : ')

_PATTERNS = {
    key: re.compile(label + _GAP + _NUMBER, re.IGNORECASE)
    for key, label in _LABELS.items()
}

# Card / button selectors (same family Auto-Sync uses for the members list).
_CARD_SELECTORS = (
    "div.grid.gap-3.p-4 > div",
    "div.p-4.pt-0 > div > div",
    "main .card div.p-4.pt-0 > div",
)
# Text of the control that opens a member's inspect details.
_INSPECT_RE = re.compile(r"inspect|اینسپکت|بازرسی|جزئیات|details", re.IGNORECASE)


def parse_activity_text(text: str) -> Dict[str, int]:
    """Extract the labelled numbers from plain page text.

    Only fields whose label is followed by a number are returned. Missing fields
    are simply absent from the result.
    """
    found: Dict[str, int] = {}
    if not text:
        return found
    flat = re.sub(r"[ \t\r\f\v]+", " ", text)
    for key in COUNT_FIELDS:
        match = _PATTERNS[key].search(flat)
        if not match:
            continue
        try:
            found[key] = parse_count(match.group(1))
        except ValueError:
            continue
    return found


def _digit_runs(text: str) -> set:
    return set(re.findall(r"\d+", fa_to_en(text or "")))


def pick_card_index(card_texts: Sequence[str], referral: str) -> Optional[int]:
    """Index of the first card that contains the member's RSID digits.

    The longest digit run of the referral is the key, so "RSID 12345" matches a
    card showing "12345" but not one showing "123456".
    """
    runs = _digit_runs(referral)
    if runs:
        key = max(runs, key=len)
        for index, text in enumerate(card_texts):
            if key in _digit_runs(text):
                return index
        return None
    wanted = " ".join((referral or "").split()).casefold()
    if not wanted:
        return None
    for index, text in enumerate(card_texts):
        if wanted in " ".join((text or "").split()).casefold():
            return index
    return None


@dataclass
class FetchResult:
    values: Dict[str, int] = field(default_factory=dict)
    missing: List[str] = field(default_factory=list)
    # Empty when values were read. Otherwise a short code the UI localizes:
    # not_found, login, browser, none, cancelled.
    error: str = ""


def _read_member(page, context, referral: str, timeout_ms: int, log: Callable[[str], None]) -> FetchResult:
    """Find the member's card on the members page and read its numbers."""
    from services.auto_sync_service import AutoSyncCancelled, _is_closed, _is_closed_error

    missing_all = list(COUNT_FIELDS)

    # 1. Locate the card list.
    card_list = None
    card_texts: List[str] = []
    for selector in _CARD_SELECTORS:
        locator = page.locator(selector)
        try:
            count = locator.count()
        except Exception as exc:
            if _is_closed_error(exc) or _is_closed(page, context):
                raise AutoSyncCancelled("Browser was closed.") from exc
            continue
        if count:
            card_list = locator
            for i in range(count):
                try:
                    card_texts.append(locator.nth(i).inner_text(timeout=2000) or "")
                except Exception:
                    card_texts.append("")
            break
    if card_list is None:
        log("Members list not found on the page.")
        return FetchResult(missing=missing_all, error="not_found")

    index = pick_card_index(card_texts, referral)
    if index is None:
        log("Member's RSID was not found in the members list.")
        return FetchResult(missing=missing_all, error="not_found")

    # 2. Numbers visible on the card itself.
    values: Dict[str, int] = parse_activity_text(card_texts[index])
    card = card_list.nth(index)

    # 3. Open the inspect/details view: its control if present, else the card.
    try:
        control = card.locator("a, button").filter(has_text=_INSPECT_RE)
        target = control.first if control.count() else card
        target.click(timeout=3000)
        log("Opened the member's inspect view.")
    except Exception as exc:
        if _is_closed_error(exc) or _is_closed(page, context):
            raise AutoSyncCancelled("Browser was closed.") from exc
        log("Could not open the inspect view; reading the card only.")
    try:
        page.wait_for_timeout(2000)
    except Exception as exc:
        if _is_closed_error(exc) or _is_closed(page, context):
            raise AutoSyncCancelled("Browser was closed.") from exc

    # 4. Numbers on the opened view (page or dialog). These take precedence.
    try:
        page_text = page.evaluate("() => (document.body ? document.body.innerText : '')")
    except Exception as exc:
        if _is_closed_error(exc) or _is_closed(page, context):
            raise AutoSyncCancelled("Browser was closed.") from exc
        page_text = ""
    values.update(parse_activity_text(page_text))

    missing = [key for key in COUNT_FIELDS if key not in values]
    if not values:
        return FetchResult(values={}, missing=missing, error="none")
    return FetchResult(values=values, missing=missing, error="")


def fetch_member_activity(
    referral: str,
    on_log: Optional[Callable[[str], None]] = None,
    timeout_ms: int = 45000,
) -> FetchResult:
    """Open the members page in the internal browser and read one member's numbers."""
    from services.auto_sync_service import (
        TARGET_URL,
        AutoSyncCancelled,
        _get_browser_data_dir,
        _is_closed,
        _is_closed_error,
        _launch_persistent_context,
        _wait_for_login,
    )

    missing_all = list(COUNT_FIELDS)

    def _log(msg: str) -> None:
        if on_log:
            try:
                on_log(msg)
            except Exception:
                pass

    if not (referral or "").strip():
        return FetchResult(missing=missing_all, error="not_found")

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        return FetchResult(missing=missing_all, error="browser")

    data_dir = _get_browser_data_dir()
    try:
        os.makedirs(data_dir, exist_ok=True)
    except OSError:
        pass

    try:
        with sync_playwright() as pw:
            _log("Opening internal browser for payroll fetch…")
            try:
                context = _launch_persistent_context(pw, data_dir, on_log=_log)
            except Exception:
                return FetchResult(missing=missing_all, error="browser")
            try:
                page = context.pages[0] if context.pages else context.new_page()
                try:
                    page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=timeout_ms)
                except Exception as exc:
                    if _is_closed_error(exc) or _is_closed(page, context):
                        return FetchResult(missing=missing_all, error="cancelled")
                    _log(f"Navigation warning: {exc}")

                # Waits for the user to log in (same gate as Auto-Sync) and
                # brings the page back to the members list.
                _wait_for_login(page, context, on_log=_log, on_phase=lambda _p: None)
                return _read_member(page, context, referral, timeout_ms, _log)
            finally:
                try:
                    context.close()
                except Exception:
                    pass
    except AutoSyncCancelled:
        return FetchResult(missing=missing_all, error="cancelled")
    except Exception as exc:
        _log(f"Payroll fetch failed: {exc}")
        return FetchResult(missing=missing_all, error="browser")

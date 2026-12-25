"""Fetch a member's activity panel from the website (best effort).

The members list shows each member as a card. The card's activity button
("اکتیویتی بازی") opens the activity panel: one row per day for the selected
range, with six categories. This module:

1. opens the members list in the internal browser (the same profile Auto-Sync
   uses, so a login made there is reused; if not logged in the user logs in in
   that window, as with Auto-Sync),
2. finds the member's card by RSID digits,
3. clicks that card's activity button,
4. sets the range to 7 days and reads the daily table.

Nothing here is required for manual entry: when nothing can be read the
caller keeps the manual totals.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

from core.payroll import parse_activity_rows
from services.auto_sync_service import fa_to_en

# Card selectors (same family Auto-Sync uses for the members list).
_CARD_SELECTORS = (
    "div.group:has(button)",
    "div.grid.gap-3.p-4 > div",
    "div.p-4.pt-0 > div > div",
    "main .card div.p-4.pt-0 > div",
)
# Text of the control that opens the member's activity panel.
_ACTIVITY_BUTTON_RE = re.compile(r"اکتیویتی|activity", re.IGNORECASE)
# Range to read: the site's "۳۰ روز اخیر" option. The 7-day period is picked from
# these rows afterwards, so the period is always inside what was read.
_RANGE_VALUE = "30d"

# Extracts every row of the table that looks like the activity panel.
_JS_PANEL_ROWS = r"""
() => {
    const tables = Array.from(document.querySelectorAll('table'));
    for (const t of tables) {
        const rows = Array.from(t.querySelectorAll('tr')).map(
            tr => Array.from(tr.querySelectorAll('th, td')).map(c => (c.innerText || '').trim())
        );
        const looks = rows.some(r => r.some(c => /Faction Duty|Accept Service|Revive Other/i.test(c)));
        if (looks) return rows;
    }
    return [];
}
"""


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
class ActivityFetch:
    days: List[Dict] = field(default_factory=list)
    # Empty when the panel was read. Otherwise a short code the UI localizes:
    # not_found, no_button, login, browser, no_table, cancelled.
    error: str = ""


def read_panel_rows(rows: Sequence[Sequence[str]]) -> ActivityFetch:
    """Turn raw table rows into daily records (pure; used after the browser step)."""
    days = parse_activity_rows(rows)
    if not days:
        return ActivityFetch(days=[], error="no_table")
    return ActivityFetch(days=days, error="")


def _find_card(page, context, referral: str, log: Callable[[str], None]):
    """Return ``(card_locator)`` for the member, or an error code."""
    from services.auto_sync_service import AutoSyncCancelled, _is_closed, _is_closed_error

    for selector in _CARD_SELECTORS:
        locator = page.locator(selector)
        try:
            count = locator.count()
        except Exception as exc:
            if _is_closed_error(exc) or _is_closed(page, context):
                raise AutoSyncCancelled("Browser was closed.") from exc
            continue
        if not count:
            continue
        texts: List[str] = []
        for i in range(count):
            try:
                texts.append(locator.nth(i).inner_text(timeout=2000) or "")
            except Exception:
                texts.append("")
        index = pick_card_index(texts, referral)
        if index is not None:
            return locator.nth(index), None
        # Found cards but not this member: keep looking with other selectors
        # only if this one is clearly not the member list.
        if count > 1:
            break
    log("Member's card was not found in the members list.")
    return None, "not_found"


def _read_activity(page, context, referral: str, timeout_ms: int,
                   log: Callable[[str], None]) -> ActivityFetch:
    from services.auto_sync_service import AutoSyncCancelled, _is_closed, _is_closed_error

    def _guard(exc: Exception) -> None:
        if _is_closed_error(exc) or _is_closed(page, context):
            raise AutoSyncCancelled("Browser was closed.") from exc

    card, error = _find_card(page, context, referral, log)
    if error:
        return ActivityFetch(error=error)

    # The button lives inside the member's card.
    try:
        button = card.locator("button").filter(has_text=_ACTIVITY_BUTTON_RE)
        if not button.count():
            log("No activity button on this member's card.")
            return ActivityFetch(error="no_button")
        before = len(context.pages)
        button.first.click(timeout=3000)
        log("Opened the activity panel.")
    except Exception as exc:
        _guard(exc)
        return ActivityFetch(error="no_button")

    # The panel may open in this page (modal/section) or in a new tab.
    try:
        page.wait_for_timeout(1500)
        panel = context.pages[-1] if len(context.pages) > before else page
        panel.wait_for_selector("table", timeout=10000)
    except Exception as exc:
        _guard(exc)
        return ActivityFetch(error="no_table")

    # Select the 7-day range explicitly (the site default may differ).
    try:
        selects = panel.locator(f"select:has(option[value='{_RANGE_VALUE}'])")
        if selects.count():
            selects.first.select_option(_RANGE_VALUE)
            panel.wait_for_timeout(1500)
    except Exception as exc:
        _guard(exc)

    try:
        rows = panel.evaluate(_JS_PANEL_ROWS)
    except Exception as exc:
        _guard(exc)
        rows = []
    finally:
        if panel is not page:
            try:
                panel.close()
            except Exception:
                pass

    return read_panel_rows(rows or [])


def fetch_activity_panel(
    referral: str,
    on_log: Optional[Callable[[str], None]] = None,
    timeout_ms: int = 45000,
) -> ActivityFetch:
    """Open the members page in the internal browser and read one member's activity panel."""
    from services.auto_sync_service import (
        TARGET_URL,
        AutoSyncCancelled,
        _get_browser_data_dir,
        _is_closed,
        _is_closed_error,
        _launch_persistent_context,
        _wait_for_login,
    )

    def _log(msg: str) -> None:
        if on_log:
            try:
                on_log(msg)
            except Exception:
                pass

    if not (referral or "").strip():
        return ActivityFetch(error="not_found")

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        return ActivityFetch(error="browser")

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
                return ActivityFetch(error="browser")
            try:
                page = context.pages[0] if context.pages else context.new_page()
                try:
                    page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=timeout_ms)
                except Exception as exc:
                    if _is_closed_error(exc) or _is_closed(page, context):
                        return ActivityFetch(error="cancelled")
                    _log(f"Navigation warning: {exc}")

                # Waits for the user to log in (same gate as Auto-Sync) and
                # brings the page back to the members list.
                _wait_for_login(page, context, on_log=_log, on_phase=lambda _p: None)
                return _read_activity(page, context, referral, timeout_ms, _log)
            finally:
                try:
                    context.close()
                except Exception:
                    pass
    except AutoSyncCancelled:
        return ActivityFetch(error="cancelled")
    except Exception as exc:
        _log(f"Payroll fetch failed: {exc}")
        return ActivityFetch(error="browser")

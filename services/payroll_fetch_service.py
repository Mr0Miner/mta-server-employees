"""Auto-fetch a member's activity panel from the website (best effort).

The fetch reuses the Auto-Sync internal browser profile, so a user who has logged
in once through Auto-Sync is already signed in. The page address comes from
Settings → Payroll (``activity_url``) with ``{referral}`` replaced by the member's
RSID. Values are read from the page text by their labels (Persian or English).

Nothing here is required for manual entry: whenever a fetch cannot run or a value
is not found, the caller leaves the field empty for the user to type.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional
from urllib.parse import quote, urlsplit

from core.payroll import COUNT_FIELDS, parse_count

# Only this site may be opened by the payroll fetch (the Auto-Sync profile holds
# the login cookies for it, so the URL must never point elsewhere).
ALLOWED_HOSTS = ("gov.rsmta.ir",)

_SEP = r"[\s\u200c\-_]*"  # spaces, ZWNJ (نیم‌فاصله), hyphen or underscore between words


def _phrase(*words: str) -> str:
    return _SEP.join(re.escape(w) for w in words)


# Label patterns per field. Each must be followed (within a short gap) by a number.
_LABELS: Dict[str, str] = {
    "activity_panel": r"(?:" + _phrase("پنل", "اکتیویتی") + "|" + _phrase("اکتیویتی") + "|" + _phrase("activity") + ")",
    "mini_rp": r"(?:" + _phrase("مینی", "آرپی") + "|" + _phrase("mini", "rp") + ")",
    "gst": r"(?:" + _phrase("جی", "اس", "تی") + "|" + _phrase("gst") + ")",
    "shifts": r"(?:" + _phrase("شیفت", "ها") + "|" + _phrase("شیفت") + "|" + _phrase("shifts") + "|" + _phrase("shift") + ")",
    "afdbl": r"(?:" + _phrase("افدبل") + "|" + _phrase("afdbl") + ")",
}

_NUMBER = r"([0-9۰-۹٠-٩]+(?:[,٬،][0-9۰-۹٠-٩]{3})*)"
_GAP = r"[^\w\n]{0,12}"  # punctuation/space only (e.g. ':' or ' : ')

_PATTERNS = {
    key: re.compile(label + _GAP + _NUMBER, re.IGNORECASE)
    for key, label in _LABELS.items()
}


def parse_activity_text(text: str) -> Dict[str, int]:
    """Extract the labelled activity numbers from plain page text.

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


@dataclass
class FetchResult:
    values: Dict[str, int] = field(default_factory=dict)
    missing: List[str] = field(default_factory=list)
    # Empty when the page was read. Otherwise a short code the UI localizes:
    # no_url, host, login, browser, none, cancelled.
    error: str = ""


def build_activity_url(template: str, referral: str) -> str:
    """Return the member's activity URL, or "" if the template is unusable."""
    template = (template or "").strip()
    if not template or not referral:
        return ""
    url = template.replace("{referral}", quote(referral.strip(), safe=""))
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return ""
    host = parts.hostname.lower()
    if not any(host == allowed or host.endswith("." + allowed) for allowed in ALLOWED_HOSTS):
        return ""
    return url


def fetch_member_activity(
    referral: str,
    activity_url_template: str,
    on_log: Optional[Callable[[str], None]] = None,
    timeout_ms: int = 45000,
) -> FetchResult:
    """Open the member's activity page in the internal browser and read the values."""
    missing_all = list(COUNT_FIELDS)

    def _log(msg: str) -> None:
        if on_log:
            try:
                on_log(msg)
            except Exception:
                pass

    if not (activity_url_template or "").strip():
        return FetchResult(missing=missing_all, error="no_url")
    url = build_activity_url(activity_url_template, referral)
    if not url:
        return FetchResult(missing=missing_all, error="host")

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        return FetchResult(missing=missing_all, error="browser")

    # Shared with Auto-Sync: same profile, same launch rules.
    from services.auto_sync_service import (
        AutoSyncCancelled,
        _get_browser_data_dir,
        _is_closed_error,
        _launch_persistent_context,
    )
    try:
        os.makedirs(_get_browser_data_dir(), exist_ok=True)
    except OSError:
        pass

    try:
        with sync_playwright() as pw:
            _log("Opening internal browser for payroll fetch…")
            try:
                context = _launch_persistent_context(pw, _get_browser_data_dir(), on_log=_log)
            except Exception:
                return FetchResult(missing=missing_all, error="browser")
            try:
                page = context.pages[0] if context.pages else context.new_page()
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                except Exception as exc:
                    if _is_closed_error(exc):
                        return FetchResult(missing=missing_all, error="cancelled")
                    _log(f"Navigation warning: {exc}")

                current = (page.url or "").lower()
                if "login" in current or "/sso" in current:
                    return FetchResult(missing=missing_all, error="login")

                try:
                    text = page.evaluate("() => (document.body ? document.body.innerText : '')")
                except Exception as exc:
                    if _is_closed_error(exc):
                        return FetchResult(missing=missing_all, error="cancelled")
                    return FetchResult(missing=missing_all, error="none")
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

    values = parse_activity_text(text)
    missing = [key for key in COUNT_FIELDS if key not in values]
    if not values:
        return FetchResult(values={}, missing=missing, error="none")
    return FetchResult(values=values, missing=missing, error="")

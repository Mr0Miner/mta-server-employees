"""Diagnostic harness for the Auto-Sync employee scraper.

Runs the *real* Playwright launch and login path from
``services.auto_sync_service`` against ``gov.rsmta.ir``, then checks whether the
member cards can be located with CSS/JavaScript and with XPath, for every card —
not just the first one.

This is a read-only diagnostic: it never calls ``sync_to_database`` and never
writes to any database. It reads the existing browser profile (so a previously
saved session is reused) but stores no credentials, tokens or cookies in this
file or anywhere else.

Usage
-----
    python tools/test_auto_sync_selectors.py

If you are not logged in yet, a browser window opens and stays open for up to
10 minutes. Log in to gov.rsmta.ir in that window; the script detects the member
cards and continues automatically. The session is saved into
``browser_data/auto_sync`` and reused on later runs.

    python tools/test_auto_sync_selectors.py --headed-timeout 60
    python tools/test_auto_sync_selectors.py --url "https://gov.rsmta.ir/cabinet?fid=4&tab=members"
    python tools/test_auto_sync_selectors.py --dump-page page.html

Exit code is 0 when the test passes, 1 when it fails. An empty result is a
FAILURE, not a success.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import sys
import traceback

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# ---------------------------------------------------------------------------
# Reference selectors supplied for this investigation (card #1 only).
# Kept verbatim so the generalised versions below can be compared against them.
# ---------------------------------------------------------------------------
REFERENCE_NAME_CSS = (
    'body > div.app-bg.flex.min-h-dvh.w-full.overflow-x-clip '
    '> div.flex.min-w-0.flex-1.flex-col.transition-all.duration-300 '
    '> main > div > div.card.min-w-0.max-w-full.overflow-hidden.p-0.sm\\:p-0 '
    '> div.grid.gap-3.p-4.sm\\:grid-cols-2.sm\\:p-5.lg\\:grid-cols-3 '
    '> div:nth-child(1) '
    '> div.flex.min-w-0.items-center.gap-3 > div '
    '> div.flex.min-w-0.items-center.gap-1\\.5 > span > span'
)
REFERENCE_NAME_XPATH = (
    "/html/body/div[2]/div[2]/main/div/div[2]/div[2]/div[1]"
    "/div[1]/div/div[1]/span/span"
)
REFERENCE_REFERRAL_CSS = (
    'body > div.app-bg.flex.min-h-dvh.w-full.overflow-x-clip '
    '> div.flex.min-w-0.flex-1.flex-col.transition-all.duration-300 '
    '> main > div > div.card.min-w-0.max-w-full.overflow-hidden.p-0.sm\\:p-0 '
    '> div.grid.gap-3.p-4.sm\\:grid-cols-2.sm\\:p-5.lg\\:grid-cols-3 '
    '> div:nth-child(1) '
    '> div.flex.items-center.justify-between.gap-2.border-t.border-\\[var\\(--border\\)\\]'
    '.pt-2\\.5.text-\\[11\\.5px\\].font-bold.text-\\[var\\(--text-faint\\] > span'
)
REFERENCE_REFERRAL_XPATH = (
    "/html/body/div[2]/div[2]/main/div/div[2]/div[2]/div[1]/div[2]/span"
)
REFERENCE_RANK_CSS = (
    'body > div.app-bg.flex.min-h-dvh.w-full.overflow-x-clip '
    '> div.flex.min-w-0.flex-1.flex-col.transition-all.duration-300 '
    '> main > div > div.card.min-w-0.max-w-full.overflow-hidden.p-0.sm\\:p-0 '
    '> div.grid.gap-3.p-4.sm\\:grid-cols-2.sm\\:p-5.lg\\:grid-cols-3 '
    '> div:nth-child(1) '
    '> div.flex.min-w-0.items-center.gap-3 > div '
    '> div.mt-1.flex.flex-wrap.items-center.gap-1\\.5 > span'
)
REFERENCE_RANK_XPATH = (
    "/html/body/div[2]/div[2]/main/div/div[2]/div[2]/div[1]/div[1]/div/div[2]/span"
)

# Generalised (card-agnostic) equivalents of the three reference paths.
GENERAL_CARD_CSS = (
    'body > div.app-bg.flex.min-h-dvh.w-full.overflow-x-clip '
    '> div.flex.min-w-0.flex-1.flex-col.transition-all.duration-300 '
    '> main > div > div.card.min-w-0.max-w-full.overflow-hidden.p-0.sm\\:p-0 '
    '> div.grid.gap-3.p-4.sm\\:grid-cols-2.sm\\:p-5.lg\\:grid-cols-3 > div'
)
GENERAL_NAME_XPATH = "./div[1]/div/div[1]/span/span"
GENERAL_REFERRAL_XPATH = "./div[2]/span"
GENERAL_RANK_XPATH = "./div[1]/div/div[2]/span"


def _normalise(text: str) -> str:
    """Collapse whitespace so layout-induced spacing does not create false diffs."""
    return re.sub(r"\s+", " ", (text or "")).strip()


# ---------------------------------------------------------------------------
# Extraction scripts run inside the page
# ---------------------------------------------------------------------------
from services.auto_sync_service import _JS_EXTRACT_MEMBERS

# The production extraction script is imported directly so the harness tests
# *exactly* what the app uses, not a copy that could drift.  XPath is kept as
# an independent cross-check.
_JS_EXTRACT_CSS = _JS_EXTRACT_MEMBERS

_JS_EXTRACT_XPATH = r"""
() => {
    const ns = "http://www.w3.org/1999/xhtml";
    const base = "/html/body/div[2]/div[2]/main/div/div[2]/div[2]/div";
    const cards = [];
    const eval_ = document.evaluate(base, document, null,
                                    XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
    for (let i = 0; i < eval_.snapshotLength; i++) cards.push(eval_.snapshotItem(i));
    function pick(node, xpath) {
        const r = document.evaluate(xpath, node, null,
                                    XPathResult.FIRST_ORDERED_NODE_TYPE, null);
        const el = r.singleNodeValue;
        return el ? (el.textContent || "").trim() : "";
    }
    return cards.map(card => ({
        name: pick(card, "./div[1]/div/div[1]/span/span"),
        referralRaw: pick(card, "./div[2]/span"),
        rankRaw: pick(card, "./div[1]/div/div[2]/span"),
    }));
}
"""


@contextlib.contextmanager
def _open_page(timeout_s=600):
    """Open the real Auto-Sync browser and yield (page, context).

    The Playwright driver must stay alive for the whole test, so it is kept
    open for the duration of the ``with`` block — evaluating a page after the
    ``sync_playwright()`` context has exited raises "Event loop is closed".
    """
    from services import auto_sync_service as ass

    browser_data = ass._get_browser_data_dir()
    os.makedirs(browser_data, exist_ok=True)
    print(f"[i] Browser profile: {browser_data}")
    print("[i] If a login is required, complete it in the opened window.")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        context = ass._launch_persistent_context(pw, browser_data, on_log=lambda m: None)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(ass.TARGET_URL, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            ass._wait_for_login(page, context, on_log=lambda m: None,
                                timeout_s=timeout_s)
            yield page, context
        finally:
            try:
                context.close()
            except Exception:
                pass


def main() -> int:
    ap = argparse.ArgumentParser(description="Auto-Sync selector diagnostic")
    ap.add_argument("--headed-timeout", type=int, default=600,
                    help="seconds to wait for a manual login (default 600)")
    ap.add_argument("--dump-page", metavar="FILE",
                    help="write the loaded page HTML to this path for inspection")
    args = ap.parse_args()

    print()
    print("=== AUTO SYNC SELECTOR TEST ===")
    print()
    print("[EMPLOYEE NAME]")
    print("JS Path:")
    print("  " + REFERENCE_NAME_CSS.replace(" > ", " > \n  "))
    print()
    print("Full XPath:")
    print("  " + REFERENCE_NAME_XPATH)
    print()
    print("[EMPLOYEE REFERRAL]")
    print("JS Path:")
    print("  " + REFERENCE_REFERRAL_CSS.replace(" > ", " > \n  "))
    print()
    print("Full XPath:")
    print("  " + REFERENCE_REFERRAL_XPATH)
    print()
    print("[EMPLOYEE RANK]")
    print("JS Path:")
    print("  " + REFERENCE_RANK_CSS.replace(" > ", " > \n  "))
    print()
    print("Full XPath:")
    print("  " + REFERENCE_RANK_XPATH)
    print()

    try:
        with _open_page(timeout_s=args.headed_timeout) as (page, context):
            return _evaluate(page, context, args)
    except Exception as exc:
        print(f"!! Could not reach the member page: {type(exc).__name__}: {exc}")
        traceback.print_exc()
        print()
        print("SUMMARY: FAIL (no page/session available)")
        return 1


def _evaluate(page, context, args) -> int:
    """Run the selector checks against a live page and print the report."""
    if args.dump_page:
        try:
            with open(args.dump_page, "w", encoding="utf-8") as handle:
                handle.write(page.content())
            print(f"[i] Page HTML written to {args.dump_page}")
        except OSError as exc:
            print(f"[!] Could not write page dump: {exc}")

    card_count = page.evaluate(
        "document.querySelectorAll("
        "'div.grid.gap-3.p-4.sm\\\\:grid-cols-2.sm\\\\:p-5.lg\\\\:grid-cols-3 > div'"
        ").length"
    )

    # Which of the production card selectors actually matches?  Reporting
    # each one separately makes a site restructure obvious: if the primary
    # path drops to 0 but a fallback still matches, the page changed shape.
    selector_report = page.evaluate(
        """() => {
            const sels = [
                "div.p-4.pt-0 > div > div",
                "main .card div.p-4",
                "body main div.card",
                "div.grid.gap-3.p-4 > div",
            ];
            return sels.map(s => [s, document.querySelectorAll(s).length]);
        }"""
    )
    print("Card selectors:")
    for sel, count in selector_report:
        print(f"  {count:3d}  {sel}")
    print()

    css_rows = page.evaluate(_JS_EXTRACT_CSS)
    xpath_rows = page.evaluate(_JS_EXTRACT_XPATH)

    errors = []
    if card_count == 0:
        errors.append("grid card selector matched 0 elements")
    if not any(count for _sel, count in selector_report):
        errors.append("none of the production card selectors matched")
    if not css_rows:
        errors.append("CSS/JS extraction returned no rows")
    if not xpath_rows:
        errors.append("XPath extraction returned no rows")
    # If CSS found cards but XPath found none (or vice versa), the two paths
    # disagree on the page shape — a FAIL even when one side "works".
    if bool(css_rows) != bool(xpath_rows):
        errors.append(
            f"CSS found {len(css_rows)} row(s) but XPath found {len(xpath_rows)}"
        )

    referrals = [r.get("referralRaw", "") for r in css_rows]
    dupes = sorted({x for x in referrals if referrals.count(x) > 1})

    mismatches = 0
    extracted = min(len(css_rows), len(xpath_rows))
    for index in range(extracted):
        css_row, xp_row = css_rows[index], xpath_rows[index]
        for field in ("name", "referralRaw", "rankRaw"):
            if _normalise(css_row.get(field, "")) != _normalise(xp_row.get(field, "")):
                mismatches += 1

    incomplete = 0
    for row in css_rows:
        from services.auto_sync_service import extract_digits
        if not _normalise(row.get("name", "")):
            incomplete += 1
            continue
        if not extract_digits(row.get("referralRaw", "")):
            incomplete += 1

    print("=" * 50)
    for i in range(max(len(css_rows), len(xpath_rows))):
        css_row = css_rows[i] if i < len(css_rows) else {}
        xp_row = xpath_rows[i] if i < len(xpath_rows) else {}
        print(f"Employee #{i + 1}")
        print()
        print("Name:")
        print("  JS Path: " + repr(css_row.get("name", "")))
        print("  XPath:   " + repr(xp_row.get("name", "")))
        print()
        print("Referral:")
        print("  JS Path: " + repr(css_row.get("referralRaw", "")))
        print("  XPath:   " + repr(xp_row.get("referralRaw", "")))
        print()
        print("Rank:")
        print("  JS Path: " + repr(css_row.get("rankRaw", "")))
        print("  XPath:   " + repr(xp_row.get("rankRaw", "")))
        print()

        from services.auto_sync_service import extract_digits
        ok = bool(_normalise(css_row.get("name", ""))
                   and extract_digits(css_row.get("referralRaw", "")))
        same = all(
            _normalise(css_row.get(f, "")) == _normalise(xp_row.get(f, ""))
            for f in ("name", "referralRaw", "rankRaw")
        )
        print(f"Status: {'PASS' if (ok and same) else 'FAIL'}")
        if not same:
            print("  (CSS/JS and XPath disagree)")
        print("=" * 50)

    passed = (
        not errors
        and card_count > 0
        and len(css_rows) > 0
        and len(css_rows) == card_count
        and incomplete == 0
    )

    print()
    print("SUMMARY")
    print(f"  Cards detected:              {card_count}")
    print(f"  Employees extracted (CSS/JS): {len(css_rows)}")
    print(f"  Employees extracted (XPath):  {len(xpath_rows)}")
    print(f"  Incomplete records:           {incomplete}")
    print(f"  Duplicate referrals:          {len(dupes)}"
          + (f" -> {dupes[:5]}" if dupes else ""))
    print(f"  CSS/XPath field differences:  {mismatches}")
    print(f"  Selector errors:              {len(errors)}"
          + (f" -> {errors}" if errors else ""))
    print(f"  Overall:                      {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())

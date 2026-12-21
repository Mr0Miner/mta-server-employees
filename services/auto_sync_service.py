"""Auto-Sync Employee Feature — browser automation + two-way DB sync.

Handles:
- Persian/Arabic → English digit conversion.
- Numeric extraction for Referral / Rank fields.
- Internal persistent browser (Playwright launch_persistent_context).
  The browser window is owned by the app — user logs in ONCE, cookies are
  persisted in ``browser_data/auto_sync`` so next runs are already logged in.
  If the window is closed at any point the sync is CANCELLED (not error).
  Waits (polls) until member cards appear after login, then scrapes.
- Scraping the cabinet members page.
- Two-way sync (Add / Skip / Cleanup).

Target URL: https://gov.rsmta.ir/cabinet?fid=4&tab=members
"""

from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Dict, List, Optional, Set

from core.paths import app_root

# ---------------------------------------------------------------------------
# Digit conversion
# ---------------------------------------------------------------------------

_PERSIAN_DIGITS = str.maketrans(
    {
        # Persian (U+06F0 - U+06F9)
        "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
        "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
        # Arabic-Indic (U+0660 - U+0669)
        "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
        "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
    }
)

_DIGITS_RE = re.compile(r"\d+")


def fa_to_en(text: str) -> str:
    """Convert Persian/Arabic-Indic numerals to ASCII digits."""
    if not text:
        return ""
    return text.translate(_PERSIAN_DIGITS)


def extract_digits(text: str) -> str:
    """Convert numerals then return the *first* contiguous digit sequence."""
    converted = fa_to_en(text or "")
    m = _DIGITS_RE.search(converted)
    return m.group(0) if m else ""


def extract_all_digits(text: str) -> str:
    """Convert then return all digits concatenated."""
    converted = fa_to_en(text or "")
    return "".join(_DIGITS_RE.findall(converted))


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class ScrapedMember:
    name: str
    referral: str  # English digits
    rank: int      # 1-9
    raw_referral: str = ""
    raw_rank: str = ""


# ---------------------------------------------------------------------------
# Internal persistent browser
# ---------------------------------------------------------------------------

TARGET_URL = "https://gov.rsmta.ir/cabinet?fid=4&tab=members"

# How long to wait for login (0 = indefinite, keep waiting until browser closed)
LOGIN_WAIT_TIMEOUT_S = 600  # 10 minutes — enough for manual login
LOGIN_POLL_INTERVAL_S = 2

# ---------------------------------------------------------------------------
# Member extraction script — shared between production and the test harness.
# Changing this changes what the app actually scrapes, so the test harness
# imports it directly and does not duplicate it.
# ---------------------------------------------------------------------------
_JS_EXTRACT_MEMBERS = r"""
() => {
    const results = [];
    const clean = s => (s || "").replace(/\s+/g, " ").trim();

    // --- Card detection -------------------------------------------------
    // Primary: the confirmed grid selector (one child per member card).
    // Fallbacks cover older layouts; the single-wrapper case expands its
    // children so a container is never mistaken for a single card.
    let cards = Array.from(document.querySelectorAll("div.grid.gap-3.p-4 > div"));
    if (cards.length === 0) {
        cards = Array.from(document.querySelectorAll("div.p-4.pt-0 > div > div"));
    }
    if (cards.length === 0) {
        const container = document.querySelector("main .card div.p-4");
        if (container && container.children.length > 1) {
            cards = Array.from(container.children).filter(el => el.querySelector("span"));
        }
    }
    if (cards.length === 0) {
        cards = Array.from(document.querySelectorAll("div.min-w-0.flex-1"))
            .map(el => el.closest("div.flex") || el.parentElement)
            .filter(Boolean);
    }

    const seen = new Set();
    const unique = [];
    for (const r of cards) {
        if (!seen.has(r)) { seen.add(r); unique.push(r); }
    }

    for (const row of unique) {
        try {
            // --- Name ---------------------------------------------------
            // The real page wraps the name in span.truncate. NEVER fall back
            // to a bare "span": on cards whose avatar is a <span>, that grabs
            // the empty avatar instead of the name and the card is lost.
            // The remaining fallbacks are scoped to the name box (the element
            // holding div.truncate / span.truncate) so they can never reach the
            // avatar span that sits earlier in the card.
            let nameEl = row.querySelector("span.truncate")
                      || row.querySelector("div.truncate > span")
                      || row.querySelector("div.flex.min-w-0.items-center.gap-1\\.5 > span > span")
                      || row.querySelector("div.flex.min-w-0.items-center > div.truncate");
            let name = clean(nameEl ? nameEl.textContent : "");

            // --- Referral -----------------------------------------------
            let refEl = row.querySelector("div.flex.items-center.justify-between > span")
                     || row.querySelector("span.bg-slate-100")
                     || row.querySelector("[class*='bg-slate-100']");
            if (!refEl) {
                const spans = row.querySelectorAll("span");
                for (const s of spans) {
                    if (/RSID|referral/i.test(s.textContent)) { refEl = s; break; }
                }
            }
            let referralRaw = clean(refEl ? refEl.textContent : "");

            // --- Rank ---------------------------------------------------
            let rankEl = row.querySelector("div.mt-1.flex.flex-wrap.items-center > span")
                      || row.querySelector("span.bg-brand-50")
                      || row.querySelector("[class*='bg-brand-50']");
            if (!rankEl) {
                const pills = row.querySelectorAll("span.rounded");
                if (pills.length >= 2) rankEl = pills[pills.length - 1];
                else if (pills.length === 1 && !refEl) rankEl = pills[0];
            }
            let rankRaw = clean(rankEl ? rankEl.textContent : "");
            if (!rankRaw) {
                const wrap = row.querySelector("div.flex.flex-wrap");
                if (wrap) rankRaw = clean(wrap.textContent);
            }

            // Every detected card is returned, even with an empty name, so the
            // caller can report an incomplete extraction instead of silently
            // losing the card.
            results.push({ name, referralRaw, rankRaw });
        } catch(e) {}
    }
    return results;
}
"""

# A scrape has to cover this much of the roster we already know about before a
# two-way sync may delete anything. Below this ratio an "absent" member is more
# likely an unread row than a real departure, so removals are skipped.
COVERAGE_RATIO = 0.5
MIN_ROSTER_FOR_CLEANUP = 3


class AutoSyncCancelled(RuntimeError):
    """Raised when the user closes the internal browser — sync should be cancelled."""
    pass


def _fix_playwright_browsers_path() -> None:
    """Fix Playwright browsers path for PyInstaller ``--onefile`` exe.

    Inside a frozen exe Playwright looks for browsers in
    ``<Temp>/_MEI*/playwright/driver/package/.local-browsers`` which never
    exists — the real browsers are in ``%LOCALAPPDATA%/ms-playwright``.
    Setting ``PLAYWRIGHT_BROWSERS_PATH`` to that folder makes the driver
    find them.  This is the official workaround for PyInstaller.
    """
    if not getattr(sys, "frozen", False):
        return
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        return
    candidates: list[str] = []
    # The in-app download installs browsers under the app's own content
    # directory; check it before the system-wide locations.
    try:
        from updates import content_packages

        candidates.append(content_packages.playwright_browsers_dir())
    except Exception:
        pass
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(os.path.join(local_app, "ms-playwright"))
    # Fallback guesses (MS Store Python, custom cache)
    home = os.path.expanduser("~")
    candidates.append(os.path.join(home, "AppData", "Local", "ms-playwright"))
    candidates.append(os.path.join(home, ".cache", "ms-playwright"))
    for cand in candidates:
        if os.path.isdir(cand):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = cand
            return
    # Still not found — set to the default location so the error message
    # is clear (tells user to run playwright install on that machine).
    if local_app:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(local_app, "ms-playwright")


def _launch_persistent_context(pw, user_data_dir: str, on_log: Optional[Callable[[str], None]] = None):
    """Launch internal browser, compatible with frozen exe.

    Strategy:
      1. In frozen exe, fix PLAYWRIGHT_BROWSERS_PATH first.
      2. Try system Chrome (channel='chrome') — needs no bundled chromium.
      3. Try system Edge   (channel='msedge').
      4. Fall back to bundled Playwright chromium (needs fixed path above).

    Every attempt runs with the Chromium sandbox ENABLED. Playwright otherwise
    injects --no-sandbox by default, which makes the browser print an
    "unsupported command-line flag" warning and leaves the renderer
    unsandboxed. If sandboxed launch genuinely fails (rare: locked-down or
    containerised environments where the OS sandbox is unavailable), the last
    attempts drop the sandbox so Auto-Sync still works.
    """
    def _log(msg: str) -> None:
        if on_log:
            on_log(msg)

    common_kwargs = dict(
        user_data_dir=user_data_dir,
        headless=False,
        args=[
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
        ],
        viewport={"width": 1280, "height": 860},
    )
    frozen = getattr(sys, "frozen", False)
    if frozen:
        _fix_playwright_browsers_path()

    # Sandbox-on attempts first, then (channel, sandbox) as a last resort.
    # The flag must be explicit: Playwright treats any value other than True
    # (including its None default) as "disabled" and injects --no-sandbox.
    attempts: List[tuple[Optional[str], bool]] = []
    if frozen:
        attempts += [("chrome", True), ("msedge", True)]
    attempts.append((None, True))
    if frozen:
        attempts += [("chrome", False), ("msedge", False)]
    attempts.append((None, False))

    last_exc: Optional[Exception] = None
    for channel, sandbox in attempts:
        kwargs = dict(common_kwargs)
        if channel:
            kwargs["channel"] = channel
        kwargs["chromium_sandbox"] = sandbox
        if not sandbox:
            _log(
                "Note: the Chromium sandbox could not be started on this PC — "
                "continuing with a reduced-security browser session."
            )
        try:
            return pw.chromium.launch_persistent_context(**kwargs)
        except Exception as exc:  # try the next browser / fallback
            last_exc = exc

    msg = str(last_exc) if last_exc else ""
    if frozen and ("Executable doesn't exist" in msg or ".local-browsers" in msg or "chromium" in msg.lower()):
        browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
        hint = (
            "Chromium is missing for the compiled exe.\n"
            f"Browsers path tried: {browsers or '(not set)'}\n\n"
            "Fix options (pick one):\n"
            "  A) On THIS PC run once:  playwright install chromium\n"
            "     (installs to %LOCALAPPDATA%/ms-playwright, the exe now finds it)\n"
            "  B) Install Google Chrome — the exe will use it automatically (channel=chrome).\n"
            "  C) Bundle chromium inside the exe via build.py (heavy ~180 MB).\n"
        )
        raise RuntimeError(hint) from last_exc
    raise last_exc if last_exc else RuntimeError("Failed to launch internal browser.")


def _get_browser_data_dir() -> str:
    """Persistent dir for internal browser profile (cookies/session).

    Anchored to the app root (project root from source, the executable's folder
    when frozen) so the saved profile no longer follows this module's location.
    """
    return os.path.join(app_root(), "browser_data", "auto_sync")


def _is_closed(page, context) -> bool:
    """Best-effort check whether the internal browser was closed by the user."""
    try:
        if page is not None and getattr(page, "is_closed", lambda: False)():
            return True
    except Exception:
        return True
    try:
        # context may be BrowserContext; if all pages closed and browser gone → cancelled
        _ = context.pages  # raises if context closed
    except Exception:
        return True
    # If context exists but has no pages — browser window was closed
    try:
        if not context.pages:
            # Could be transient during new-page creation, but after launch it should have one
            # We treat empty as closed only if page was previously alive
            return True
    except Exception:
        return True
    return False


def _is_closed_error(exc: Exception) -> bool:
    txt = str(exc).lower()
    needles = ("target closed", "browser has been closed", "context closed",
               "page closed", "has been closed", "browser closed")
    return any(n in txt for n in needles)


# JS helpers to detect auth state
_JS_HAS_MEMBER_CARDS = r"""
() => {
    // Current layout (post-redesign members page).
    if (document.querySelectorAll("div.grid.gap-3.p-4 > div").length > 0) return true;
    if (document.querySelectorAll("span.truncate").length > 1) return true;
    // Legacy layouts kept as fallbacks.
    const a = document.querySelectorAll("div.p-4.pt-0 > div > div");
    if (a.length > 0) return true;
    const b = document.querySelectorAll("main .card");
    if (b.length > 0 && document.querySelector("span.bg-slate-100, [class*='bg-slate-100']")) return true;
    return false;
}
"""

_JS_IS_LOGIN_PAGE = r"""
() => {
    // Strong signal: a real login form is on the page.  We deliberately do NOT
    // key off the URL: the SSO handshake URLs (/sso/authorize.php, .../sso-
    // callback) match /auth|/signin and would falsely report "login page" while
    // the user is actually already authenticated mid-redirect.
    if (document.querySelector("input[type='password']")) return true;
    if (document.querySelector(
        "form[action*='login' i], form[action*='signin' i], form[action*='sso' i]"
    )) return true;
    // Weak text signal: only when no member cards are visible, so a cabinet
    // page that just happens to contain the word "ورود" is not a login page.
    const hasCards = document.querySelectorAll("div.grid.gap-3.p-4 > div").length > 0
                  || !!document.querySelector("div.p-4.pt-0 > div > div");
    if (hasCards) return false;
    const body = (document.body.innerText || "").slice(0, 2000);
    return /log\s*in|sign\s*in|ورود/i.test(body);
}
"""


def _wait_for_login(
    page,
    context,
    on_log: Optional[Callable[[str], None]] = None,
    on_phase: Optional[Callable[[str], None]] = None,
    timeout_s: int = LOGIN_WAIT_TIMEOUT_S,
    poll_s: int = LOGIN_POLL_INTERVAL_S,
) -> bool:
    """Block until member cards are visible.

    - While on the login page, shows a one-time message and polls.
    - After a successful login but landing outside the members tab, auto-navigates
      to TARGET_URL so scraping can continue (user requested: after first login
      go to the employee list instead of staying on the home page).
    Raises AutoSyncCancelled if the browser window is closed.
    Returns True if logged-in, False on timeout (proceed to scrape anyway).
    """
    def _log(msg: str) -> None:
        if on_log:
            on_log(msg)
    def _phase(p: str) -> None:
        if on_phase:
            try: on_phase(p)
            except Exception: pass

    start = time.monotonic()
    warned = False
    navigated_after_login = False

    while True:
        if _is_closed(page, context):
            raise AutoSyncCancelled("Browser was closed — sync cancelled.")

        elapsed = time.monotonic() - start
        if timeout_s and elapsed >= timeout_s:
            _log(f"Login wait timed out after {int(elapsed)}s — trying to scrape anyway. "
                 "If you still need to log in, keep the browser open.")
            return False

        try:
            has_cards = bool(page.evaluate(_JS_HAS_MEMBER_CARDS))
        except Exception as exc:
            if _is_closed_error(exc) or _is_closed(page, context):
                raise AutoSyncCancelled("Browser was closed — sync cancelled.") from exc
            has_cards = False

        try:
            is_login = bool(page.evaluate(_JS_IS_LOGIN_PAGE))
        except Exception as exc:
            if _is_closed_error(exc) or _is_closed(page, context):
                raise AutoSyncCancelled("Browser was closed — sync cancelled.") from exc
            is_login = False

        if has_cards:
            if warned:
                _log("Login detected — resuming scrape.")
            return True

        if is_login:
            navigated_after_login = False
            _phase("login")
            if not warned:
                _log("Please log in to gov.rsmta.ir in the opened browser window — "
                     "the scraper is paused and will resume automatically once login is detected. "
                     "Closing the browser will cancel the sync.")
                warned = True
            elif int(elapsed) % 20 == 0 and elapsed > 2:
                _log(f"Still waiting for login… ({int(elapsed)}s elapsed) — browser must stay open.")
        else:
            # No cards and not on a login page. This is either (a) a login that
            # just completed, or (b) a *valid session* that opened on a cardless
            # home/redirect page. Either way, go to the members tab so the cards
            # actually appear. The old code only navigated when it had first
            # seen a login page, so a logged-in start on a home page stalled for
            # the whole timeout with no cards ever loaded.
            if not navigated_after_login:
                navigated_after_login = True
                _phase("fetch")
                _log("No member cards on the current page — opening the employee list…")
                # Close any *extra* pages that opened during login (SPA may
                # have spawned a second tab) so we end up on a single page.
                try:
                    if len(context.pages) > 1:
                        for extra in list(context.pages):
                            if extra is not page:
                                try: extra.close()
                                except Exception: pass
                except Exception:
                    pass
                try:
                    page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=15000)
                    try:
                        page.wait_for_timeout(1800)
                    except Exception:
                        pass
                except Exception as exc:
                    if _is_closed_error(exc) or _is_closed(page, context):
                        raise AutoSyncCancelled("Browser was closed — sync cancelled.") from exc
                    _log(f"Navigation to employee list failed: {exc} — will retry.")

        try:
            page.wait_for_timeout(poll_s * 1000)
        except Exception as exc:
            if _is_closed_error(exc) or _is_closed(page, context):
                raise AutoSyncCancelled("Browser was closed — sync cancelled.") from exc
            time.sleep(poll_s)


def _scrape_with_internal_browser(
    target_url: str = TARGET_URL,
    timeout_ms: int = 45000,
    on_log: Optional[Callable[[str], None]] = None,
    on_phase: Optional[Callable[[str], None]] = None,
) -> List[ScrapedMember]:
    """Launch internal persistent browser, wait for login, scrape members.

    - Cookies/session are persisted in browser_data/auto_sync — user logs in once.
    - If the browser window is closed at any time → AutoSyncCancelled.
    - Never touches the user's external Chrome/Edge.
    """
    def _log(msg: str) -> None:
        if on_log:
            on_log(msg)
    def _phase(p: str) -> None:
        if on_phase:
            try: on_phase(p)
            except Exception: pass

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run:  pip install playwright  &&  playwright install chromium"
        ) from exc

    members: List[ScrapedMember] = []
    browser_data = _get_browser_data_dir()
    try:
        os.makedirs(browser_data, exist_ok=True)
    except Exception:
        pass

    with sync_playwright() as pw:
        # Persistent context — owns a browser window with stored session
        _phase("browser")
        _log("Opening internal browser… (first run: please log in to gov.rsmta.ir — your session will be saved)")
        _log(f"Profile: {browser_data}")
        try:
            context = _launch_persistent_context(pw, browser_data, on_log=_log)
        except AutoSyncCancelled:
            raise
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Failed to launch internal browser: {exc}") from exc

        # Acquire a page
        try:
            if context.pages:
                page = context.pages[0]
            else:
                page = context.new_page()
            _log("Internal browser opened.")
        except Exception as exc:
            if _is_closed_error(exc):
                raise AutoSyncCancelled("Browser was closed — sync cancelled.") from exc
            try:
                context.close()
            except Exception:
                pass
            raise RuntimeError(f"Failed to open browser page: {exc}") from exc

        try:
            _log(f"Opening {target_url} …")
            try:
                page.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
            except Exception as exc:
                if _is_closed_error(exc) or _is_closed(page, context):
                    raise AutoSyncCancelled("Browser was closed — sync cancelled.") from exc
                _log(f"Navigation warning: {exc} — will still check login state.")

            try:
                page.wait_for_timeout(2500)
            except Exception as exc:
                if _is_closed_error(exc) or _is_closed(page, context):
                    raise AutoSyncCancelled("Browser was closed — sync cancelled.") from exc

            # --- Login gate (pauses until user logs in, cancels if closed) ---
            _phase("login")
            _wait_for_login(page, context, on_log=_log, on_phase=_phase)
            _phase("fetch")

            if _is_closed(page, context):
                raise AutoSyncCancelled("Browser was closed — sync cancelled.")

            # Ensure at least one card selector is present
            card_selectors = [
                "div.grid.gap-3.p-4 > div",
                "span.truncate",
                "div.p-4.pt-0 > div > div",
                "[class*='card'] div.p-4.pt-0 > div > div",
                "main div.card div.p-4.pt-0 > div",
            ]
            found = False
            for sel in card_selectors:
                try:
                    page.wait_for_selector(sel, timeout=4000)
                    found = True
                    break
                except Exception as exc:
                    if _is_closed_error(exc) or _is_closed(page, context):
                        raise AutoSyncCancelled("Browser was closed — sync cancelled.") from exc
                    continue
            if not found:
                _log("Warning: member cards not detected with primary selectors — attempting JS extraction anyway.")
                if _is_closed(page, context):
                    raise AutoSyncCancelled("Browser was closed — sync cancelled.")

            try:
                raw_rows: List[dict] = page.evaluate(_JS_EXTRACT_MEMBERS)  # type: ignore
            except Exception as exc:
                if _is_closed_error(exc) or _is_closed(page, context):
                    raise AutoSyncCancelled("Browser was closed — sync cancelled.") from exc
                raise
            _log(f"JS extracted {len(raw_rows)} candidate rows.")
            if _is_closed(page, context):
                raise AutoSyncCancelled("Browser was closed — sync cancelled.")

            if not raw_rows:
                _log("Trying exact CSS selectors from spec ...")
                try:
                    name_sel = "body > div.flex.min-h-dvh.bg-\\[var\\(--bg\\)\\] > div.flex.min-w-0.flex-1.flex-col.transition-all.duration-300 > main > div > div.card.min-w-0.max-w-full.p-4.sm\\:p-6.animate-fade-up > div.p-4.pt-0 > div > div:nth-child(1) > div > div.min-w-0.flex-1 > div.flex.items-center.gap-1\\.5.truncate > span"
                    referral_sel = "body > div.flex.min-h-dvh.bg-\\[var\\(--bg\\)\\] > div.flex.min-w-0.flex-1.flex-col.transition-all.duration-300 > main > div > div.card.min-w-0.max-w-full.p-4.sm\\:p-6.animate-fade-up > div.p-4.pt-0 > div > div:nth-child(1) > div > div.min-w-0.flex-1 > div.mt-1.flex.flex-wrap.items-center.gap-1\\.5 > span.inline-flex.items-center.gap-1.rounded.bg-slate-100.px-1\\.5.py-0\\.5.text-\\[10px\\].font-bold.text-slate-500"
                    rank_sel = "body > div.flex.min-h-dvh.bg-\\[var\\(--bg\\)\\] > div.flex.min-w-0.flex-1.flex-col.transition-all.duration-300 > main > div > div.card.min-w-0.max-w-full.p-4.sm\\:p-6.animate-fade-up > div.p-4.pt-0 > div > div:nth-child(1) > div > div.min-w-0.flex-1 > div.mt-1.flex.flex-wrap.items-center.gap-1\\.5 > span.inline-flex.items-center.gap-1.rounded.bg-brand-50.px-1\\.5.py-0\\.5.text-\\[10px\\].font-bold.text-brand-600"
                    js2 = """
                    ([nameSel, refSel, rankSel]) => {
                        const out = [];
                        const base = document.querySelector("div.p-4.pt-0 > div");
                        if (!base) return out;
                        const count = base.children.length;
                        for (let i = 1; i <= count; i++) {
                            const n = nameSel.replace(":nth-child(1)", `:nth-child(${i})`);
                            const r = refSel.replace(":nth-child(1)", `:nth-child(${i})`);
                            const k = rankSel.replace(":nth-child(1)", `:nth-child(${i})`);
                            const nEl = document.querySelector(n);
                            const rEl = document.querySelector(r);
                            const kEl = document.querySelector(k);
                            if (nEl) out.push({
                                name: (nEl.textContent||"").trim(),
                                referralRaw: (rEl?rEl.textContent:"").trim(),
                                rankRaw: (kEl?kEl.textContent:"").trim()
                            });
                        }
                        return out;
                    }
                    """
                    raw_rows = page.evaluate(js2, [name_sel, referral_sel, rank_sel])  # type: ignore
                    _log(f"Spec-selector extraction got {len(raw_rows)} rows.")
                except Exception as exc:
                    if _is_closed_error(exc) or _is_closed(page, context):
                        raise AutoSyncCancelled("Browser was closed — sync cancelled.") from exc
                    _log(f"Spec-selector fallback failed: {exc}")

            empty_names = 0
            for row in raw_rows:
                if _is_closed(page, context):
                    raise AutoSyncCancelled("Browser was closed — sync cancelled.")
                name = (row.get("name") or "").strip()
                ref_raw = (row.get("referralRaw") or row.get("referral_raw") or "").strip()
                rank_raw = (row.get("rankRaw") or row.get("rank_raw") or "").strip()
                if not name:
                    # A detected card with no name means the extractor lost a
                    # field — count it so the run is reported as incomplete
                    # rather than quietly syncing a short roster.
                    empty_names += 1
                    continue
                referral = extract_digits(ref_raw)
                rank_str = extract_digits(rank_raw)
                try:
                    rank_val = int(rank_str) if rank_str else 0
                except ValueError:
                    rank_val = 0
                if rank_val < 1 or rank_val > 9:
                    alt = extract_all_digits(rank_raw)
                    try:
                        rank_val = int(alt) if alt else 1
                    except ValueError:
                        rank_val = 1
                    rank_val = max(1, min(9, rank_val))

                if not referral:
                    _log(f"Skipping '{name}' — no referral digits found (raw: '{ref_raw}')")
                    continue
                members.append(ScrapedMember(
                    name=name,
                    referral=referral,
                    rank=rank_val,
                    raw_referral=ref_raw,
                    raw_rank=rank_raw,
                ))

            if empty_names:
                _log(
                    f"Warning: {empty_names} card(s) were detected but had no readable "
                    f"name — extraction is incomplete ({len(raw_rows)} cards found, "
                    f"{len(members)} parsed)."
                )
            _log(f"Parsed {len(members)} valid members.")

        finally:
            # Close persistent context (profile stays on disk for next run).
            # If browser was already closed, this is a no-op.
            try:
                context.close()
            except Exception:
                pass

    return members


def scrape_members(
    browser_choice: str | None = None,
    target_url: str = TARGET_URL,
    on_log: Optional[Callable[[str], None]] = None,
    on_phase: Optional[Callable[[str], None]] = None,
    **_ignored,
) -> List[ScrapedMember]:
    """Public entry — always uses the internal persistent browser.

    ``browser_choice`` is accepted for backward-compat but ignored.
    Raises AutoSyncCancelled if the browser window is closed.
    """
    return _scrape_with_internal_browser(target_url=target_url, on_log=on_log, on_phase=on_phase)


# ---------------------------------------------------------------------------
# Sync logic (two-way)
# ---------------------------------------------------------------------------

@dataclass
class SyncResult:
    added: int = 0
    skipped: int = 0
    removed: int = 0
    errors: List[str] = field(default_factory=list)
    added_names: List[str] = field(default_factory=list)
    removed_names: List[str] = field(default_factory=list)


def sync_to_database(
    scraped: List[ScrapedMember],
    db,
    on_log: Optional[Callable[[str], None]] = None,
) -> SyncResult:
    """Two-way sync between *scraped* and the given Database.

    Optimized: bulk-inserts new members inside a single transaction
    instead of one COMMIT per row, and batches log writes similarly.
    Removes are still row-level (need ON DELETE CASCADE handling).
    """
    from core.models import Employee as _Employee

    def _log(m: str) -> None:
        if on_log:
            on_log(m)

    result = SyncResult()

    try:
        existing = db.get_all_employees()
    except Exception as exc:
        result.errors.append(f"Failed to read DB: {exc}")
        return result

    by_referral: Dict[str, object] = {}
    for emp in existing:
        ref = str(getattr(emp, "referral", "")).strip()
        if ref:
            by_referral[ref] = emp

    scraped_referrals: Set[str] = set()
    today = date.today().strftime("%Y-%m-%d")

    to_insert: List[_Employee] = []
    to_insert_meta: List[ScrapedMember] = []

    for m in scraped:
        ref = m.referral.strip()
        # keep:<referral> dummies injected when user declined cleanup — treat as existing
        scraped_referrals.add(ref)
        if ref in by_referral:
            result.skipped += 1
            _log(f"Skip (exists): {m.name} [{ref}]")
            continue
        # skip keep: dummies from counting as inserts
        if m.name.startswith("keep:"):
            continue
        to_insert.append(_Employee(
            name=m.name.strip(),
            referral=ref,
            job_role=int(m.rank) if 1 <= int(m.rank) <= 9 else 1,
            join_date=today,
        ))
        to_insert_meta.append(m)

    # Bulk insert path — single transaction, single WAL sync
    if to_insert:
        # Prefer the batch API when the db supports it
        try:
            if hasattr(db, "add_employees_batch"):
                ids = db.add_employees_batch(to_insert)
                for emp, m in zip(to_insert, to_insert_meta):
                    result.added += 1
                    result.added_names.append(f"{m.name} [{m.referral}]")
                    _log(f"Added: {m.name} [{m.referral}] rank={m.rank}")
                # Batch the log writes in one transaction as well
                try:
                    import sqlite3 as _sq
                    cur = db.conn.cursor()
                    cur.execute("BEGIN IMMEDIATE")
                    for emp, m in zip(to_insert, to_insert_meta):
                        from datetime import datetime as _dt
                        ts = _dt.now().strftime("%Y-%m-%d %H:%M:%S")
                        cur.execute("INSERT INTO logs (action_text, timestamp) VALUES (?, ?)",
                                    (f"Auto-sync: added {emp.name} (referral: {emp.referral}, rank: {emp.job_role})", ts))
                    db.conn.commit()
                except Exception:
                    try: db.conn.rollback()
                    except Exception: pass
            else:
                raise AttributeError
        except Exception:
            # Fallback: row-by-row (preserves error granularity)
            for emp, m in zip(to_insert, to_insert_meta):
                try:
                    db.add_employee(emp)
                    try:
                        db.add_log(f"Auto-sync: added {emp.name} (referral: {emp.referral}, rank: {emp.job_role})")
                    except Exception:
                        pass
                    result.added += 1
                    result.added_names.append(f"{m.name} [{m.referral}]")
                    _log(f"Added: {m.name} [{m.referral}] rank={m.rank}")
                except Exception as exc:
                    msg = f"Failed to add {m.name} [{m.referral}]: {exc}"
                    result.errors.append(msg)
                    _log(msg)

    # Removal is the destructive half of a two-way sync and must only run on a
    # scrape that plausibly covered the whole roster. If most of what we already
    # know about is missing from the fetched page, the fetch was partial (page
    # not fully rendered, session expired, site markup changed) and every
    # "missing" row is really just unread.
    known = set(by_referral)
    found_known = known & scraped_referrals
    incomplete = bool(len(known) >= MIN_ROSTER_FOR_CLEANUP and len(found_known) < len(known) * COVERAGE_RATIO)
    if incomplete:
        skipped_refs = known - found_known
        msg = (
            f"Removal skipped: scrape covered {len(found_known)}/{len(known)} known member(s); "
            f"{len(skipped_refs)} would have been deleted. Treating the fetch as incomplete."
        )
        result.errors.append(msg)
        _log(f"[guard] {msg}")
        return result

    for ref, emp in list(by_referral.items()):
        if ref not in scraped_referrals:
            try:
                emp_id = getattr(emp, "id", None)
                emp_name = getattr(emp, "name", ref)
                if emp_id is not None:
                    db.delete_employee(int(emp_id))
                    try:
                        db.add_log(f"Auto-sync: removed {emp_name} (referral: {ref}) — no longer on website")
                    except Exception:
                        pass
                    result.removed += 1
                    result.removed_names.append(f"{emp_name} [{ref}]")
                    _log(f"Removed (not on site): {emp_name} [{ref}]")
            except Exception as exc:
                msg = f"Failed to remove {getattr(emp,'name',ref)} [{ref}]: {exc}"
                result.errors.append(msg)
                _log(msg)

    return result


def get_target_database(choice: str, settings=None):
    """Return a Database instance for the chosen target.

    choice: "local" | "online"
    """
    c = (choice or "local").strip().lower()
    if c == "online":
        cfg = None
        if settings is not None:
            try:
                cfg = settings.online_db_config
            except Exception:
                cfg = None
        if cfg and cfg.get("host") and cfg.get("database"):
            try:
                import psycopg2  # type: ignore
            except ImportError:
                raise RuntimeError(
                    "Online database selected but 'psycopg2' is not installed.\n"
                    "Install it with:  pip install psycopg2-binary\n"
                    "Or switch the target to Local."
                )
            raise RuntimeError(
                "Online database sync is not yet fully wired for Postgres.\n"
                "The app's Database layer is SQLite-only. Please choose Local,\n"
                "or implement a Postgres adapter for Employee sync."
            )
        raise RuntimeError(
            "Online database is not configured.\n"
            "Go to Settings → Database Type → Online Database and fill in\n"
            "Host / Database / User / Password, then try again.\n"
            "Alternatively choose Local."
        )

    from core.database import Database
    return Database()

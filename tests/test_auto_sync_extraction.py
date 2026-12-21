"""Offline tests for the Auto-Sync member extraction.

These run the *production* extraction script (``_JS_EXTRACT_MEMBERS``) against a
synthetic DOM built to match the selector paths supplied for the members page.
No network, no login, no real site, and no database writes — Playwright is
launched headless on a ``set_content`` page only.

What this proves:
  * every card in a multi-card grid is extracted (not just the first),
  * Name / Referral / Rank are pulled correctly for each,
  * the supplied absolute CSS paths and their relative XPath equivalents agree,
  * an empty or restructured page is reported as a failure, not a silent pass.

What it cannot prove: that the real site's markup still matches. That requires
running ``tools/test_auto_sync_selectors.py`` against a live, logged-in session.
"""

from __future__ import annotations

import os
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

pytest.importorskip("playwright.sync_api")


# ---------------------------------------------------------------------------
# Synthetic members page.
#
# Mirrors the structure the supplied selectors describe:
#   body > div.app-bg... > div.flex... > main > div > div.card... >
#   div.grid... > div (per member) >
#       div.flex.items-center.gap-3 > div >
#           div.flex.items-center.gap-1.5 > span > span   (name)
#           div.mt-1.flex.flex-wrap.items-center.gap-1.5 > span (rank)
#       div.flex.items-center.justify-between... > span    (referral)
#
# The per-member element also carries the classes the production extractor
# relies on (``span.bg-slate-100`` for referral, ``span.bg-brand-50`` for rank)
# because the real page does — the supplied absolute paths simply don't include
# every class.
# ---------------------------------------------------------------------------
def _member(name: str, referral: str, rank: str) -> str:
    return f"""
      <div>
        <div class="flex min-w-0 items-center gap-3"><div>
          <div class="flex min-w-0 items-center gap-1.5"><span><span>{name}</span></span></div>
          <div class="mt-1 flex flex-wrap items-center gap-1.5"><span class="bg-brand-50">{rank}</span></div>
        </div></div>
        <div class="flex items-center justify-between gap-2 border-t pt-2.5 text-[11.5px] font-bold">
          <span class="bg-slate-100">{referral}</span>
        </div>
      </div>
    """


def _page_html(members) -> str:
    cards = "".join(_member(*m) for m in members)
    return f"""
<html><body>
<div class="app-bg flex min-h-dvh w-full overflow-x-clip">
 <div class="flex min-w-0 flex-1 flex-col transition-all duration-300">
  <main><div>
   <div class="card min-w-0 max-w-full overflow-hidden p-0 sm:p-0">
    <div class="grid gap-3 p-4 sm:grid-cols-2 sm:p-5 lg:grid-cols-3">{cards}
    </div>
   </div>
  </div></main>
 </div>
</div>
</body></html>
"""


MEMBERS = [
    ("Ali Rezaei", "RSID: 12345", "RANK 5"),
    ("Sara Ahmadi", "RSID: 67890", "RANK 3"),
    ("Reza Karimi", "RSID: 11111", "RANK 1"),
]


@pytest.fixture(scope="module")
def browser_page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        try:
            yield page
        finally:
            browser.close()


def _extract(page, html):
    page.set_content(html)
    from services.auto_sync_service import _JS_EXTRACT_MEMBERS

    return page.evaluate(_JS_EXTRACT_MEMBERS)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
def test_all_cards_are_extracted_not_just_first(browser_page):
    rows = _extract(browser_page, _page_html(MEMBERS))
    assert len(rows) == len(MEMBERS), f"expected {len(MEMBERS)} rows, got {len(rows)}"
    names = [r["name"] for r in rows]
    assert names == [m[0] for m in MEMBERS]


def test_name_referral_rank_values_are_correct(browser_page):
    rows = _extract(browser_page, _page_html(MEMBERS))
    for row, (name, referral, rank) in zip(rows, MEMBERS):
        assert row["name"] == name
        assert row["referralRaw"] == referral
        assert row["rankRaw"] == rank


def test_referral_digits_are_parseable_by_production_helper(browser_page):
    from services.auto_sync_service import extract_digits

    rows = _extract(browser_page, _page_html(MEMBERS))
    for row, (_name, referral, _rank) in zip(rows, MEMBERS):
        digits = extract_digits(row["referralRaw"])
        assert digits and digits == referral.split()[-1]


def test_supplied_absolute_css_matches_relative_xpath(browser_page):
    """The supplied card-1 absolute paths and the card-agnostic relative XPath
    must resolve to the same text for every field."""
    browser_page.set_content(_page_html(MEMBERS))

    # The supplied absolute paths, written as valid CSS (the ``:`` in Tailwind
    # class names must be escaped as ``\\:``).
    name_css = (
        "body > div.app-bg.flex.min-h-dvh.w-full.overflow-x-clip "
        "> div.flex.min-w-0.flex-1.flex-col.transition-all.duration-300 "
        "> main > div > div.card.min-w-0.max-w-full.overflow-hidden.p-0.sm\\:p-0 "
        "> div.grid.gap-3.p-4.sm\\:grid-cols-2.sm\\:p-5.lg\\:grid-cols-3 "
        "> div:nth-child(1) "
        "> div.flex.min-w-0.items-center.gap-3 > div "
        "> div.flex.min-w-0.items-center.gap-1\\.5 > span > span"
    )
    rank_css = (
        "body > div.app-bg.flex.min-h-dvh.w-full.overflow-x-clip "
        "> div.flex.min-w-0.flex-1.flex-col.transition-all.duration-300 "
        "> main > div > div.card.min-w-0.max-w-full.overflow-hidden.p-0.sm\\:p-0 "
        "> div.grid.gap-3.p-4.sm\\:grid-cols-2.sm\\:p-5.lg\\:grid-cols-3 "
        "> div:nth-child(1) "
        "> div.flex.min-w-0.items-center.gap-3 > div "
        "> div.mt-1.flex.flex-wrap.items-center.gap-1\\.5 > span"
    )

    result = browser_page.evaluate(
        """([nameSel, rankSel]) => {
            const n = document.querySelector(nameSel);
            const r = document.querySelector(rankSel);
            // relative XPath from the first grid child
            const card = document.querySelector(
              "div.grid.gap-3 > div:nth-child(1)");
            const pick = (xp) => {
                const x = document.evaluate(xp, card, null,
                    XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
                return x ? x.textContent.trim() : null;
            };
            return {
                cssName: n ? n.textContent.trim() : null,
                xpName: pick("./div[1]/div/div[1]/span/span"),
                cssRank: r ? r.textContent.trim() : null,
                xpRank: pick("./div[1]/div/div[2]/span"),
            };
        }""",
        [name_css, rank_css],
    )
    assert result["cssName"] == MEMBERS[0][0] == result["xpName"]
    assert result["cssRank"] == MEMBERS[0][2] == result["xpRank"]


def test_referral_xpath_matches_css(browser_page):
    browser_page.set_content(_page_html(MEMBERS))
    result = browser_page.evaluate(
        """() => {
            const card = document.querySelector("div.grid.gap-3 > div:nth-child(1)");
            const cssEl = card.querySelector("div.flex.items-center.justify-between > span");
            const xpEl = document.evaluate("./div[2]/span", card, null,
                XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
            return {
                css: cssEl ? cssEl.textContent.trim() : null,
                xp: xpEl ? xpEl.textContent.trim() : null,
            };
        }"""
    )
    assert result["css"] == MEMBERS[0][1] == result["xp"]


def test_duplicate_referrals_are_detectable(browser_page):
    dupes = [
        ("Ali Rezaei", "RSID: 99999", "RANK 2"),
        ("Sara Ahmadi", "RSID: 99999", "RANK 2"),
    ]
    rows = _extract(browser_page, _page_html(dupes))
    referrals = [r["referralRaw"] for r in rows]
    seen = {x for x in referrals if referrals.count(x) > 1}
    assert seen == {"RSID: 99999"}


def test_missing_referral_yields_empty_not_crash(browser_page):
    html = """
    <html><body><div class="app-bg flex min-h-dvh w-full overflow-x-clip">
     <div class="flex min-w-0 flex-1 flex-col transition-all duration-300"><main><div>
      <div class="card min-w-0 max-w-full overflow-hidden p-0 sm:p-0">
       <div class="grid gap-3 p-4 sm:grid-cols-2 sm:p-5 lg:grid-cols-3">
        <div><div class="flex min-w-0 items-center gap-3"><div>
          <div class="flex min-w-0 items-center gap-1.5"><span><span>No Ref</span></span></div>
          <div class="mt-1 flex flex-wrap items-center gap-1.5"><span class="bg-brand-50">RANK 1</span></div>
        </div></div></div>
       </div>
      </div>
     </div></main></div></div></body></html>
    """
    rows = _extract(browser_page, html)
    assert len(rows) == 1
    assert rows[0]["name"] == "No Ref"
    assert rows[0]["referralRaw"] == ""      # missing, but not an exception
    from services.auto_sync_service import extract_digits

    assert extract_digits(rows[0]["referralRaw"]) == ""


def test_empty_page_returns_no_rows(browser_page):
    """An empty result must be detectable so the caller can FAIL rather than
    treat it as success."""
    rows = _extract(browser_page, "<html><body><p>nothing here</p></body></html>")
    assert rows == []


def test_restructured_page_breaks_extraction_visibly(browser_page):
    """If the site markup changes, extraction should return nothing rather than
    wrong data — the failure is then visible to the caller."""
    restructured = """
    <html><body><main><section class="totally-different">
      <article><h3>Ali Rezaei</h3><em>RSID: 12345</em></article>
    </section></main></body></html>
    """
    rows = _extract(browser_page, restructured)
    # The old selectors do not match; the extractor must not fabricate rows.
    assert rows == []


# ---------------------------------------------------------------------------
# Regression: cards whose avatar is a <span> (online indicator) instead of an
# <img>. The old extractor's `|| row.querySelector("span")` name fallback
# grabbed that empty avatar span and dropped the card entirely. Real page had
# 27 <img> cards + 11 <span> cards; production only returned 27.
# ---------------------------------------------------------------------------
def _realistic_card(name: str, referral: str, rank: str, avatar: str) -> str:
    """One card matching the real post-redesign DOM.

    ``avatar`` is either "img" or "span" — the two shapes seen on the live page.
    When "span", the avatar is an empty <span> that appears BEFORE the name, so
    any bare `row.querySelector("span")` would wrongly pick it up.
    """
    if avatar == "img":
        avatar_html = '<img class="avatar-bg block shrink-0 rounded-full object-cover">'
    else:
        avatar_html = '<span class="relative inline-block shrink-0 align-middle"></span>'
    return f"""
      <div class="group flex min-w-0 flex-col gap-2.5 rounded-2xl border px-4 py-3.5">
        <div class="flex min-w-0 items-center gap-3">{avatar_html}
          <div class="min-w-0 flex-1">
            <div class="flex min-w-0 items-center gap-1.5">
              <span class="inline-flex min-w-0 items-center gap-[0.3em] font-display font-black text-[13.5px] text-slate-900">
                <span class="truncate">{name}</span>
              </span>
            </div>
            <div class="mt-1 flex flex-wrap items-center gap-1.5">
              <span class="font-display inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] leading-5 font-black st-ac">{rank}</span>
            </div>
          </div>
        </div>
        <div class="flex items-center justify-between gap-2 border-t pt-2.5 text-[11.5px] font-bold">
          <span>{referral}</span>
          <button class="h-8 px-3 text-xs">Action</button>
        </div>
      </div>
    """


def _realistic_page(specs) -> str:
    cards = "".join(_realistic_card(*s) for s in specs)
    return f"""
<html><body>
<div class="app-bg flex min-h-dvh w-full overflow-x-clip">
 <div class="flex min-w-0 flex-1 flex-col transition-all duration-300">
  <main class="gv-main">
   <div class="animate-fade-up space-y-5">
    <div class="card min-w-0 max-w-full overflow-hidden p-0 sm:p-0">
     <div class="grid gap-3 p-4 sm:grid-cols-2 sm:p-5 lg:grid-cols-3">{cards}
     </div>
    </div>
   </div>
  </main>
 </div>
</div>
</body></html>
"""


def _realistic_specs():
    """27 synthetic <img>-avatar members + 11 <span>-avatar members = 38."""
    specs = []
    for i in range(27):
        specs.append((f"Img Member {i+1:02d}", f"RSID: {100000+i}", f"RANK {(i % 9) + 1}", "img"))
    for i in range(11):
        specs.append((f"Span Member {i+1:02d}", f"RSID: {200000+i}", f"RANK {(i % 9) + 1}", "span"))
    return specs


def test_all_38_cards_extracted_regardless_of_avatar(browser_page):
    specs = _realistic_specs()
    browser_page.set_content(_realistic_page(specs))
    from services.auto_sync_service import _JS_EXTRACT_MEMBERS

    rows = browser_page.evaluate(_JS_EXTRACT_MEMBERS)
    assert len(rows) == 38, f"expected 38 rows, got {len(rows)}"
    assert all((r.get("name") or "").strip() for r in rows), "some names are empty"
    assert all((r.get("referralRaw") or "").strip() for r in rows), "some referrals empty"
    assert all((r.get("rankRaw") or "").strip() for r in rows), "some ranks empty"


def test_avatar_type_does_not_affect_name(browser_page):
    """The 11 <span>-avatar cards must extract the same way as the <img> ones."""
    specs = _realistic_specs()
    browser_page.set_content(_realistic_page(specs))
    from services.auto_sync_service import _JS_EXTRACT_MEMBERS

    rows = browser_page.evaluate(_JS_EXTRACT_MEMBERS)
    span_rows = [r for r in rows if r["name"].startswith("Span Member")]
    img_rows = [r for r in rows if r["name"].startswith("Img Member")]
    assert len(span_rows) == 11, f"span-avatar cards extracted: {len(span_rows)}"
    assert len(img_rows) == 27, f"img-avatar cards extracted: {len(img_rows)}"
    # Names must be the actual member names, not the empty avatar span.
    for r in span_rows:
        assert r["name"].startswith("Span Member"), r["name"]
        assert r["name"] != ""


def test_output_order_matches_card_order(browser_page):
    specs = _realistic_specs()
    browser_page.set_content(_realistic_page(specs))
    from services.auto_sync_service import _JS_EXTRACT_MEMBERS

    rows = browser_page.evaluate(_JS_EXTRACT_MEMBERS)
    expected = [s[0] for s in specs]
    assert [r["name"] for r in rows] == expected


def test_card_without_name_is_reported_not_silently_dropped(browser_page):
    """A detected card with an unreadable name must still be returned (with an
    empty name) so the caller can flag an incomplete extraction."""
    specs = [
        ("Good One", "RSID: 555001", "RANK 2", "img"),
        ("", "RSID: 555002", "RANK 3", "span"),   # name element empty
        ("Good Two", "RSID: 555003", "RANK 4", "img"),
    ]
    browser_page.set_content(_realistic_page(specs))
    from services.auto_sync_service import _JS_EXTRACT_MEMBERS

    rows = browser_page.evaluate(_JS_EXTRACT_MEMBERS)
    assert len(rows) == 3, "card with empty name was dropped silently"
    empty = [r for r in rows if not r["name"]]
    assert len(empty) == 1, "the empty-name card was not surfaced"


def test_bare_span_fallback_would_have_failed(browser_page):
    """Guard: prove the OLD logic loses the span-avatar cards, so the new
    selector is what fixes it (not an unrelated change)."""
    specs = [("Span Member", "RSID: 999999", "RANK 1", "span")]
    browser_page.set_content(_realistic_page(specs))
    old_logic = browser_page.evaluate(
        """() => {
            const card = document.querySelector("div.grid.gap-3.p-4 > div");
            const el = card.querySelector("div.truncate > span")
                    || card.querySelector(".truncate span")
                    || card.querySelector("span");
            return el ? el.textContent.trim() : "";
        }"""
    )
    assert old_logic == "", "expected the old span fallback to grab the empty avatar"


def test_grid_selector_used_as_primary(browser_page):
    browser_page.set_content(_realistic_page(_realistic_specs()))
    counts = browser_page.evaluate(
        """() => ({
            grid: document.querySelectorAll("div.grid.gap-3.p-4 > div").length,
            legacy: document.querySelectorAll("div.p-4.pt-0 > div > div").length,
        })"""
    )
    assert counts["grid"] == 38
    assert counts["legacy"] == 0


def test_restructured_dom_reports_failure_not_false_success(browser_page):
    """If the grid/selectors vanish entirely, extraction must return nothing
    (so the caller fails) rather than fabricating rows."""
    browser_page.set_content(
        "<html><body><main><section class='brand-new'>"
        "<article><h3>X</h3></article></section></main></body></html>"
    )
    from services.auto_sync_service import _JS_EXTRACT_MEMBERS

    rows = browser_page.evaluate(_JS_EXTRACT_MEMBERS)
    assert rows == []


# ---------------------------------------------------------------------------
# Login-gate detection must recognize the *current* members-page markup.
# A regression here is what makes auto sync appear to hang: the gate polls
# _JS_HAS_MEMBER_CARDS and, if it can't find cards, waits the whole timeout.
# ---------------------------------------------------------------------------
def test_login_gate_detects_current_members_page(browser_page):
    specs = _realistic_specs()
    browser_page.set_content(_realistic_page(specs))
    from services import auto_sync_service as ass

    assert ass._JS_HAS_MEMBER_CARDS and browser_page.evaluate(ass._JS_HAS_MEMBER_CARDS) is True
    assert browser_page.evaluate(ass._JS_IS_LOGIN_PAGE) is False


def test_login_gate_still_detects_legacy_members_page(browser_page):
    """Old selector layout (div.p-4.pt-0) must keep working as a fallback."""
    browser_page.set_content(
        "<html><body><div class='p-4 pt-0'><div><div><span>x</span></div>"
        "<div><span>y</span></div></div></div></body></html>"
    )
    from services import auto_sync_service as ass

    assert browser_page.evaluate(ass._JS_HAS_MEMBER_CARDS) is True


def test_login_gate_still_detects_login_page(browser_page):
    browser_page.set_content(
        "<html><body><form action='/login'>"
        "<input type='text' name='u'><input type='password' name='p'>"
        "</form></body></html>"
    )
    from services import auto_sync_service as ass

    assert browser_page.evaluate(ass._JS_IS_LOGIN_PAGE) is True
    assert browser_page.evaluate(ass._JS_HAS_MEMBER_CARDS) is False


# ---------------------------------------------------------------------------
# Login-gate regressions from the real SSO flow.
#
# 1) The SSO handshake URL (/sso/authorize.php) previously matched the old
#    /auth regex and was misread as a "login page", stalling the gate even when
#    the user was already authenticated.
# 2) A *valid session* that opens on a cardless home page previously never
#    navigated to the members tab (the gate only navigated after first seeing a
#    login page), so it stalled for the whole timeout.
# ---------------------------------------------------------------------------
def test_sso_authorize_page_is_not_misread_as_login(browser_page):
    """No login form, no login text on the handshake page -> not a login page."""
    sso = (
        '<html><body style="background:#0b1220">'
        '<div>RS MTA — Single Sign-On</div><div>Connecting…</div>'
        '<script>/* handshake */</script></body></html>'
    )
    browser_page.set_content(sso, wait_until="domcontentloaded")
    from services import auto_sync_service as ass

    assert browser_page.evaluate(ass._JS_IS_LOGIN_PAGE) is False
    assert browser_page.evaluate(ass._JS_HAS_MEMBER_CARDS) is False


def test_real_login_form_is_detected(browser_page):
    login = (
        '<html><body><form action="https://rsmta.ir/sso/login.php" method="post">'
        '<input name="u" type="text"><input name="p" type="password">'
        '<button>ورود</button></form></body></html>'
    )
    browser_page.set_content(login, wait_until="domcontentloaded")
    from services import auto_sync_service as ass

    assert browser_page.evaluate(ass._JS_IS_LOGIN_PAGE) is True


def test_members_page_beats_any_login_signal(browser_page):
    """A cabinet page that happens to contain the word 'ورود' must not be a
    login page while member cards are visible."""
    from services import auto_sync_service as ass

    specs = _realistic_specs()
    html = _realistic_page(specs)
    # inject the word "ورود" into the body (e.g. a "ورود شیفت" button)
    html = html.replace("</body>", '<div>ورود شیفت</div></body>')
    browser_page.set_content(html, wait_until="domcontentloaded")

    assert browser_page.evaluate(ass._JS_HAS_MEMBER_CARDS) is True
    assert browser_page.evaluate(ass._JS_IS_LOGIN_PAGE) is False

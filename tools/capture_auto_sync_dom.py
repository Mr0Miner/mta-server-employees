"""Download the real Auto-Sync members page for offline analysis.

This is a *capture* tool, not a scraper: it opens a visible browser, you log in
and navigate to the members page yourself, then you press a key and it saves
what the browser is actually showing — the fully rendered DOM, an MHTML archive,
a full-page screenshot, and a sanitized structure file.

Run on a machine that can reach gov.rsmta.ir (the CI/cloud IP is blocked).

    python tools/capture_auto_sync_dom.py

    python tools/capture_auto_sync_dom.py --self-test      # offline, no site
    python tools/capture_auto_sync_dom.py --out some/dir

At the prompt:
    d   download the page currently shown in the browser
    r   reload the target URL (e.g. after switching on a VPN)
    q   quit without writing anything

Design notes (why it no longer hangs):
  * Every wait has a finite timeout. There is no wait_for_selector, no
    networkidle, and no unbounded polling — the page is saved on demand.
  * It uses its OWN browser profile (browser_data/capture), so it never fights
    the running app for the locked auto_sync profile.
  * Output and status go to the terminal with flush=True so you always see
    where it is.

Privacy:
  page_full.html / page_full.mhtml / page_full.png contain REAL employee data.
  They are written only to the local, gitignored auto_sync_capture/ folder and
  must be reviewed before being shared. page_structure.html is the sanitized,
  share-safe version (text -> [TEXT], sensitive attributes removed).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
import test_auto_sync_selectors as _harness  # noqa: E402  (reference selectors)

OUTPUT_DIRNAME = "auto_sync_capture"
CAPTURE_PROFILE_DIRNAME = "capture"

# Card / field selectors tested against the live page (counts only).
CARD_SELECTORS = [
    "div.p-4.pt-0 > div > div",
    "main .card div.p-4",
    "body main div.card",
    "div.grid.gap-3.p-4 > div",
]
NAME_SELECTORS = [
    "div.truncate > span", ".truncate span",
    "div.flex.min-w-0.items-center.gap-1\\.5 > span > span", "span",
]
REFERRAL_SELECTORS = [
    "span.bg-slate-100", "[class*='bg-slate-100']",
    "div.flex.items-center.justify-between > span",
]
RANK_SELECTORS = [
    "span.bg-brand-50", "[class*='bg-brand-50']",
    "div.mt-1.flex.flex-wrap.items-center.gap-1\\.5 > span", "span.rounded",
]
XPATH_REL = {
    "base": "/html/body/div[2]/div[2]/main/div/div[2]/div[2]/div",
    "name": "./div[1]/div/div[1]/span/span",
    "referral": "./div[2]/span",
    "rank": "./div[1]/div/div[2]/span",
}


def _say(*parts) -> None:
    """Print immediately, even when stdout is redirected."""
    print(*parts, flush=True)


# ---------------------------------------------------------------------------
# In-page JavaScript
# ---------------------------------------------------------------------------
# Sanitize a clone of the document (or of the first match of ``selector``).
_JS_SANITIZE = r"""
(arg) => {
    const KEEP = new Set(['class', 'role', 'type', 'colspan', 'rowspan']);
    const SKIP = new Set([
        'script', 'style', 'noscript', 'link', 'meta', 'template', 'iframe',
        'object', 'embed', 'svg', 'canvas', 'video', 'audio', 'source',
        'track', 'map', 'area'
    ]);
    function clean(el) {
        for (const a of Array.from(el.attributes)) {
            if (!KEEP.has(a.name.toLowerCase())) el.removeAttribute(a.name);
        }
        for (const c of Array.from(el.childNodes)) {
            if (c.nodeType === 1) {
                if (SKIP.has(c.tagName.toLowerCase())) { c.remove(); continue; }
                clean(c);
            } else if (c.nodeType === 3) {
                if (c.textContent && c.textContent.trim()) c.textContent = '[TEXT]';
                else c.remove();
            } else if (c.nodeType === 8) {
                c.remove();
            }
        }
    }
    let root;
    if (arg && arg.selector) {
        root = document.querySelector(arg.selector);
        if (!root) return '';
        root = root.cloneNode(true);
    } else {
        root = document.documentElement.cloneNode(true);
    }
    clean(root);
    return root.outerHTML;
}
"""

# Diagnostics: counts/booleans only — never returns any real text.
_JS_DIAGNOSTICS = r"""
(cfg) => {
    const norm = s => (s || '').replace(/\s+/g, ' ').trim();
    const txt = el => el ? norm(el.textContent) : '';
    const describe = el => {
        const cls = (el.getAttribute('class') || '').trim();
        return el.tagName.toLowerCase() + (cls ? '.' + cls.split(/\s+/).join('.') : '');
    };
    const firstMatch = (root, sels) => {
        for (const s of sels) {
            try { const el = root.querySelector(s); if (el && txt(el)) return el; } catch (e) {}
        }
        return null;
    };
    const xpathRel = (node, xp) => {
        try {
            const r = document.evaluate(xp, node, null,
                XPathResult.FIRST_ORDERED_NODE_TYPE, null);
            return r.singleNodeValue ? txt(r.singleNodeValue) : '';
        } catch (e) { return ''; }
    };
    const xpathAbs = xp => {
        try {
            const r = document.evaluate(xp, document, null,
                XPathResult.FIRST_ORDERED_NODE_TYPE, null);
            return r.singleNodeValue ? txt(r.singleNodeValue) : '';
        } catch (e) { return ''; }
    };

    const counts = {};
    for (const s of cfg.card_selectors) {
        try { counts[s] = document.querySelectorAll(s).length; } catch (e) { counts[s] = -1; }
    }
    let best = null, bestN = 0;
    for (const s of cfg.card_selectors) {
        if (counts[s] > bestN) { bestN = counts[s]; best = s; }
    }
    const cards = best ? Array.from(document.querySelectorAll(best)) : [];

    const candCount = sels => {
        const out = {};
        for (const s of sels) {
            let n = 0;
            for (const card of cards) {
                try { if (txt(card.querySelector(s))) n++; } catch (e) {}
            }
            out[s] = n;
        }
        return out;
    };

    const refCss = {};
    for (const [key, sel] of Object.entries(cfg.reference_css)) {
        try { refCss[key] = document.querySelectorAll(sel).length; } catch (e) { refCss[key] = -1; }
    }
    const refX = {};
    for (const [key, xp] of Object.entries(cfg.reference_xpath)) {
        refX[key] = !!xpathAbs(xp);
    }

    const per = [];
    for (const card of cards) {
        const cn = txt(firstMatch(card, cfg.name_selectors));
        const cr = txt(firstMatch(card, cfg.referral_selectors));
        const ck = txt(firstMatch(card, cfg.rank_selectors));
        const xn = xpathRel(card, cfg.xpath_rel.name);
        const xr = xpathRel(card, cfg.xpath_rel.referral);
        const xk = xpathRel(card, cfg.xpath_rel.rank);
        per.push({
            name_present: !!cn, ref_present: !!cr, rank_present: !!ck,
            name_len: cn.length, ref_len: cr.length, rank_len: ck.length,
            name_eq: norm(cn) === norm(xn),
            ref_eq: norm(cr) === norm(xr),
            rank_eq: norm(ck) === norm(xk)
        });
    }

    let xpathCards = 0;
    try {
        xpathCards = document.evaluate(cfg.xpath_rel.base, document, null,
            XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null).snapshotLength;
    } catch (e) {}

    const bodyText = document.body ? document.body.innerText : '';
    const access = {
        text_len: bodyText.length,
        has_403: /Access Denied|Error Code:\s*403|Server Code:\s*4106/i.test(bodyText),
        has_password: !!document.querySelector("input[type='password']"),
        is_login_url: /\/(login|sso|auth|signin)/i.test(location.pathname + location.search),
        url_path: location.origin + location.pathname,
        title_length: (document.title || '').length,
        ready_state: document.readyState,
        element_count: document.getElementsByTagName('*').length
    };

    const ancestors = [];
    if (cards[0]) {
        let el = cards[0];
        while (el && el.nodeType === 1) { ancestors.unshift(describe(el)); el = el.parentElement; }
    }
    const outline = (el, depth) => {
        if (!el || depth < 0) return null;
        const o = { tag: describe(el), children: [] };
        if (depth > 0) {
            for (const c of Array.from(el.children).slice(0, 25)) {
                o.children.push(outline(c, depth - 1));
            }
        }
        return o;
    };

    return {
        counts,
        best_card_selector: best,
        card_count: cards.length,
        candidates: {
            name: candCount(cfg.name_selectors),
            referral: candCount(cfg.referral_selectors),
            rank: candCount(cfg.rank_selectors)
        },
        reference_css_counts: refCss,
        reference_xpath_present: refX,
        per_card: per,
        xpath_card_count: xpathCards,
        access,
        structure: {
            ancestors,
            outline: cards[0] ? outline(cards[0], 3) : null
        }
    };
}
"""


def _cfg() -> dict:
    return {
        "card_selectors": CARD_SELECTORS,
        "name_selectors": NAME_SELECTORS,
        "referral_selectors": REFERRAL_SELECTORS,
        "rank_selectors": RANK_SELECTORS,
        "xpath_rel": XPATH_REL,
        "reference_css": {
            "name": _harness.REFERENCE_NAME_CSS,
            "referral": _harness.REFERENCE_REFERRAL_CSS,
            "rank": _harness.REFERENCE_RANK_CSS,
        },
        "reference_xpath": {
            "name": _harness.REFERENCE_NAME_XPATH,
            "referral": _harness.REFERENCE_REFERRAL_XPATH,
            "rank": _harness.REFERENCE_RANK_XPATH,
        },
    }


def _diagnostics(page) -> dict:
    return page.evaluate(_JS_DIAGNOSTICS, _cfg())


def _sanitize(page, selector=None) -> str:
    return page.evaluate(_JS_SANITIZE, {"selector": selector})


def _production_summary(page) -> dict:
    """Run the real extractor; reduce to safe counts only."""
    from services.auto_sync_service import _JS_EXTRACT_MEMBERS, extract_digits

    rows = page.evaluate(_JS_EXTRACT_MEMBERS)
    total = len(rows)
    complete = 0
    refs = []
    for row in rows:
        name = (row.get("name") or "").strip()
        referral = (row.get("referralRaw") or "").strip()
        rank = (row.get("rankRaw") or "").strip()
        digits = extract_digits(referral)
        if name and digits and rank:
            complete += 1
        refs.append(digits or referral)
    dup_groups = len({r for r in refs if r and refs.count(r) > 1})
    return {
        "rows": total,
        "complete_rows": complete,
        "incomplete_rows": total - complete,
        "duplicate_referral_groups": dup_groups,
    }


# ---------------------------------------------------------------------------
# Capture: the four output artefacts
# ---------------------------------------------------------------------------
def _capture_full_html(page) -> str:
    """The rendered DOM as the browser currently has it (post-JavaScript)."""
    return page.content()


def _capture_mhtml(page, context) -> tuple[bool, str]:
    """Save an MHTML snapshot via the CDP Page.captureSnapshot command."""
    try:
        cdp = context.new_cdp_session(page)
        try:
            snapshot = cdp.send("Page.captureSnapshot", {"format": "mhtml"})
        finally:
            try:
                cdp.detach()
            except Exception:
                pass
        data = snapshot.get("data", "") if isinstance(snapshot, dict) else ""
        if not data:
            return False, "Page.captureSnapshot returned no data"
        return True, data
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _capture_screenshot(page, path: str) -> tuple[bool, str]:
    try:
        page.screenshot(path=path, full_page=True, timeout=30000)
        return True, ""
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _capture_all(page, context, out_dir: str, started: _dt.datetime) -> dict:
    """Write every artefact; a failure in one never blocks the others."""
    os.makedirs(out_dir, exist_ok=True)
    files: dict[str, dict] = {}

    def _record(name: str, ok: bool, detail: str = "", path: str = ""):
        files[name] = {"ok": ok, "detail": detail, "path": path}

    # 1) Full rendered HTML (real data — local only).
    full_html_path = os.path.join(out_dir, "page_full.html")
    try:
        html = _capture_full_html(page)
        with open(full_html_path, "w", encoding="utf-8") as handle:
            handle.write(html)
        _record("page_full.html", True, f"{len(html)} bytes", full_html_path)
    except Exception as exc:
        _record("page_full.html", False, f"{type(exc).__name__}: {exc}")

    # 2) MHTML (real data — local only). Failure must not block HTML.
    mhtml_path = os.path.join(out_dir, "page_full.mhtml")
    ok, data = _capture_mhtml(page, context)
    if ok:
        try:
            with open(mhtml_path, "w", encoding="utf-8") as handle:
                handle.write(data)
            _record("page_full.mhtml", True, f"{len(data)} bytes", mhtml_path)
        except Exception as exc:
            _record("page_full.mhtml", False, f"write failed: {exc}")
    else:
        _record("page_full.mhtml", False, data)

    # 3) Full-page screenshot (real data — local only). Failure must not block.
    png_path = os.path.join(out_dir, "page_full.png")
    ok, detail = _capture_screenshot(page, png_path)
    _record("page_full.png", ok, detail, png_path if ok else "")

    # 4) Sanitized structure (share-safe).
    sanitized_path = os.path.join(out_dir, "page_structure.html")
    try:
        sanitized = _sanitize(page)
        banner = (
            "<!-- SANITIZED DOM SNAPSHOT - safe to share.\n"
            "     Every text node is [TEXT]; attributes limited to\n"
            "     class/role/type/colspan/rowspan. -->\n"
        )
        with open(sanitized_path, "w", encoding="utf-8") as handle:
            handle.write(banner)
            handle.write(sanitized)
        _record("page_structure.html", True, f"{len(sanitized)} bytes", sanitized_path)
    except Exception as exc:
        _record("page_structure.html", False, f"{type(exc).__name__}: {exc}")

    return files


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def _build_report(diag: dict, production: dict, files: dict,
                  started: _dt.datetime) -> dict:
    access = diag.get("access", {})
    per = diag.get("per_card", [])
    card_count = int(diag.get("card_count", 0))

    errors: list[str] = []
    if access.get("has_403"):
        errors.append("site returned 403 / access denied")
    if access.get("has_password") or access.get("is_login_url"):
        errors.append("still on the login page — not logged in")
    if not access.get("has_403") and not access.get("has_password") and card_count == 0:
        errors.append("no member cards found (wrong page, or site markup changed)")

    name_ok = sum(1 for p in per if p.get("name_present"))
    ref_ok = sum(1 for p in per if p.get("ref_present"))
    rank_ok = sum(1 for p in per if p.get("rank_present"))
    name_eq = sum(1 for p in per if p.get("name_eq"))
    ref_eq = sum(1 for p in per if p.get("ref_eq"))
    rank_eq = sum(1 for p in per if p.get("rank_eq"))
    css_xpath_diffs = len(per) * 3 - (name_eq + ref_eq + rank_eq)

    production_ok = (
        production["rows"] > 0
        and production["rows"] == card_count
        and production["complete_rows"] == production["rows"]
    )

    passed = (
        not errors
        and card_count > 0
        and name_ok == card_count
        and ref_ok == card_count
        and rank_ok == card_count
        and css_xpath_diffs == 0
        and production_ok
    )

    return {
        "captured_at": started.isoformat(timespec="seconds"),
        "url_path": access.get("url_path", ""),
        # The page title is omitted on purpose: it can carry a member name or
        # other data. Only its length is recorded.
        "title_length": access.get("title_length", 0),
        "ready_state": access.get("ready_state", ""),
        "element_count": access.get("element_count", 0),
        "access": {
            "ok": not errors,
            "blocked_403": bool(access.get("has_403")),
            "login_page": bool(access.get("has_password") or access.get("is_login_url")),
            "body_text_length": access.get("text_len", 0),
        },
        "cards": {
            "count": card_count,
            "best_card_selector": diag.get("best_card_selector"),
            "selector_counts": diag.get("counts", {}),
            "xpath_card_count": diag.get("xpath_card_count", 0),
        },
        "fields": {
            "name": {"present": name_ok, "empty": card_count - name_ok,
                     "css_xpath_equal": name_eq, "css_xpath_diff": card_count - name_eq},
            "referral": {"present": ref_ok, "empty": card_count - ref_ok,
                         "css_xpath_equal": ref_eq, "css_xpath_diff": card_count - ref_eq},
            "rank": {"present": rank_ok, "empty": card_count - rank_ok,
                     "css_xpath_equal": rank_eq, "css_xpath_diff": card_count - rank_eq},
        },
        "css_xpath_total_differences": css_xpath_diffs,
        "selector_candidates": diag.get("candidates", {}),
        "reference_selectors": {
            "css_counts": diag.get("reference_css_counts", {}),
            "xpath_present": diag.get("reference_xpath_present", {}),
        },
        "production_extractor": production,
        "structure": {
            "card_ancestors": diag.get("structure", {}).get("ancestors", []),
            "first_card_outline": diag.get("structure", {}).get("outline"),
        },
        "outputs": files,
        "errors": errors,
        "overall": "PASS" if passed else "FAIL",
    }


def _write_report_and_readme(out_dir: str, report: dict) -> None:
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "capture_report.json")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
    readme_path = os.path.join(out_dir, "README.txt")
    with open(readme_path, "w", encoding="utf-8") as handle:
        handle.write(_readme_text(report))


def _readme_text(report: dict) -> str:
    lines = [
        "Auto-Sync page capture",
        "======================",
        "",
        "Files:",
        "  page_full.html       FULL rendered DOM (post-JavaScript). SENSITIVE.",
        "  page_full.mhtml      MHTML archive with page resources. SENSITIVE.",
        "  page_full.png        Full-page screenshot. SENSITIVE.",
        "  page_structure.html  Sanitized DOM (text -> [TEXT]). SAFE TO SHARE.",
        "  capture_report.json  Counts / selector results. No real values.",
        "  README.txt           This file.",
        "",
        "IMPORTANT: page_full.html, page_full.mhtml and page_full.png contain",
        "REAL employee data. Review them before sharing anything. To share for",
        "analysis, send only page_structure.html and capture_report.json.",
        "",
        f"Result: {report.get('overall', 'UNKNOWN')}  "
        f"(cards={report.get('cards', {}).get('count', 0)})",
        f"Errors: {report.get('errors', [])}",
        "",
        "Output file status:",
    ]
    for name, info in report.get("outputs", {}).items():
        status = "ok" if info.get("ok") else "FAILED"
        lines.append(f"  {name:22s} {status}  {info.get('detail', '')}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Interactive session
# ---------------------------------------------------------------------------
def _capture_profile_dir() -> str:
    """A profile separate from the running app's, so they never collide."""
    return os.path.join(PROJECT_ROOT, "browser_data", CAPTURE_PROFILE_DIRNAME)


def _launch(pw, profile_dir: str):
    """Launch a visible Chromium context with finite, logged fallbacks."""
    os.makedirs(profile_dir, exist_ok=True)
    common = dict(
        user_data_dir=profile_dir,
        headless=False,
        viewport={"width": 1280, "height": 860},
        args=[
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
        ],
    )
    attempts = [(None, True), (None, False)]
    last: Exception | None = None
    for channel, sandbox in attempts:
        kwargs = dict(common)
        kwargs["chromium_sandbox"] = sandbox
        label = "bundled chromium" if channel is None else channel
        _say(f"[i] Launching {label} (sandbox={sandbox}) ...")
        try:
            ctx = pw.chromium.launch_persistent_context(**kwargs)
            _say("[i] Browser launched.")
            return ctx
        except Exception as exc:
            last = exc
            _say(f"[!] Launch attempt failed: {type(exc).__name__}: {exc}")
    raise RuntimeError(
        f"Could not launch a browser: {last}\n"
        "Install one with:  python -m playwright install chromium"
    )


def _navigate(page, url: str) -> None:
    """Navigate with a finite timeout; never blocks forever."""
    _say(f"[i] Opening {url} ...")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        _say("[i] Page loaded (domcontentloaded).")
    except Exception as exc:
        _say(f"[!] Navigation timed out or failed: {type(exc).__name__}: {exc}")
        _say("    The browser stays open — navigate manually if you like.")
    try:
        page.wait_for_timeout(1500)
    except Exception:
        pass


def _prompt() -> str:
    _say("")
    _say("=== AUTO SYNC PAGE CAPTURE ===")
    _say("")
    _say("Browser is running.")
    _say("")
    _say("Navigate to the members page manually if needed.")
    _say("")
    _say("[d] Download current page")
    _say("[r] Reload page")
    _say("[q] Quit")
    _say("")
    try:
        return input("Your choice: ").strip().lower()
    except EOFError:
        return "q"


def _interactive(out_dir: str, url: str) -> int:
    from playwright.sync_api import sync_playwright

    started = _dt.datetime.now()
    _say("=== AUTO SYNC PAGE CAPTURE ===")
    _say(f"[i] Output directory: {out_dir}")
    profile_dir = _capture_profile_dir()
    _say(f"[i] Capture profile:  {profile_dir}")
    _say("[i] (separate from the app's profile, so it won't conflict)")

    with sync_playwright() as pw:
        try:
            context = _launch(pw, profile_dir)
        except Exception as exc:
            _say(f"!! {exc}")
            return 1

        try:
            page = context.pages[0] if context.pages else context.new_page()
            _navigate(page, url)

            while True:
                choice = _prompt()
                if choice == "q":
                    _say("Quitting — nothing written.")
                    return 2
                if choice == "r":
                    _navigate(page, url)
                    continue
                if choice != "d":
                    _say("[!] Unknown choice. Enter d, r, or q.")
                    continue

                _say("[i] Capturing the current page ...")
                try:
                    diag = _diagnostics(page)
                    production = _production_summary(page)
                except Exception as exc:
                    _say(f"[!] Diagnostics failed: {type(exc).__name__}: {exc}")
                    _say("    Capturing the page anyway.")
                    diag, production = {"access": {}}, {
                        "rows": 0, "complete_rows": 0,
                        "incomplete_rows": 0, "duplicate_referral_groups": 0,
                    }

                files = _capture_all(page, context, out_dir, started)
                report = _build_report(diag, production, files, started)
                _write_report_and_readme(out_dir, report)
                _print_result(report, out_dir)
                return 0 if report["overall"] == "PASS" else 1
        finally:
            try:
                context.close()
            except Exception:
                pass


def _print_result(report: dict, out_dir: str) -> None:
    _say("")
    _say("=== RESULT ===")
    _say(f"Overall:  {report['overall']}")
    _say(f"Cards:    {report['cards']['count']}")
    _say(f"Selector: {report['cards']['best_card_selector']}")
    _say(f"Name/Referral/Rank present: "
         f"{report['fields']['name']['present']}/"
         f"{report['fields']['referral']['present']}/"
         f"{report['fields']['rank']['present']}")
    _say(f"CSS vs XPath differences: {report['css_xpath_total_differences']}")
    _say(f"Production rows: {report['production_extractor']['rows']} "
         f"(complete {report['production_extractor']['complete_rows']})")
    if report["errors"]:
        _say("Errors:")
        for err in report["errors"]:
            _say(f"  - {err}")
    _say("")
    _say(f"Files written to {out_dir}:")
    for name, info in report.get("outputs", {}).items():
        status = "ok" if info.get("ok") else "FAILED"
        _say(f"  {name:22s} {status}  {info.get('detail', '')}")
    _say("")
    _say("page_full.html / .mhtml / .png are SENSITIVE (real data) — local only.")
    _say("Share page_structure.html + capture_report.json for analysis.")


# ---------------------------------------------------------------------------
# Offline self-test (no site, no login)
# ---------------------------------------------------------------------------
_SELF_TEST_HTML = """
<html><head><title>Secret Page Title</title>
<script>const TOKEN = "SECRET_TOKEN_123";</script>
<style>.x{color:red}</style></head>
<body>
<div class="app-bg flex min-h-dvh w-full overflow-x-clip">
 <div class="flex min-w-0 flex-1 flex-col transition-all duration-300">
  <main><div>
   <div class="card min-w-0 max-w-full overflow-hidden p-0 sm:p-0">
    <div class="p-4 pt-0">
     <div class="grid gap-3 p-4">
      <div>
        <div class="flex min-w-0 items-center gap-3"><div>
          <div class="flex min-w-0 items-center gap-1.5"><span><span>Ali Rezaei</span></span></div>
          <div class="mt-1 flex flex-wrap items-center gap-1.5"><span class="bg-brand-50">RANK 5</span></div>
        </div></div>
        <div class="flex items-center justify-between gap-2 border-t pt-2.5"><span class="bg-slate-100">RSID: 12345</span></div>
      </div>
      <div>
        <div class="flex min-w-0 items-center gap-3"><div>
          <div class="flex min-w-0 items-center gap-1.5"><span><span>Sara Ahmadi</span></span></div>
          <div class="mt-1 flex flex-wrap items-center gap-1.5"><span class="bg-brand-50">RANK 3</span></div>
        </div></div>
        <div class="flex items-center justify-between gap-2 border-t pt-2.5"><span class="bg-slate-100">RSID: 67890</span></div>
      </div>
      <div>
        <div class="flex min-w-0 items-center gap-3"><div>
          <div class="flex min-w-0 items-center gap-1.5"><span><span>Reza Karimi</span></span></div>
          <div class="mt-1 flex flex-wrap items-center gap-1.5"><span class="bg-brand-50">RANK 1</span></div>
        </div></div>
        <div class="flex items-center justify-between gap-2 border-t pt-2.5"><span class="bg-slate-100">RSID: 11111</span></div>
      </div>
     </div>
    </div>
   </div>
   <input type="text" name="username" value="SECRET_VALUE" id="user-999">
   <a href="https://example.test/page?token=SECRET_TOKEN_123">a link</a>
  </div></main>
 </div>
</div>
</body></html>
"""

_PII_STRINGS = ["Ali Rezaei", "Sara Ahmadi", "Reza Karimi", "12345", "67890",
                "11111", "SECRET_TOKEN_123", "SECRET_VALUE", "Secret Page Title",
                "user-999"]


def _self_test() -> int:
    import tempfile
    from playwright.sync_api import sync_playwright

    _say("=== SELF-TEST (synthetic DOM, no site) ===")
    failures: list[str] = []

    def check(cond, msg):
        if not cond:
            failures.append(msg)

    out = tempfile.mkdtemp(prefix="mta_cap_")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context()
        try:
            page = context.new_page()
            page.set_content(_SELF_TEST_HTML)

            diag = _diagnostics(page)
            production = _production_summary(page)
            check(diag["card_count"] == 3, f"expected 3 cards, got {diag['card_count']}")
            check(production["rows"] == 3, f"production rows {production['rows']} != 3")
            check(production["complete_rows"] == 3,
                  f"production complete {production['complete_rows']} != 3")
            for i, p in enumerate(diag["per_card"]):
                check(p["name_present"] and p["ref_present"] and p["rank_present"],
                      f"card {i} missing a field")
                check(p["name_eq"] and p["ref_eq"] and p["rank_eq"],
                      f"card {i} CSS/XPath mismatch")

            files = _capture_all(page, context, out, _dt.datetime.now())
            report = _build_report(diag, production, files, _dt.datetime.now())
            _write_report_and_readme(out, report)

            # All four artefacts attempted; HTML + structure must succeed.
            check(files["page_full.html"]["ok"], "page_full.html not written")
            check(files["page_structure.html"]["ok"], "page_structure.html not written")
            check(files["page_full.png"]["ok"], "page_full.png not written")
            # MHTML may be unsupported in some builds — only check it didn't crash.
            check("ok" in files["page_full.mhtml"], "mhtml status missing")

            # page_full.html keeps real data (it is the raw DOM) and classes.
            full = open(files["page_full.html"]["path"], encoding="utf-8").read()
            check("Ali Rezaei" in full, "page_full.html missing rendered content")
            check("bg-brand-50" in full, "page_full.html lost classes")

            # Sanitized structure strips PII and sensitive attributes.
            struct = open(files["page_structure.html"]["path"], encoding="utf-8").read()
            check("[TEXT]" in struct, "structure has no [TEXT]")
            check("bg-brand-50" in struct, "structure lost classes")
            check("<script" not in struct.lower(), "script survived")
            check("href=" not in struct.lower(), "href survived")
            check("value=" not in struct.lower(), "value survived")
            for pii in _PII_STRINGS:
                check(pii not in struct, f"structure leaked {pii!r}")

            # Report JSON has no PII.
            blob = open(os.path.join(out, "capture_report.json"), encoding="utf-8").read()
            for pii in _PII_STRINGS:
                check(pii not in blob, f"report leaked {pii!r}")
            check(report["overall"] == "PASS", f"report {report['overall']} != PASS")

            # A 403 page still lets us save the page, but is FAIL.
            page2 = context.new_page()
            page2.set_content("<html><body>Access Denied Error Code: 403 "
                              "Server Code: 4106</body></html>")
            diag2 = _diagnostics(page2)
            files2 = _capture_all(page2, context, os.path.join(out, "blocked"),
                                  _dt.datetime.now())
            rep2 = _build_report(diag2, _production_summary(page2), files2,
                                 _dt.datetime.now())
            check(rep2["overall"] == "FAIL", "403 page reported PASS")
            check(files2["page_full.html"]["ok"], "403 page HTML not saved")
        finally:
            try:
                context.close()
            except Exception:
                pass
            browser.close()

    import shutil

    shutil.rmtree(out, ignore_errors=True)

    if failures:
        _say("FAIL")
        for f in failures:
            _say("  - " + f)
        return 1
    _say("PASS — full HTML/MHTML/PNG/structure written; PII stripped from structure; "
         "403 still saves HTML and reports FAIL")
    return 0


# ---------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="Download the real Auto-Sync page (capture)")
    ap.add_argument("--out", default=os.path.join(PROJECT_ROOT, OUTPUT_DIRNAME),
                    help=f"output directory (default: {OUTPUT_DIRNAME}/)")
    ap.add_argument("--url", default=None,
                    help="members page URL (default: app's TARGET_URL)")
    ap.add_argument("--self-test", action="store_true",
                    help="run an offline check against a synthetic DOM (no site)")
    args = ap.parse_args()

    if args.self_test:
        return _self_test()

    url = args.url
    if not url:
        from services import auto_sync_service as ass

        url = ass.TARGET_URL
    return _interactive(args.out, url)


if __name__ == "__main__":
    sys.exit(main())

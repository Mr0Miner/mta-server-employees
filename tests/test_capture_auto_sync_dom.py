"""Tests for tools/capture_auto_sync_dom.py.

The capture tool runs on a user's machine against the live site. These tests
exercise its logic offline: full-page capture, sanitization (no PII leaks),
report building, failure isolation (MHTML/screenshot failures never block HTML),
403 detection, and no-indefinite-wait guarantees. Playwright runs headless on
``set_content`` pages only — no network, no login, no real DB.
"""

from __future__ import annotations

import datetime as _dt
import inspect
import json
import os
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS_DIR = os.path.join(PROJECT_ROOT, "tools")
for p in (PROJECT_ROOT, TOOLS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

pytest.importorskip("playwright.sync_api")
cap = pytest.importorskip("capture_auto_sync_dom")

PII = ["Ali Rezaei", "Sara Ahmadi", "Reza Karimi", "12345", "67890", "11111",
       "SECRET_TOKEN_123", "SECRET_VALUE", "Secret Page Title", "user-999"]


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        try:
            yield b
        finally:
            b.close()


def _capture(page, context, out_dir):
    diag = cap._diagnostics(page)
    production = cap._production_summary(page)
    files = cap._capture_all(page, context, str(out_dir), _dt.datetime.now())
    report = cap._build_report(diag, production, files, _dt.datetime.now())
    cap._write_report_and_readme(str(out_dir), report)
    return diag, production, files, report


def test_self_test_passes():
    assert cap._self_test() == 0


def test_all_four_artifacts_written(browser, tmp_path):
    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        page.set_content(cap._SELF_TEST_HTML)
        _diag, _prod, files, report = _capture(page, ctx, tmp_path)
        assert files["page_full.html"]["ok"]
        assert files["page_structure.html"]["ok"]
        assert files["page_full.png"]["ok"]
        # MHTML support varies; assert it was *attempted* without crashing.
        assert "ok" in files["page_full.mhtml"]
        assert os.path.isfile(str(tmp_path / "capture_report.json"))
        assert os.path.isfile(str(tmp_path / "README.txt"))
        assert report["overall"] == "PASS"
    finally:
        ctx.close()


def test_page_full_html_is_rendered_dom_with_real_content(browser, tmp_path):
    """page_full.html is the raw rendered DOM — it keeps real text and classes."""
    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        page.set_content(cap._SELF_TEST_HTML)
        _diag, _prod, files, _rep = _capture(page, ctx, tmp_path)
        full = open(files["page_full.html"]["path"], encoding="utf-8").read()
        assert "Ali Rezaei" in full
        assert "bg-brand-50" in full
    finally:
        ctx.close()


def test_page_structure_is_sanitized(browser, tmp_path):
    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        page.set_content(cap._SELF_TEST_HTML)
        _diag, _prod, files, _rep = _capture(page, ctx, tmp_path)
        struct = open(files["page_structure.html"]["path"], encoding="utf-8").read()
        assert "[TEXT]" in struct
        assert "bg-brand-50" in struct
        assert "<script" not in struct.lower()
        assert "href=" not in struct.lower()
        assert "value=" not in struct.lower()
        for pii in PII:
            assert pii not in struct, f"structure leaked {pii!r}"
    finally:
        ctx.close()


def test_report_json_has_no_pii(browser, tmp_path):
    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        page.set_content(cap._SELF_TEST_HTML)
        _diag, _prod, _files, _rep = _capture(page, ctx, tmp_path)
        blob = open(str(tmp_path / "capture_report.json"), encoding="utf-8").read()
        for pii in PII:
            assert pii not in blob, f"report leaked {pii!r}"
        parsed = json.loads(blob)
        assert parsed["cards"]["count"] == 3
        assert "ready_state" in parsed
        assert "element_count" in parsed
    finally:
        ctx.close()


def test_mhtml_failure_does_not_block_html(browser, tmp_path, monkeypatch):
    """If MHTML capture fails, HTML must still be written."""
    def boom(*_a, **_k):
        raise RuntimeError("simulated CDP failure")

    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        page.set_content(cap._SELF_TEST_HTML)
        monkeypatch.setattr(ctx, "new_cdp_session", boom)
        _diag, _prod, files, report = _capture(page, ctx, tmp_path)
        assert files["page_full.html"]["ok"] is True
        assert files["page_full.mhtml"]["ok"] is False
        assert files["page_full.html"]["path"]
        # Report still produced, still reflects the capture.
        assert report["cards"]["count"] == 3
    finally:
        ctx.close()


def test_screenshot_failure_does_not_block_html(browser, tmp_path, monkeypatch):
    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        page.set_content(cap._SELF_TEST_HTML)
        monkeypatch.setattr(page, "screenshot", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no png")))
        _diag, _prod, files, _rep = _capture(page, ctx, tmp_path)
        assert files["page_full.html"]["ok"] is True
        assert files["page_full.png"]["ok"] is False
    finally:
        ctx.close()


def test_blocked_403_saves_html_but_reports_fail(browser, tmp_path):
    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        page.set_content(
            "<html><body><div>Access Denied | Error Code: 403 | "
            "Server Code: 4106</div></body></html>"
        )
        _diag, _prod, files, report = _capture(page, ctx, tmp_path)
        assert files["page_full.html"]["ok"] is True   # page still saved
        assert report["overall"] == "FAIL"
        assert report["access"]["blocked_403"] is True
    finally:
        ctx.close()


def test_empty_page_still_saved_but_fails(browser, tmp_path):
    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        page.set_content("<html><body><main><p>nothing</p></main></body></html>")
        _diag, _prod, files, report = _capture(page, ctx, tmp_path)
        assert files["page_full.html"]["ok"] is True
        assert report["overall"] == "FAIL"
        assert report["cards"]["count"] == 0
    finally:
        ctx.close()


def test_no_indefinite_wait_constructs():
    """Guard against reintroducing an unbounded wait.

    Checked against executable statements only, so the docstring (which *mentions*
    networkidle to explain why it is avoided) does not trip the test.
    """
    import ast

    tree = ast.parse(inspect.getsource(cap))
    call_names: set[str] = set()
    goto_without_timeout: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                call_names.add(func.attr)
                if func.attr == "goto":
                    kwargs = {kw.arg for kw in node.keywords}
                    if "timeout" not in kwargs:
                        goto_without_timeout.append(ast.dump(node)[:80])
    assert "wait_for_selector" not in call_names, "wait_for_selector can block indefinitely"
    assert not goto_without_timeout, f"goto without timeout: {goto_without_timeout}"
    # networkidle must never be passed as a wait_until value.
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value == "networkidle":
            raise AssertionError("networkidle used as a wait_until value")


def test_capture_profile_is_separate_from_app():
    """The capture tool must not share the app's (possibly locked) profile."""
    from services import auto_sync_service as ass

    app_profile = os.path.abspath(ass._get_browser_data_dir())
    cap_profile = os.path.abspath(cap._capture_profile_dir())
    assert app_profile != cap_profile
    assert "capture" in cap_profile.replace("\\", "/")


def test_output_dir_is_gitignored():
    import subprocess

    result = subprocess.run(
        ["git", "check-ignore", "auto_sync_capture/x.html"],
        cwd=PROJECT_ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, "auto_sync_capture/ is not gitignored"

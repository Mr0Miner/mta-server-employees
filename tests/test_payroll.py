"""Tests for the payroll (حقوق) feature: rules, validation, storage and auto-fetch parsing.

Everything runs against a throwaway database in a temp directory. No browser,
network or GUI is used; ``settings.json`` is redirected to the temp directory too.
"""

from __future__ import annotations

import os
import sys
import tempfile

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.models import Employee  # noqa: E402
from core.payroll import (  # noqa: E402
    COUNT_FIELDS,
    DEFAULT_PAYROLL_SETTINGS,
    LEADER_RANK,
    PayrollInput,
    PayrollRow,
    calculate,
    fixed_salary_for,
    format_amount,
    normalize_payroll_settings,
    parse_count,
    top_members,
)
from services.payroll_fetch_service import (  # noqa: E402
    fetch_member_activity,
    parse_activity_text,
    pick_card_index,
)
from services.payroll_service import PayrollService, PayrollValidationError  # noqa: E402


RATES = {
    "shift_amount": 100,
    "mini_rp_amount": 10,
    "gst_amount": 20,
    "fw_amount": 5,
    "fixed_salaries": {"1": 1000, "2": 2000, "3": 3000, "4": 0, "5": 0, "6": 0, "7": 0, "8": 500},
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

class _FakeSettings:
    """Stands in for AppSettings: only the ``payroll`` property is needed."""

    def __init__(self, payroll):
        self._payroll = normalize_payroll_settings(payroll)

    @property
    def payroll(self):
        return dict(self._payroll)

    @payroll.setter
    def payroll(self, value):
        self._payroll = normalize_payroll_settings(value)


@pytest.fixture()
def db():
    from core.database import Database

    workdir = tempfile.mkdtemp(prefix="mta_payroll_")
    database = Database(os.path.join(workdir, "payroll.db"))
    yield database
    database.close()


@pytest.fixture()
def service(db):
    return PayrollService(db, _FakeSettings(RATES))


def _add(db, name, referral, rank):
    emp = Employee(name=name, referral=referral, job_role=rank, join_date="2024-01-01")
    emp.id = db.add_employee(emp)
    return emp


FULL = {"activity_panel": "50", "mini_rp": "3", "gst": "2", "shifts": "4", "fw": "1"}


# ---------------------------------------------------------------------------
# Whole-number parsing
# ---------------------------------------------------------------------------

def test_parse_count_accepts_plain_persian_and_separated_numbers():
    assert parse_count("12") == 12
    assert parse_count("۱۲") == 12
    assert parse_count("١٢") == 12
    assert parse_count("1,250,000") == 1250000
    assert parse_count(" 0 ") == 0


@pytest.mark.parametrize("bad", ["", "   ", "-1", "2.5", "abc", "1e3", None])
def test_parse_count_rejects_non_whole_numbers(bad):
    with pytest.raises(ValueError):
        parse_count(bad)


# ---------------------------------------------------------------------------
# Settings normalization
# ---------------------------------------------------------------------------

def test_defaults_when_settings_missing():
    cleaned = normalize_payroll_settings(None)
    assert cleaned == DEFAULT_PAYROLL_SETTINGS
    assert set(cleaned["fixed_salaries"]) == {str(r) for r in range(1, 9)}


def test_invalid_values_fall_back_to_zero_and_leader_is_dropped():
    cleaned = normalize_payroll_settings(
        {
            "shift_amount": "abc",
            "mini_rp_amount": -5,
            "gst_amount": "1,000",
            "fw_amount": True,
            "fixed_salaries": {"1": "700", "9": 99999, "2": None},
        }
    )
    assert cleaned["shift_amount"] == 0
    assert cleaned["mini_rp_amount"] == 0
    assert cleaned["gst_amount"] == 1000
    assert cleaned["fw_amount"] == 0
    assert cleaned["fixed_salaries"]["1"] == 700
    assert cleaned["fixed_salaries"]["2"] == 0
    assert "9" not in cleaned["fixed_salaries"]


def test_leader_has_no_fixed_salary():
    assert fixed_salary_for(RATES, LEADER_RANK) == 0
    assert fixed_salary_for(RATES, 3) == 3000


# ---------------------------------------------------------------------------
# Calculation
# ---------------------------------------------------------------------------

def test_calculation_uses_configured_rates_and_adds_fixed_salary():
    values = PayrollInput(activity_panel=50, mini_rp=3, gst=2, shifts=4, fw=1)
    result = calculate(values, normalize_payroll_settings(RATES), fixed=1000)
    assert result.shifts_pay == 4 * 100
    assert result.mini_rp_pay == 3 * 10
    assert result.gst_pay == 2 * 20
    assert result.fw_pay == 1 * 5
    assert result.calculated == 400 + 30 + 40 + 5
    assert result.fixed == 1000
    assert result.total == result.calculated + 1000
    assert result.activity_panel == 50  # informational, never multiplied


def test_zero_rates_give_only_the_fixed_salary():
    values = PayrollInput(shifts=10, mini_rp=10, gst=10, fw=10)
    result = calculate(values, normalize_payroll_settings(None), fixed=0)
    assert result.calculated == 0
    assert result.total == 0


def test_top_members_excludes_leader_and_orders_by_total():
    def row(emp_id, name, rank, total):
        values = PayrollInput()
        base = calculate(values, normalize_payroll_settings(None), fixed=0)
        from dataclasses import replace
        return PayrollRow(emp_id, name, rank, replace(base, total=total))

    rows = [
        row(1, "Ali", 3, 500),
        row(2, "Boss", LEADER_RANK, 99999),
        row(3, "Reza", 2, 900),
        row(4, "Ahmad", 1, 900),
        row(5, "Sara", 4, 100),
    ]
    top = top_members(rows)
    assert [r.name for r in top] == ["Ahmad", "Reza", "Ali"]  # tie broken by name
    assert all(r.rank != LEADER_RANK for r in top)


def test_format_amount_groups_thousands():
    assert format_amount(1250000) == "1,250,000"
    assert format_amount(0) == "0"


# ---------------------------------------------------------------------------
# Service: members, validation, saving, final list
# ---------------------------------------------------------------------------

def test_leader_is_not_a_payable_member(db, service):
    _add(db, "Leader", "L1", LEADER_RANK)
    member = _add(db, "Member", "M1", 2)
    ids = [e.id for e in service.payable_members()]
    assert member.id in ids
    assert all(int(e.job_role) != LEADER_RANK for e in service.payable_members())


def test_save_entry_validates_every_field(db, service):
    member = _add(db, "Member", "M1", 2)
    raw = dict(FULL)
    raw["gst"] = ""
    with pytest.raises(PayrollValidationError) as exc:
        service.save_entry(member, raw)
    assert exc.value.field == "gst" and exc.value.reason == "empty"

    raw["gst"] = "2.5"
    with pytest.raises(PayrollValidationError) as exc:
        service.save_entry(member, raw)
    assert exc.value.reason == "invalid"
    assert service.get_entry(member.id) is None  # nothing stored on failure


def test_leader_cannot_be_saved(db, service):
    leader = _add(db, "Leader", "L1", LEADER_RANK)
    with pytest.raises(PermissionError):
        service.save_entry(leader, FULL)


def test_save_and_final_list_totals_match_rates(db, service):
    member = _add(db, "Member", "M1", 2)
    result = service.save_entry(member, FULL)
    assert result.total == 4 * 100 + 3 * 10 + 2 * 20 + 1 * 5 + 2000

    rows = service.build_rows()
    assert len(rows) == 1 and rows[0].result.total == result.total


def test_changing_rates_recalculates_saved_entries(db, service):
    member = _add(db, "Member", "M1", 1)
    service.save_entry(member, FULL)
    before = service.build_rows()[0].result.total
    service.settings.payroll = {**RATES, "shift_amount": 200}
    after = service.build_rows()[0].result.total
    assert after - before == 4 * 100  # 4 shifts, +100 per shift


def test_leader_never_appears_in_final_list(db, service):
    leader = _add(db, "Leader", "L1", LEADER_RANK)
    # Force an entry directly (e.g. left over from an earlier version).
    db.upsert_payroll_entry(leader.id, {f: 5 for f in COUNT_FIELDS}, "2026-01-01 00:00:00")
    assert all(r.employee_id != leader.id for r in service.build_rows())


def test_pending_count_and_clear_all(db, service):
    a = _add(db, "A", "A1", 1)
    _add(db, "B", "B1", 2)
    assert service.pending_count() == 2
    service.save_entry(a, FULL)
    assert service.pending_count() == 1
    service.clear_all_entries()
    assert service.pending_count() == 2
    assert service.build_rows() == []


def test_entries_survive_reopening_the_database(tmp_path):
    from core.database import Database

    path = str(tmp_path / "persist.db")
    first = Database(path)
    member = _add(first, "Member", "M1", 3)
    PayrollService(first, _FakeSettings(RATES)).save_entry(member, FULL)
    first.close()

    second = Database(path)
    try:
        entries = second.get_payroll_entries()
        assert entries[member.id]["shifts"] == 4
    finally:
        second.close()


def test_deleting_an_employee_removes_their_payroll_entry(db, service):
    member = _add(db, "Member", "M1", 3)
    service.save_entry(member, FULL)
    db.delete_employee(member.id)
    assert member.id not in db.get_payroll_entries()


# ---------------------------------------------------------------------------
# Auto-fetch parsing and URL safety (no browser involved)
# ---------------------------------------------------------------------------

PERSIAN_PAGE = """
پنل اکتیویتی: ۱,۲۵۰
مینی آرپی : ۷
جی‌اس‌تی: ۴
شیفت‌ها: ۱۲
FW: ۳
"""


def test_parse_persian_labels_and_digits():
    found = parse_activity_text(PERSIAN_PAGE)
    assert found == {"activity_panel": 1250, "mini_rp": 7, "gst": 4, "shifts": 12, "fw": 3}


def test_parse_english_labels():
    text = "Activity: 80\nMini RP 5\nGST: 6\nShifts 9\nFW: 2"
    found = parse_activity_text(text)
    assert found == {"activity_panel": 80, "mini_rp": 5, "gst": 6, "shifts": 9, "fw": 2}


def test_missing_labels_are_left_out_not_guessed():
    found = parse_activity_text("شیفت‌ها: 3\nنامربوط 99")
    assert found == {"shifts": 3}
    assert parse_activity_text("") == {}


def test_pick_card_index_matches_whole_rsid_only():
    cards = ["Ali\nRSID 123456\nRank 3", "Reza\nRSID 12345\nRank 2", "Sara\nRSID 99"]
    assert pick_card_index(cards, "RSID 12345") == 1
    assert pick_card_index(cards, "۱۲۳۴۵۶") == 0          # Persian digits accepted
    assert pick_card_index(cards, "RSID 1234") is None      # no partial match
    assert pick_card_index(cards, "RSID 555") is None
    assert pick_card_index(cards, "") is None


def test_fw_label_variants_are_read():
    assert parse_activity_text("FW Count (Tedad Fw): 4") == {"fw": 4}
    assert parse_activity_text("FW: ۶") == {"fw": 6}
    assert parse_activity_text("تعداد FW: 2") == {"fw": 2}
    assert parse_activity_text("Tedad Fw: 9") == {"fw": 9}


def test_fetch_without_referral_returns_not_found_and_all_fields_missing():
    result = fetch_member_activity("")
    assert result.error == "not_found"
    assert result.values == {}
    assert set(result.missing) == set(COUNT_FIELDS)

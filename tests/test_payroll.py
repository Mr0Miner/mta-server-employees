"""Tests for the payroll (حقوق) feature: rules, activity panel, validation and storage.

Everything runs against a throwaway database in a temp directory. No browser,
network or GUI is used. The activity-table fixture is synthetic: it copies the
site's table structure but contains no real member data.
"""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import replace
from datetime import date, timedelta
from html.parser import HTMLParser

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.models import Employee  # noqa: E402

from core.jalali import format_jalali, gregorian_to_jalali, jalali_to_gregorian, parse_site_date  # noqa: E402
from core.payroll import (  # noqa: E402
    ACTIVITY_KEYS,
    ACTIVITY_PRICES_KEY,
    COUNT_FIELDS,
    DEFAULT_PAYROLL_SETTINGS,
    FW_PERCENT_KEY,
    LEADER_RANK,
    PERIOD_END_KEY,
    PayrollInput,
    PayrollRow,
    SHIFT_FIELDS,
    activity_totals,
    calculate,
    fixed_salary_for,
    format_activity_summary,
    format_amount,
    format_shift_summary,
    fw_deduction,
    make_activity,
    normalize_payroll_settings,
    parse_activity_rows,
    parse_count,
    parse_site_number,
    period_for,
    period_payload,
    top_members,
)

from services.payroll_fetch_service import (  # noqa: E402
    ActivityFetch,
    fetch_activity_panel,
    pick_card_index,
    read_panel_rows,
)
from services.payroll_service import PayrollService, PayrollValidationError  # noqa: E402


RATES = {
    "shift_revive_amount": 100,
    "shift_paziresh_amount": 60,
    "shift_havaee_amount": 150,
    "shift_lv_amount": 45,
    "rp_15_amount": 15,
    "rp_30_amount": 30,
    "rp_60_amount": 60,
    "mini_rp_15_amount": 15,
    "mini_rp_30_amount": 30,
    "gst_amount": 20,
    FW_PERCENT_KEY: 10,
    ACTIVITY_PRICES_KEY: {key: 0 for key in ACTIVITY_KEYS},
    "fixed_salaries": {"1": 1000, "2": 2000, "3": 3000, "4": 0, "5": 0, "6": 0, "7": 0, "8": 500},
}

# Synthetic panel in the site's layout: header + one row per day, "-" for zero.
PANEL_HTML = """
<div class="card"><table>
<thead><tr>
  <th><span>تاریخ (شمسی / Tarikh)</span></th>
  <th><span>Faction Duty Time</span></th>
  <th><span>Accept Service</span></th>
  <th><span>Revive Other Player</span></th>
  <th><span>Heal Other Player</span></th>
  <th><span>OP Ambulance</span></th>
  <th><span>Tasfie Other Player</span></th>
</tr></thead>
<tbody>
  <tr><td>۴ دی ۱۴۰۵ (امروز)</td><td>70</td><td>20</td><td>10</td><td>-</td><td>-</td><td>-</td></tr>
  <tr><td>۳ دی ۱۴۰۵</td><td>1,200</td><td>5</td><td>4</td><td>2</td><td>-</td><td>1</td></tr>
  <tr><td>۲ دی ۱۴۰۵</td><td>-</td><td>-</td><td>-</td><td>-</td><td>-</td><td>-</td></tr>
</tbody>
</table></div>
"""


class _TableRows(HTMLParser):
    """Collects the rows of the first table (test helper; mirrors the browser extraction)."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self._row = None
        self._cell = None
        self._in_table = False

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._in_table = True
        elif tag == "tr" and self._in_table:
            self._row = []
            self.rows.append(self._row)
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None
        elif tag == "table":
            self._in_table = False

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def _panel_rows(html: str):
    parser = _TableRows()
    parser.feed(html)
    return parser.rows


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


# Revive 4, Paziresh 2, Havaee 1, LV 0 · RP 30: 6 · mini RP 30: 3 · GST 2 · FW 1
FULL = {"shifts_revive": "4", "shifts_paziresh": "2", "shifts_havaee": "1", "shifts_lv": "0",
        "rp_15": "0", "rp_30": "6", "rp_60": "0", "mini_rp_15": "0", "mini_rp_30": "3",
        "gst": "2", "fw": "1"}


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


def test_site_dash_means_zero():
    assert parse_site_number("-") == 0
    assert parse_site_number("") == 0
    assert parse_site_number("۱,۲۰۰") == 1200


# ---------------------------------------------------------------------------
# Calendar: Persian dates and the 7-day activity period
# ---------------------------------------------------------------------------

def test_jalali_known_dates_match_nowruz():
    assert gregorian_to_jalali(date(2026, 3, 21)) == (1405, 1, 1)
    assert gregorian_to_jalali(date(2025, 3, 21)) == (1404, 1, 1)
    assert jalali_to_gregorian(1403, 1, 1) == date(2024, 3, 20)
    assert jalali_to_gregorian(1405, 10, 4) == date(2026, 12, 25)


def test_jalali_round_trip_over_many_days():
    start = date(1990, 1, 1)
    for offset in range(0, 3000, 7):
        day = start + timedelta(days=offset)
        assert jalali_to_gregorian(*gregorian_to_jalali(day)) == day


def test_site_date_text_and_typed_dates_are_read():
    expected = date(2026, 12, 25)
    assert parse_site_date("۴ دی ۱۴۰۵ (امروز)") == expected
    assert parse_site_date("1405/10/04") == expected
    assert parse_site_date("۱۴۰۵/۱۰/۰۴") == expected
    assert parse_site_date("2026-12-25") == expected
    assert parse_site_date("31 اسفند ۱۴۰۴") is None      # 1404 has no 31st of Esfand
    assert parse_site_date("junk") is None
    assert format_jalali(date(2026, 12, 24)) == "۳ دی ۱۴۰۵"


def test_period_is_tuesday_back_to_previous_wednesday():
    # Thursday 2026-12-24: the window is Wed 16 Dec .. Tue 22 Dec (the example in the spec).
    start, end = period_for(date(2026, 12, 24), 1)
    assert start == date(2026, 12, 16) and start.weekday() == 2   # Wednesday
    assert end == date(2026, 12, 22) and end.weekday() == 1       # Tuesday
    assert (end - start).days == 6                                # 7 days inclusive


def test_period_on_a_tuesday_ends_that_day():
    assert period_for(date(2026, 12, 22), 1)[1] == date(2026, 12, 22)


def test_period_uses_the_configured_end_day():
    start, end = period_for(date(2026, 12, 24), 4)   # Friday
    assert end == date(2026, 12, 18) and end.weekday() == 4
    assert (end - start).days == 6


def test_default_period_end_is_tuesday_and_bad_value_falls_back():
    assert DEFAULT_PAYROLL_SETTINGS[PERIOD_END_KEY] == 1
    assert normalize_payroll_settings({PERIOD_END_KEY: 9})[PERIOD_END_KEY] == 1


# ---------------------------------------------------------------------------
# Settings normalization
# ---------------------------------------------------------------------------

def test_defaults_when_settings_missing():
    cleaned = normalize_payroll_settings(None)
    assert cleaned == DEFAULT_PAYROLL_SETTINGS
    assert set(cleaned["fixed_salaries"]) == {str(r) for r in range(1, 9)}
    assert cleaned["rp_30_amount"] == 0 and cleaned["rp_60_amount"] == 0
    assert cleaned[FW_PERCENT_KEY] == 10


def test_invalid_values_fall_back_to_zero_and_leader_is_dropped():
    cleaned = normalize_payroll_settings(
        {
            "shift_revive_amount": "abc",
            "mini_rp_15_amount": -5,
            "gst_amount": "1,000",
            "fixed_salaries": {"1": "700", "9": 99999, "2": None},
        }
    )
    assert cleaned["shift_revive_amount"] == 0
    assert cleaned["mini_rp_15_amount"] == 0
    assert cleaned["gst_amount"] == 1000
    assert cleaned["fixed_salaries"]["1"] == 700
    assert cleaned["fixed_salaries"]["2"] == 0
    assert "9" not in cleaned["fixed_salaries"]
    assert "activity_url" not in cleaned


def test_old_single_shift_and_rp_rates_are_used_for_the_new_keys():
    cleaned = normalize_payroll_settings({"shift_amount": 80, "rp_amount": 7, "mini_rp_amount": 9})
    assert cleaned["shift_revive_amount"] == 80
    assert cleaned["shift_paziresh_amount"] == 80
    assert cleaned["shift_havaee_amount"] == 80
    assert cleaned["rp_15_amount"] == 7 and cleaned["rp_30_amount"] == 7 and cleaned["rp_60_amount"] == 7
    assert cleaned["mini_rp_15_amount"] == 9 and cleaned["mini_rp_30_amount"] == 9
    assert cleaned["shift_lv_amount"] == 0          # LV is new: nothing to inherit


def test_old_fw_amount_is_not_used_as_a_money_rate():
    cleaned = normalize_payroll_settings({"fw_amount": 5})
    assert cleaned[FW_PERCENT_KEY] == 10
    assert "fw_amount" not in cleaned


def test_fw_percent_setting_is_read_and_capped():
    assert normalize_payroll_settings({FW_PERCENT_KEY: 15})[FW_PERCENT_KEY] == 15
    assert normalize_payroll_settings({FW_PERCENT_KEY: 500})[FW_PERCENT_KEY] == 100


def test_leader_has_no_fixed_salary():
    assert fixed_salary_for(RATES, LEADER_RANK) == 0
    assert fixed_salary_for(RATES, 3) == 3000


# ---------------------------------------------------------------------------
# Activity panel: parsing the daily table
# ---------------------------------------------------------------------------

def test_parse_panel_table_builds_daily_records_with_iso_dates():
    days = parse_activity_rows(_panel_rows(PANEL_HTML))
    assert len(days) == 3
    assert days[0] == {
        "date": "2026-12-25",
        "duty": 70, "accept": 20, "revive": 10, "heal": 0, "op_ambulance": 0, "tasfie": 0,
    }
    assert days[1]["date"] == "2026-12-24" and days[1]["duty"] == 1200 and days[1]["tasfie"] == 1


def test_positional_fallback_when_headers_are_unknown():
    rows = [["تاریخ", "a", "b", "c", "d", "e", "f"], ["۱ دی ۱۴۰۵", "5", "6", "7", "8", "9", "10"]]
    days = parse_activity_rows(rows)
    assert days[0]["duty"] == 5 and days[0]["tasfie"] == 10


def test_unreadable_row_is_skipped_not_guessed():
    header = ["تاریخ", "Faction Duty Time", "Accept Service", "Revive Other Player",
              "Heal Other Player", "OP Ambulance", "Tasfie Other Player"]
    rows = [header, ["۱ دی ۱۴۰۵", "10", "x", "1", "1", "1", "1"],
            ["۲ دی ۱۴۰۵", "10", "2", "1", "1", "1", "1"]]
    days = parse_activity_rows(rows)
    assert [d["date"] for d in days] == ["2026-12-23"]


def test_no_table_gives_no_days():
    assert parse_activity_rows([]) == []
    assert read_panel_rows([]).error == "no_table"
    assert read_panel_rows(_panel_rows(PANEL_HTML)).error == ""


# Late December 2026: the window Wed 23 Dec .. Tue 29 Dec holds all three fixture days.
IN_WINDOW_TODAY = date(2026, 12, 30)
# Thursday 24 Dec: the window Wed 16 .. Tue 22 Dec holds none of them.
OUT_OF_WINDOW_TODAY = date(2026, 12, 24)


def test_auto_mode_counts_only_rows_inside_the_seven_day_period():
    days = parse_activity_rows(_panel_rows(PANEL_HTML))
    activity = make_activity(days=days)
    inside = activity_totals(activity, IN_WINDOW_TODAY, 1)
    assert inside == {"duty": 1270, "accept": 25, "revive": 14, "heal": 2, "op_ambulance": 0, "tasfie": 1}
    assert activity_totals(activity, OUT_OF_WINDOW_TODAY, 1) == {key: 0 for key in ACTIVITY_KEYS}


def test_stored_period_keeps_totals_fixed_when_the_date_moves_on():
    days = parse_activity_rows(_panel_rows(PANEL_HTML))
    saved = make_activity(days=days, period=period_payload(date(2026, 12, 23), date(2026, 12, 29)))
    assert activity_totals(saved, OUT_OF_WINDOW_TODAY, 1)["duty"] == 1270


def test_manual_mode_counts_manual_rows_only():
    days = parse_activity_rows(_panel_rows(PANEL_HTML))
    manual_rows = [{"date": "2026-12-01", "duty": 5, "accept": 0, "revive": 0,
                    "heal": 0, "op_ambulance": 0, "tasfie": 0}]
    activity = make_activity(days=days, manual_days=manual_rows, mode="manual")
    totals = activity_totals(activity, IN_WINDOW_TODAY, 1)
    assert totals["duty"] == 5 and totals["accept"] == 0
    # Manual rows are counted even outside the 7-day period.
    assert activity_totals(activity, OUT_OF_WINDOW_TODAY, 1)["duty"] == 5


def test_legacy_manual_totals_still_count_when_no_rows_exist():
    assert activity_totals({"manual": {"duty": 42}})["duty"] == 42
    assert activity_totals(None) == {key: 0 for key in ACTIVITY_KEYS}


def test_activity_summary_text_lists_all_categories():
    text = format_activity_summary({"duty": 1270, "accept": 25, "revive": 14,
                                    "heal": 2, "op_ambulance": 0, "tasfie": 1})
    assert "Duty 1,270" in text and "Tasfie 1" in text and "OP 0" in text


# ---------------------------------------------------------------------------
# Calculation
# ---------------------------------------------------------------------------

def test_fw_deduction_is_percent_of_calculated_per_fw():
    values = PayrollInput(counts={"shifts_revive": 10, "fw": 2})   # 10 × 100 = 1000
    result = calculate(values, normalize_payroll_settings(RATES), fixed=1000)
    assert result.pays["shifts_revive"] == 1000
    assert result.pays["fw"] == -200                              # 2 FW × 10 %
    assert result.fw_deduction == 200
    assert result.calculated == 800
    assert result.total == 800 + 1000                             # fixed is not reduced


def test_fw_deduction_rounds_half_up_and_is_capped():
    assert fw_deduction(925, 1, 10) == 93       # 92.5 -> 93
    assert fw_deduction(925, 2, 10) == 185      # exact
    assert fw_deduction(100, 9, 10) == 50       # at most 5 FW = 50 %
    assert fw_deduction(100, 0, 10) == 0
    assert fw_deduction(10, 5, 100) == 10       # never more than the base


def test_rp_30_and_rp_60_are_priced_separately():
    values = PayrollInput(counts={"rp_30": 3, "rp_60": 2})
    result = calculate(values, normalize_payroll_settings(RATES), fixed=0)
    assert result.pays["rp_30"] == 3 * 30
    assert result.pays["rp_60"] == 2 * 60
    assert result.counts["rp_30"] == 3 and result.counts["rp_60"] == 2


def test_calculation_uses_configured_rates_and_adds_fixed_salary():
    values = PayrollInput(counts={"shifts_revive": 4, "shifts_paziresh": 2, "shifts_havaee": 1,
                                  "shifts_lv": 2, "rp_15": 1, "rp_30": 6, "rp_60": 0,
                                  "mini_rp_15": 1, "mini_rp_30": 3, "gst": 2, "fw": 1})
    result = calculate(values, normalize_payroll_settings(RATES), fixed=1000)
    assert result.pays["shifts_revive"] == 4 * 100
    assert result.pays["shifts_paziresh"] == 2 * 60
    assert result.pays["shifts_havaee"] == 1 * 150
    assert result.pays["shifts_lv"] == 2 * 45
    assert result.pays["rp_15"] == 1 * 15
    assert result.pays["rp_30"] == 6 * 30
    assert result.pays["mini_rp_15"] == 1 * 15
    assert result.pays["mini_rp_30"] == 3 * 30
    assert result.pays["gst"] == 2 * 20
    assert result.shifts_total == 9
    assert result.shifts_pay == 400 + 120 + 150 + 90
    base = (400 + 120 + 150 + 90) + 15 + 180 + 15 + 90 + 40      # 1100
    assert result.calculated == base - 110                          # FW 1 = 10 % of 1100
    assert result.fixed == 1000
    assert result.total == result.calculated + 1000


def test_lv_shift_is_paid_in_payroll_but_not_in_the_shift_log():
    from core.constants import SHIFT_TYPES
    assert "LV" not in SHIFT_TYPES                  # shift logging is unchanged
    assert "shifts_lv" in SHIFT_FIELDS
    values = PayrollInput(counts={"shifts_lv": 3})
    result = calculate(values, normalize_payroll_settings(RATES), fixed=0)
    assert result.pays["shifts_lv"] == 3 * 45 and result.calculated == 135
    assert "LV 3" in format_shift_summary(result.counts)


def test_mini_rp_15_and_30_are_priced_separately():
    values = PayrollInput(counts={"mini_rp_15": 4, "mini_rp_30": 2})
    result = calculate(values, normalize_payroll_settings(RATES), fixed=0)
    assert result.pays["mini_rp_15"] == 4 * 15
    assert result.pays["mini_rp_30"] == 2 * 30


def test_rp_15_is_priced():
    result = calculate(PayrollInput(counts={"rp_15": 5}), normalize_payroll_settings(RATES), fixed=0)
    assert result.pays["rp_15"] == 5 * 15


def test_activity_columns_are_priced_per_point_and_added_to_calculated():
    days = parse_activity_rows(_panel_rows(PANEL_HTML))
    prices = {"duty": 1, "accept": 2, "revive": 3, "heal": 4, "op_ambulance": 5, "tasfie": 6}
    rates = {**RATES, ACTIVITY_PRICES_KEY: prices}
    result = calculate(PayrollInput(activity=make_activity(days=days)),
                       normalize_payroll_settings(rates), fixed=0, today=IN_WINDOW_TODAY)
    # 1270·1 + 25·2 + 14·3 + 2·4 + 0·5 + 1·6
    assert result.activity_pay == 1270 + 50 + 42 + 8 + 0 + 6 == 1376
    assert result.calculated == 1376
    # FW deduction applies to the calculated salary, including the activity pay.
    with_fw = calculate(PayrollInput(counts={"fw": 1}, activity=make_activity(days=days)),
                        normalize_payroll_settings(rates), fixed=0, today=IN_WINDOW_TODAY)
    assert with_fw.calculated == 1376 - 138


def test_activity_prices_default_to_zero_and_outside_the_period_pay_nothing():
    days = parse_activity_rows(_panel_rows(PANEL_HTML))
    assert normalize_payroll_settings(None)[ACTIVITY_PRICES_KEY] == {k: 0 for k in ACTIVITY_KEYS}
    priced = normalize_payroll_settings({**RATES, ACTIVITY_PRICES_KEY: {"duty": 2}})
    assert calculate(PayrollInput(activity=make_activity(days=days)), priced, 0,
                     today=OUT_OF_WINDOW_TODAY).activity_pay == 0
    assert normalize_payroll_settings({ACTIVITY_PRICES_KEY: {"duty": "-4", "accept": "1,000"}})[
        ACTIVITY_PRICES_KEY]["duty"] == 0
    assert normalize_payroll_settings({ACTIVITY_PRICES_KEY: {"accept": "1,000"}})[
        ACTIVITY_PRICES_KEY]["accept"] == 1000


def test_activity_does_not_change_money():
    days = parse_activity_rows(_panel_rows(PANEL_HTML))
    plain = calculate(PayrollInput(counts={"shifts_revive": 2}), normalize_payroll_settings(RATES), fixed=0)
    with_panel = calculate(
        PayrollInput(counts={"shifts_revive": 2}, activity=make_activity(days=days)),
        normalize_payroll_settings(RATES),
        fixed=0,
        today=IN_WINDOW_TODAY,
    )
    assert with_panel.total == plain.total
    assert with_panel.activity["duty"] == 1270


def test_zero_defaults_give_zero_money():
    values = PayrollInput(counts={f: 0 for f in COUNT_FIELDS})
    result = calculate(values, normalize_payroll_settings(None), fixed=0)
    assert result.calculated == 0 and result.total == 0 and result.fw_deduction == 0


def test_zero_rates_give_only_the_fixed_salary():
    values = PayrollInput(counts={"shifts_revive": 10, "shifts_havaee": 10, "shifts_lv": 10,
                                  "rp_15": 10, "rp_30": 10, "rp_60": 10,
                                  "mini_rp_15": 10, "mini_rp_30": 10, "gst": 10, "fw": 0})
    result = calculate(values, normalize_payroll_settings(None), fixed=0)
    assert result.calculated == 0
    assert result.total == 0


def test_top_members_excludes_leader_and_orders_by_total():
    def row(emp_id, name, rank, total):
        base = calculate(PayrollInput(), normalize_payroll_settings(None), fixed=0)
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


def test_save_entry_validates_every_count(db, service):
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


def test_fw_is_capped_at_five(db, service):
    member = _add(db, "Member", "M1", 2)
    assert service.parse_values({**FULL, "fw": "5"})["fw"] == 5
    with pytest.raises(PayrollValidationError) as exc:
        service.save_entry(member, {**FULL, "fw": "6"})
    assert exc.value.field == "fw" and exc.value.reason == "too_many"
    assert service.get_entry(member.id) is None


def test_leader_cannot_be_saved(db, service):
    leader = _add(db, "Leader", "L1", LEADER_RANK)
    with pytest.raises(PermissionError):
        service.save_entry(leader, FULL)


def test_save_entry_totals_match_rates(db, service):
    member = _add(db, "Member", "M1", 2)
    result = service.save_entry(member, FULL)
    base = (4 * 100 + 2 * 60 + 1 * 150) + 6 * 30 + 3 * 30 + 2 * 20       # 980
    assert result.calculated == base - 98                                 # FW 1 = 10 %
    assert result.total == base - 98 + 2000
    rows = service.build_rows()
    assert len(rows) == 1 and rows[0].result.total == result.total


def test_changing_rates_recalculates_saved_entries(db, service):
    member = _add(db, "Member", "M1", 1)
    service.save_entry(member, {**FULL, "fw": "0"})
    before = service.build_rows()[0].result.total
    service.settings.payroll = {**RATES, "shift_revive_amount": 200}
    after = service.build_rows()[0].result.total
    assert after - before == 4 * 100  # 4 Revive shifts, +100 each


def test_counts_only_save_keeps_the_activity_panel(db, service):
    member = _add(db, "Member", "M1", 1)
    days = parse_activity_rows(_panel_rows(PANEL_HTML))
    service.save_entry(member, FULL, activity=make_activity(days=days))
    service.save_entry(member, {**FULL, "shifts_revive": "9"})  # no activity passed
    stored = service.get_entry(member.id)
    assert stored.count("shifts_revive") == 9
    assert len(stored.activity["days"]) == 3


def test_activity_round_trips_through_the_database(tmp_path):
    from core.database import Database

    path = str(tmp_path / "persist.db")
    first = Database(path)
    member = _add(first, "Member", "M1", 3)
    days = parse_activity_rows(_panel_rows(PANEL_HTML))
    manual = [{"date": "2026-12-01", "duty": 5, "accept": 0, "revive": 0,
               "heal": 0, "op_ambulance": 0, "tasfie": 0}]
    PayrollService(first, _FakeSettings(RATES)).save_entry(
        member, FULL,
        activity=make_activity(days=days, manual_days=manual, mode="manual",
                               period=period_payload(date(2026, 12, 23), date(2026, 12, 29))))
    first.close()

    second = Database(path)
    try:
        entry = second.get_payroll_entries()[member.id]
        assert entry["shifts_revive"] == 4 and entry["shifts_paziresh"] == 2
        assert entry["shifts_havaee"] == 1 and entry["shifts_lv"] == 0
        assert entry["rp_30"] == 6 and entry["rp_60"] == 0 and entry["rp_15"] == 0
        assert entry["mini_rp_30"] == 3 and entry["mini_rp_15"] == 0
        assert entry["fw"] == 1
        assert entry["activity"]["mode"] == "manual"
        assert entry["activity"]["manual_days"][0]["duty"] == 5
        assert entry["activity"]["days"][0]["date"] == "2026-12-25"
        assert entry["activity"]["period"] == {"start": "2026-12-23", "end": "2026-12-29"}
    finally:
        second.close()


def test_leader_never_appears_in_final_list(db, service):
    leader = _add(db, "Leader", "L1", LEADER_RANK)
    db.upsert_payroll_entry(leader.id, {f: 5 for f in COUNT_FIELDS}, {}, "2026-01-01 00:00:00")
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


def test_deleting_an_employee_removes_their_payroll_entry(db, service):
    member = _add(db, "Member", "M1", 3)
    service.save_entry(member, FULL)
    db.delete_employee(member.id)
    assert member.id not in db.get_payroll_entries()


def test_old_afdbl_column_is_migrated_and_new_rp_columns_added(tmp_path):
    import sqlite3
    from core.database import Database

    path = str(tmp_path / "old.db")
    raw = sqlite3.connect(path)
    raw.executescript(
        """
        CREATE TABLE employees(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT,
            referral TEXT UNIQUE, job_role INTEGER, join_date TEXT);
        INSERT INTO employees(name, referral, job_role, join_date) VALUES ('A', '1', 2, '2024-01-01');
        CREATE TABLE payroll_entries(employee_id INTEGER PRIMARY KEY,
            activity_panel INTEGER NOT NULL DEFAULT 0, mini_rp INTEGER NOT NULL DEFAULT 0,
            gst INTEGER NOT NULL DEFAULT 0, shifts INTEGER NOT NULL DEFAULT 0,
            afdbl INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
        INSERT INTO payroll_entries VALUES (1, 0, 5, 1, 2, 7, 'x');
        """
    )
    raw.commit()
    raw.close()
    db = Database(path)
    try:
        entry = db.get_payroll_entries()[1]
        # Old dev column "shifts" is not carried over; the new columns start at 0.
        assert entry["fw"] == 7 and entry["shifts_revive"] == 0
        assert entry["rp_15"] == 0 and entry["rp_30"] == 0 and entry["rp_60"] == 0
        assert entry["mini_rp_15"] == 0 and entry["mini_rp_30"] == 0 and entry["shifts_lv"] == 0
        assert entry["activity"] == {}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Card matching and fetch guards (no browser involved)
# ---------------------------------------------------------------------------

def test_pick_card_index_matches_whole_rsid_only():
    cards = ["Ali\nRSID 123456\nRank 3", "Reza\nRSID 12345\nRank 2", "Sara\nRSID 99"]
    assert pick_card_index(cards, "RSID 12345") == 1
    assert pick_card_index(cards, "۱۲۳۴۵۶") == 0          # Persian digits accepted
    assert pick_card_index(cards, "RSID 1234") is None      # no partial match
    assert pick_card_index(cards, "RSID 555") is None
    assert pick_card_index(cards, "") is None


def test_fetch_without_referral_returns_not_found():
    result = fetch_activity_panel("")
    assert isinstance(result, ActivityFetch)
    assert result.error == "not_found"
    assert result.days == []


def test_fetch_result_defaults_are_empty():
    result = ActivityFetch()
    assert result.days == [] and result.error == ""

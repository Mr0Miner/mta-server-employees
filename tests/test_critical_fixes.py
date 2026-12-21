"""Regression tests for the critical fixes.

Every test runs against a throwaway database copy in a temp directory. The
project's real ``employees.db``, ``settings.json`` and .env are never touched,
and no network or GUI is involved.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import types

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.models import Employee  # noqa: E402


@pytest.fixture()
def tmp_db():
    """A fresh, empty database (schema built on open), isolated from the real one.

    It used to copy the live ``employees.db``; once a real Auto-Sync populated
    that file the copy leaked its rows into tests that assert exact counts.
    Building the schema on a clean file keeps tests hermetic.
    """
    from core.database import Database

    workdir = tempfile.mkdtemp(prefix="mta_test_")
    path = os.path.join(workdir, "test.db")
    db = Database(path)
    db.close()  # creates the schema (employees/logs/shifts/ranks) on an empty file
    yield path
    shutil.rmtree(workdir, ignore_errors=True)


@pytest.fixture()
def empty_db():
    """An empty file for tests that build their own legacy schema."""
    workdir = tempfile.mkdtemp(prefix="mta_legacy_")
    path = os.path.join(workdir, "legacy.db")
    conn = sqlite3.connect(path)
    conn.close()
    yield path
    shutil.rmtree(workdir, ignore_errors=True)


def _seed(db, count=10):
    emps = [
        Employee(name=f"E{i}", referral=f"R{i:03d}", job_role=1, join_date="2024-01-01")
        for i in range(count)
    ]
    db.add_employees_batch(emps)


# --------------------------------------------------------------------------
# BUG-005 — update config must fail closed in a frozen build
# --------------------------------------------------------------------------
def test_update_config_frozen_without_baked_module_refuses_everything(monkeypatch):
    from updates import update_config

    monkeypatch.setattr(update_config, "_FILE", None)
    monkeypatch.setattr(update_config, "_BAKED_ERROR", None)
    monkeypatch.setattr(update_config, "_frozen", lambda: True)
    monkeypatch.delitem(sys.modules, "update_config_baked", raising=False)

    assert update_config.is_configured() is False
    assert update_config.manifest_url() == ""
    assert update_config.public_key() == ""
    assert update_config.baked_config_error() is not None


def test_update_config_frozen_with_baked_module_works(monkeypatch):
    from updates import update_config

    module = types.ModuleType("update_config_baked")
    module.VERSION = "9.9.9"
    module.MANIFEST_URL = "https://example/manifest.json"
    module.CONTENT_MANIFEST_URL = "https://example/content.json"
    module.PUBLIC_KEY = "PUB"
    monkeypatch.setitem(sys.modules, "update_config_baked", module)
    monkeypatch.setattr(update_config, "_FILE", None)
    monkeypatch.setattr(update_config, "_BAKED_ERROR", None)
    monkeypatch.setattr(update_config, "_frozen", lambda: True)

    assert update_config.is_configured() is True
    assert update_config.current_version() == "9.9.9"
    assert update_config.public_key() == "PUB"


# --------------------------------------------------------------------------
# BUG-001 — an active mobile session must never hand out its token
# --------------------------------------------------------------------------
def test_mobile_create_does_not_leak_existing_token(tmp_db):
    from core.database import Database
    from mobile.mobile_shift_service import MobileShiftService

    service = MobileShiftService(Database(tmp_db))
    try:
        first = service.create_session(timeout_seconds=60)
        assert first["created"] is True and first["token"]

        second = service.create_session(timeout_seconds=60)
        assert second["created"] is False
        assert second.get("token") is None, "active session token was disclosed"

        status = service.get_status()
        assert "token" not in status, "status payload disclosed the token"
        assert status["active"] is True
    finally:
        service.db.close()


def test_mobile_release_then_new_token(tmp_db):
    from core.database import Database
    from mobile.mobile_shift_service import MobileShiftService

    service = MobileShiftService(Database(tmp_db))
    try:
        first = service.create_session(timeout_seconds=60)
        service.release(token=first["token"])
        second = service.create_session(timeout_seconds=60)
        assert second["created"] is True and second["token"]
        assert service.validate_token(second["token"]) is True
        assert service.validate_token(first["token"]) is False
    finally:
        service.db.close()


# --------------------------------------------------------------------------
# BUG-002 — an incomplete scrape must not delete local employees
# --------------------------------------------------------------------------
def test_partial_scrape_deletes_nothing(tmp_db):
    from core.database import Database
    from services.auto_sync_service import ScrapedMember, sync_to_database

    db = Database(tmp_db)
    try:
        _seed(db, 10)
        logs: list[str] = []
        result = sync_to_database(
            [ScrapedMember(name="a", referral="R000", rank=1),
             ScrapedMember(name="b", referral="R001", rank=1)],
            db,
            on_log=logs.append,
        )
        assert result.removed == 0, "partial scrape deleted records"
        assert db.get_employee_count() == 10
        assert any("incomplete" in m for m in logs)
    finally:
        db.close()


def test_complete_scrape_still_removes_departures(tmp_db):
    from core.database import Database
    from services.auto_sync_service import ScrapedMember, sync_to_database

    db = Database(tmp_db)
    try:
        _seed(db, 10)
        scraped = [
            ScrapedMember(name=f"E{i}", referral=f"R{i:03d}", rank=1)
            for i in range(10)
            if i != 7
        ]
        result = sync_to_database(scraped, db, on_log=lambda m: None)
        assert result.removed == 1
        assert db.get_employee_count() == 9
    finally:
        db.close()


def test_small_roster_cleanup_still_allowed(tmp_db):
    """The guard must not block legitimate cleanup of a genuinely tiny roster."""
    from core.database import Database
    from services.auto_sync_service import ScrapedMember, sync_to_database

    db = Database(tmp_db)
    try:
        _seed(db, 2)  # below MIN_ROSTER_FOR_CLEANUP
        result = sync_to_database(
            [ScrapedMember(name="E0", referral="R000", rank=1)], db, on_log=lambda m: None
        )
        assert result.removed == 1
        assert db.get_employee_count() == 1
    finally:
        db.close()


# --------------------------------------------------------------------------
# BUG-010 — legacy databases must open instead of crashing
# --------------------------------------------------------------------------
_LEGACY_EMPLOYEES = (
    "CREATE TABLE employees(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
    "referral TEXT UNIQUE NOT NULL, job_role INTEGER NOT NULL "
    "CHECK(job_role BETWEEN 1 AND 9), join_date TEXT NOT NULL);"
)
_CURRENT_SHIFTS = (
    "CREATE TABLE shifts(id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id INTEGER NOT NULL, "
    "employee_name TEXT NOT NULL, location TEXT NOT NULL, duration_minutes INTEGER NOT NULL "
    "CHECK(duration_minutes BETWEEN 15 AND 35), shift_type TEXT NOT NULL DEFAULT 'Paziresh', "
    "start_time TEXT NOT NULL, end_time TEXT NOT NULL, "
    "FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE);"
)


def _legacy_db(path, script):
    conn = sqlite3.connect(path)
    conn.executescript(script)
    conn.commit()
    conn.close()
    return path


def test_legacy_logs_table_without_id_column_migrates(empty_db):
    from core.database import Database

    path = _legacy_db(
        empty_db,
        _LEGACY_EMPLOYEES
        + "CREATE TABLE logs(action TEXT, created_at TEXT);"
        + "INSERT INTO logs VALUES('hello','2024-01-01'),('world','2024-01-02');"
        + _CURRENT_SHIFTS,
    )
    db = Database(path)
    try:
        rows = db.conn.execute(
            "SELECT action_text, timestamp FROM logs ORDER BY log_id"
        ).fetchall()
        assert len(rows) == 2, "legacy log rows were lost"
    finally:
        db.close()


def test_legacy_shifts_duration_bound_widened(empty_db):
    from core.database import Database

    path = _legacy_db(
        empty_db,
        _LEGACY_EMPLOYEES
        + "CREATE TABLE logs(log_id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "action_text TEXT NOT NULL, timestamp TEXT NOT NULL);"
        + "CREATE TABLE shifts(id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id INTEGER NOT NULL, "
        "employee_name TEXT NOT NULL, location TEXT NOT NULL, duration_minutes INTEGER NOT NULL "
        "CHECK(duration_minutes BETWEEN 15 AND 25), shift_type TEXT NOT NULL DEFAULT 'Revive', "
        "start_time TEXT NOT NULL, end_time TEXT NOT NULL, "
        "FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE);"
        + "INSERT INTO employees(name,referral,job_role,join_date) "
        "VALUES('E1','REF1',1,'2024-01-01');"
        + "INSERT INTO shifts(employee_id,employee_name,location,duration_minutes,"
        "shift_type,start_time,end_time) "
        "VALUES(1,'E1','Loc',20,'Revive','2024-01-01 10:00:00','2024-01-01 10:20:00');",
    )
    db = Database(path)
    try:
        declared = db.conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='shifts'"
        ).fetchone()[0]
        assert "BETWEEN 15 AND 35" in declared
        assert db.conn.execute("SELECT COUNT(*) FROM shifts").fetchone()[0] == 1
    finally:
        db.close()


# --------------------------------------------------------------------------
# BUG-004 — an empty type filter must not widen to "every active shift"
# --------------------------------------------------------------------------
class _StubShift:
    def __init__(self, shift_id, employee_id, shift_type, employee_name):
        self.shift_id = shift_id
        self.employee_id = employee_id
        self.shift_type = shift_type
        self.employee_name = employee_name


class _StubVar:
    def __init__(self, value):
        self._value = value

    def get(self):
        return self._value


def _run_end_shift(filter_value, active_shifts):
    """Drive ``ShiftTab._end_shift`` with stubs; return the shift ids it targeted."""
    from ui.shift_tab import ShiftTab

    ended_ids: list[int] = []
    warned: list[str] = []

    tab = object.__new__(ShiftTab)
    tab._mobile_locked = False
    tab._mobile_service = None
    tab._end_selected_employee = None
    tab._end_type_var = _StubVar(filter_value)
    tab.active_shifts = active_shifts
    tab.i18n = types.SimpleNamespace(
        t=lambda key, **kw: key,
        job_label=lambda r: str(r),
    )
    tab.shift_service = types.SimpleNamespace(
        build_end_output=lambda stype, name: f"{stype}|{name}",
        end_shift=lambda sid: ended_ids.append(sid),
    )
    tab._notified_shift_ids = set()
    tab._expired_shift_ids = set()
    tab.output_var = types.SimpleNamespace(set=lambda v: None)
    tab.output_entry = types.SimpleNamespace(configure=lambda **kw: None)
    tab._copy_to_clipboard = lambda out: False
    tab._maybe_auto_paste = lambda out: None
    tab._guard_mobile_locked = lambda: False
    tab.on_change = lambda: None
    tab._refresh_active = lambda: None
    tab._update_capacity_hint = lambda: None

    import ui.shift_tab as module

    original_notify = module.show_notification
    module.show_notification = lambda kind, title=None, message=None: warned.append(message)
    try:
        ShiftTab._end_shift(tab)
    finally:
        module.show_notification = original_notify

    return ended_ids, warned


def test_empty_type_filter_does_not_end_everything():
    shifts = [
        _StubShift(1, 10, "Revive", "Alice"),
        _StubShift(2, 11, "Paziresh", "Bob"),
    ]
    ended, warned = _run_end_shift("Havaee", shifts)  # no Havaee shifts exist
    assert ended == [], f"bulk-ended shifts: {ended}"
    assert warned == ["shift.end_no_members"]


def test_matching_type_filter_still_ends_those_shifts():
    shifts = [
        _StubShift(1, 10, "Revive", "Alice"),
        _StubShift(2, 11, "Havaee", "Bob"),
        _StubShift(3, 12, "Havaee", "Carol"),
    ]
    ended, warned = _run_end_shift("Havaee", shifts)
    assert sorted(ended) == [2, 3], f"wrong targets: {ended}"
    assert warned == ["shift.end_success"]


def test_no_filter_still_bulk_ends():
    shifts = [_StubShift(1, 10, "Revive", "Alice"), _StubShift(2, 11, "Paziresh", "Bob")]
    ended, warned = _run_end_shift("", shifts)
    assert sorted(ended) == [1, 2]
    assert warned == ["shift.end_success"]


# --------------------------------------------------------------------------
# BUG-019 — a protected rank must not be deletable through any UI path
# --------------------------------------------------------------------------
def test_protected_rank_cannot_be_deleted(tmp_db):
    from core.database import Database
    from services.employee_service import EmployeeService, ValidationError

    db = Database(tmp_db)
    try:
        svc = EmployeeService(db)
        protected = svc.add_employee("Boss", "BOSS01", 9, "2024-01-01")
        normal = svc.add_employee("Newbie", "NEWB01", 1, "2024-01-01")

        with pytest.raises(ValidationError):
            svc.delete_employee(protected.id)

        # The protected row must survive; deleting a normal one must still work.
        assert svc.get_employee_by_id(protected.id) is not None
        svc.delete_employee(normal.id)
        assert svc.get_employee_by_id(normal.id) is None
    finally:
        db.close()


# --------------------------------------------------------------------------
# BUG-008 — online DB config must not be reported as "verified"
# --------------------------------------------------------------------------
def test_online_db_error_keys_exist_in_both_languages():
    from core.i18n import TEXT

    for lang in ("en", "fa"):
        table = TEXT.get(lang)
        assert table is not None, f"missing {lang} string table"
        assert "err.host_required" in table, f"{lang}: missing err.host_required"
        assert "err.online_db_unavailable" in table, f"{lang}: missing err.online_db_unavailable"


def test_online_db_config_is_never_falsely_marked_verified(tmp_db, monkeypatch):
    """Saving an online DB config must not be reported as a successful test.

    The Database layer is SQLite-only, so the Settings tab cannot actually
    reach a Postgres server. It must fail loudly instead of claiming success.
    """
    from core.database import Database
    from services.auto_sync_service import get_target_database

    db = Database(tmp_db)
    try:
        with pytest.raises(RuntimeError):
            get_target_database("online")
    finally:
        db.close()


# --------------------------------------------------------------------------
# BUG-012 — backups must be consistent, complete and restorable
# --------------------------------------------------------------------------
def _populate(db, count=25):
    from core.models import Employee

    db.add_employees_batch([
        Employee(name=f"E{i}", referral=f"BK{i:04d}", job_role=(i % 9) + 1,
                 join_date="2024-01-01")
        for i in range(count)
    ])


def test_backup_of_populated_database_is_complete(tmp_db):
    import sqlite3
    from core.database import Database
    from services.backup_service import BackupService, BackupError

    workdir = tempfile.mkdtemp(prefix="mta_bk_")
    try:
        db = Database(tmp_db)
        _populate(db, 25)
        expected = db.get_employee_count()
        assert expected == 25

        backups_dir = os.path.join(workdir, "backups")
        svc = BackupService(db, backups_dir=backups_dir)
        path = svc.create_backup()
        assert os.path.isfile(path)

        BackupService.verify(path)

        # Restore into a separate database file and compare contents.
        restored = os.path.join(workdir, "restored.db")
        shutil.copy(path, restored)
        conn = sqlite3.connect(restored)
        try:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            got = conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
            names = [
                r[0] for r in conn.execute(
                    "SELECT name FROM employees ORDER BY name"
                )
            ]
        finally:
            conn.close()
        assert got == expected
        assert names == sorted(f"E{i}" for i in range(25))
        db.close()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def test_backup_survives_concurrent_writes(tmp_db):
    """A backup taken while another connection writes must still be complete."""
    import sqlite3
    from core.database import Database
    from services.backup_service import BackupService

    workdir = tempfile.mkdtemp(prefix="mta_bk_")
    try:
        db = Database(tmp_db)
        _populate(db, 10)
        svc = BackupService(db, backups_dir=os.path.join(workdir, "backups"))

        stop = False

        def writer():
            conn = sqlite3.connect(tmp_db, timeout=10)
            try:
                i = 0
                while not stop:
                    conn.execute(
                        "INSERT INTO employees (name, referral, job_role, join_date)"
                        " VALUES (?,?,?,?)",
                        (f"W{i}", f"WR{i:05d}", 1, "2024-01-01"),
                    )
                    conn.commit()
                    i += 1
            except sqlite3.Error:
                pass
            finally:
                conn.close()

        t = threading.Thread(target=writer, daemon=True)
        t.start()
        try:
            # One backup while writes are in flight is enough to prove the
            # snapshot is coherent; looping just makes the suite slow.
            path = svc.create_backup()
            BackupService.verify(path)
        finally:
            stop = True
            t.join(timeout=5)

        final = svc.create_backup()
        BackupService.verify(final)

        conn = sqlite3.connect(final)
        try:
            # Every pre-existing row must be present, plus whatever the writer
            # committed before the snapshot.
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0] >= 10
        finally:
            conn.close()
        db.close()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def test_failed_backup_is_removed_and_raises(tmp_db):
    """A backup that cannot be written must not leave a file that looks valid."""
    from core.database import Database
    from services.backup_service import BackupError, BackupService

    db = Database(tmp_db)
    try:
        # A destination that is a directory makes the write fail.
        bad_dir = os.path.join(os.path.dirname(tmp_db), "bad_backups")
        os.makedirs(bad_dir, exist_ok=True)
        svc = BackupService(db, backups_dir=bad_dir)

        created = []
        real = svc._backup_path

        def fake_path():
            p = real()
            os.makedirs(p, exist_ok=True)   # path is a directory -> write fails
            created.append(p)
            return p

        svc._backup_path = fake_path
        with pytest.raises(BackupError):
            svc.create_backup()
        # No file should remain at the reported destination.
        assert not os.path.isfile(created[0])
    finally:
        db.close()


def test_verify_rejects_truncated_backup(tmp_db):
    from services.backup_service import BackupError, BackupService

    workdir = tempfile.mkdtemp(prefix="mta_bk_")
    try:
        bogus = os.path.join(workdir, "broken.db")
        with open(bogus, "wb") as handle:
            handle.write(b"SQLite format 3\x00" + b"\x00" * 100)
        with pytest.raises(BackupError):
            BackupService.verify(bogus)

        empty = os.path.join(workdir, "empty.db")
        open(empty, "wb").close()
        with pytest.raises(BackupError):
            BackupService.verify(empty)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def test_two_backups_in_one_second_do_not_collide(tmp_db):
    from core.database import Database
    from services.backup_service import BackupService

    workdir = tempfile.mkdtemp(prefix="mta_bk_")
    try:
        db = Database(tmp_db)
        _populate(db, 5)
        svc = BackupService(db, backups_dir=os.path.join(workdir, "backups"))
        first = svc.create_backup()
        second = svc.create_backup()
        assert first != second
        assert os.path.isfile(first) and os.path.isfile(second)
        db.close()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# --------------------------------------------------------------------------
# BUG-009 — the online DB password must not sit in plaintext settings.json
# --------------------------------------------------------------------------
class _TmpSettings:
    """AppSettings wired to a throwaway settings file."""

    def __init__(self, path):
        import core.app_settings as mod

        self._mod = mod
        self._path = path
        self._real = mod._settings_path
        mod._settings_path = lambda: path

    def __enter__(self):
        return self._mod.AppSettings()

    def __exit__(self, *exc):
        self._mod._settings_path = self._real
        return False


def test_online_db_password_is_stored_encrypted(tmp_path):
    import json

    from core.app_settings import AppSettings

    settings_file = str(tmp_path / "settings.json")
    with _TmpSettings(settings_file):
        s = AppSettings()
        s.online_db_config = {
            "host": "db.example.com",
            "port": "5432",
            "database": "mta",
            "user": "mta_user",
            "password": "S3cret-DB-Pass",
        }

        # The on-disk settings file must not contain the plaintext password.
        raw = json.load(open(settings_file, encoding="utf-8"))
        blob = json.dumps(raw)
        assert "S3cret-DB-Pass" not in blob, "password written in plaintext"
        stored_cfg = raw.get("online_db_config", {})
        assert stored_cfg.get("password") != "S3cret-DB-Pass"

        # And it must still be readable back.
        reread = AppSettings()
        got = reread.online_db_config
        assert got["password"] == "S3cret-DB-Pass"
        assert got["host"] == "db.example.com"
        assert got["database"] == "mta"


def test_legacy_plaintext_password_is_migrated(tmp_path):
    """An install that already stored the password in plaintext must be moved
    to secure storage, and only once the encrypted copy round-trips."""
    import json

    from core.app_settings import AppSettings

    settings_file = str(tmp_path / "settings.json")
    legacy = {
        "online_db_config": {
            "host": "db.example.com",
            "port": "5432",
            "database": "mta",
            "user": "mta_user",
            "password": "LegacyPlainPass",
        }
    }
    with open(settings_file, "w", encoding="utf-8") as handle:
        json.dump(legacy, handle)

    with _TmpSettings(settings_file):
        s = AppSettings()
        cfg = s.online_db_config           # triggers migration
        assert cfg["password"] == "LegacyPlainPass"

        raw = json.load(open(settings_file, encoding="utf-8"))
        assert "LegacyPlainPass" not in json.dumps(raw), "plaintext not removed"

        reread = AppSettings()
        assert reread.online_db_config["password"] == "LegacyPlainPass"


def test_password_not_written_when_secure_storage_unavailable(tmp_path):
    """If DPAPI/keyring are unavailable the password must be dropped, not saved
    in plaintext."""
    import json

    import core.app_settings as mod

    settings_file = str(tmp_path / "settings.json")
    with _TmpSettings(settings_file):
        real = mod._dpapi_encrypt
        mod._dpapi_encrypt = lambda plaintext: None
        try:
            s = mod.AppSettings()
            s.online_db_config = {
                "host": "h", "port": "5432", "database": "d",
                "user": "u", "password": "VerySecret",
            }
            raw = json.load(open(settings_file, encoding="utf-8"))
            assert "VerySecret" not in json.dumps(raw), "fell back to plaintext"
        finally:
            mod._dpapi_encrypt = real


# --------------------------------------------------------------------------
# UNC-001 — legacy databases must migrate without losing rows
# --------------------------------------------------------------------------
_LEGACY_LOGS = (
    "CREATE TABLE logs(log_id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "action_text TEXT NOT NULL, timestamp TEXT NOT NULL);"
)
# A pre-shifts-type database: no shift_type column, narrow duration bound.
_LEGACY_SHIFTS = (
    "CREATE TABLE shifts(id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "employee_id INTEGER NOT NULL, employee_name TEXT NOT NULL, location TEXT NOT NULL, "
    "duration_minutes INTEGER NOT NULL CHECK(duration_minutes BETWEEN 15 AND 25), "
    "start_time TEXT NOT NULL, end_time TEXT NOT NULL, "
    "FOREIGN KEY(employee_id) REFERENCES employees(id) ON DELETE CASCADE);"
)
# The oldest shape seen in git history: logs had no id/action_text split.
_ANCIENT_LOGS = (
    "CREATE TABLE logs(action TEXT NOT NULL, created_at TEXT NOT NULL);"
)


def _make_legacy_db(path, employees=3, logs=5, shifts=2, ancient_logs=False):
    conn = sqlite3.connect(path)
    conn.execute(_LEGACY_EMPLOYEES)
    conn.execute(_ANCIENT_LOGS if ancient_logs else _LEGACY_LOGS)
    conn.execute(_LEGACY_SHIFTS)
    for i in range(employees):
        conn.execute(
            "INSERT INTO employees (name, referral, job_role, join_date) VALUES (?,?,?,?)",
            (f"Historic{i}", f"HIST{i:03d}", (i % 9) + 1, "2023-05-01"),
        )
    for i in range(logs):
        if ancient_logs:
            conn.execute(
                "INSERT INTO logs (action, created_at) VALUES (?,?)",
                (f"legacy action {i}", "2023-05-01 10:00:00"),
            )
        else:
            conn.execute(
                "INSERT INTO logs (action_text, timestamp) VALUES (?,?)",
                (f"legacy action {i}", "2023-05-01 10:00:00"),
            )
    for i in range(shifts):
        conn.execute(
            "INSERT INTO shifts (employee_id, employee_name, location, duration_minutes,"
            " start_time, end_time) VALUES (?,?,?,?,?,?)",
            (i + 1, f"Historic{i}", "Orzhans", 20,
             "2023-05-01 10:00:00", "2023-05-01 10:20:00"),
        )
    conn.commit()
    conn.close()


def test_legacy_database_migrates_without_data_loss(tmp_path):
    from core.database import Database

    path = str(tmp_path / "legacy.db")
    _make_legacy_db(path, employees=3, logs=5, shifts=2)

    db = Database(path)
    try:
        assert db.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.get_employee_count() == 3, "employee rows lost"
        names = [e.name for e in db.get_all_employees()]
        assert names == ["Historic0", "Historic1", "Historic2"]

        log_count = db.conn.execute("SELECT COUNT(*) FROM logs").fetchone()[0]
        assert log_count == 5, f"log rows lost: {log_count}"

        # shifts must have gained the shift_type column, with rows preserved
        cols = [r[1] for r in db.conn.execute("PRAGMA table_info(shifts)")]
        assert "shift_type" in cols
        shift_count = db.conn.execute("SELECT COUNT(*) FROM shifts").fetchone()[0]
        assert shift_count == 2, "shift rows lost"
        # the default must be applied to pre-existing rows
        types = {
            r[0] for r in db.conn.execute("SELECT shift_type FROM shifts")
        }
        assert types == {"Paziresh"}
    finally:
        db.close()


def test_legacy_shifts_duration_bound_widened_and_out_of_range_clamped(tmp_path):
    from core.database import Database

    path = str(tmp_path / "legacy.db")
    _make_legacy_db(path, employees=2, logs=0, shifts=0)
    conn = sqlite3.connect(path)
    # The legacy CHECK would reject these on insert, so bypass it to build the
    # "bad data exists" state a long-lived database can genuinely reach.
    conn.execute("PRAGMA ignore_check_constraints = ON")
    conn.execute(
        "INSERT INTO shifts (employee_id, employee_name, location, duration_minutes,"
        " start_time, end_time) VALUES (1,'A','Orzhans',10,'t','t')"
    )
    # 60 is outside the new 15..35 bound; the migration clamps rather than fail
    conn.execute(
        "INSERT INTO shifts (employee_id, employee_name, location, duration_minutes,"
        " start_time, end_time) VALUES (1,'B','Orzhans',60,'t','t')"
    )
    conn.commit()
    conn.close()

    db = Database(path)
    try:
        durations = sorted(
            r[0] for r in db.conn.execute("SELECT duration_minutes FROM shifts")
        )
        assert durations == [15, 35], f"out-of-range durations not clamped: {durations}"
    finally:
        db.close()


def test_migration_is_idempotent(tmp_path):
    """Opening the same database twice must not duplicate or drop rows."""
    from core.database import Database

    path = str(tmp_path / "legacy.db")
    _make_legacy_db(path, employees=4, logs=6, shifts=3)

    first = Database(path)
    try:
        counts = (
            first.get_employee_count(),
            first.conn.execute("SELECT COUNT(*) FROM logs").fetchone()[0],
            first.conn.execute("SELECT COUNT(*) FROM shifts").fetchone()[0],
        )
    finally:
        first.close()

    second = Database(path)
    try:
        assert (
            second.get_employee_count(),
            second.conn.execute("SELECT COUNT(*) FROM logs").fetchone()[0],
            second.conn.execute("SELECT COUNT(*) FROM shifts").fetchone()[0],
        ) == counts
        assert second.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        second.close()


def test_ancient_logs_table_without_id_column_survives(tmp_path):
    """The oldest logs shape has no log_id at all; migration must not abort
    Database() construction."""
    from core.database import Database

    path = str(tmp_path / "ancient.db")
    _make_legacy_db(path, employees=2, logs=4, shifts=0, ancient_logs=True)

    db = Database(path)
    try:
        assert db.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.get_employee_count() == 2
        cols = [r[1] for r in db.conn.execute("PRAGMA table_info(logs)")]
        assert "action_text" in cols and "timestamp" in cols
    finally:
        db.close()


# --------------------------------------------------------------------------
# BUG-014 — manifest validation
# --------------------------------------------------------------------------
def test_compare_versions_orders_prereleases_correctly():
    from updates.update_manifest import compare_versions

    assert compare_versions("1.5.0", "1.4.9") > 0
    assert compare_versions("1.4.9", "1.5.0") < 0
    assert compare_versions("1.5.0", "1.5.0") == 0
    # a final release beats its own pre-release
    assert compare_versions("1.5.0", "1.5.0-beta2") > 0
    assert compare_versions("1.5.0-beta2", "1.5.0") < 0
    # pre-release ordering must not be plain string comparison
    assert compare_versions("1.5.0-beta10", "1.5.0-beta2") > 0


def test_prerelease_sorting_is_numeric_not_lexical():
    """`beta10` must be newer than `beta2`; a plain string compare gets this
    backwards."""
    from updates.update_manifest import compare_versions, is_newer

    assert is_newer("1.5.0-beta10", "1.5.0-beta2") is True
    assert is_newer("1.5.0-beta2", "1.5.0-beta10") is False


def test_malformed_version_is_rejected_not_coerced():
    from updates.update_manifest import is_newer, parse_version

    assert is_newer("not-a-version", "1.0.0") is False
    assert is_newer("1.0.0", "not-a-version") is False
    assert is_newer("", "1.0.0") is False
    try:
        parse_version("1.2.3.4.5")
    except ValueError:
        pass
    else:
        raise AssertionError("malformed version was accepted")


def test_manifest_with_bad_sha256_is_dropped():
    """A malformed digest must reject the manifest, not be compared later."""
    from updates.update_manifest import _parse_update

    good = {
        "version": "1.0.0", "url": "https://x/app.zip",
        "sha256": "a" * 64, "sig": "b" * 64,
    }
    assert _parse_update(good) is not None

    for bad in ("", "abc", "z" * 64, "A" * 63, "a" * 65):
        entry = dict(good, sha256=bad)
        assert _parse_update(entry) is None, f"accepted bad sha256: {bad!r}"


def test_manifest_missing_required_fields_is_dropped():
    from updates.update_manifest import _parse_update

    base = {"version": "1.0.0", "url": "https://x/a.zip",
            "sha256": "a" * 64, "sig": "b" * 64}
    assert _parse_update(base) is not None
    for field in ("version", "url", "sha256", "sig"):
        entry = dict(base)
        entry.pop(field)
        assert _parse_update(entry) is None, f"missing {field} was accepted"


def test_published_at_parsing():
    from updates.update_manifest import _parse_published_at, _parse_update

    assert _parse_published_at("2026-01-02") == "2026-01-02"
    assert _parse_published_at("2026-01-02T03:04:05Z") == "2026-01-02T03:04:05Z"
    assert _parse_published_at("") == ""
    # garbage is dropped rather than passed through as a comparison value
    assert _parse_published_at("not a date") == ""
    assert _parse_published_at(None) == ""


def test_is_stale_blocks_replayed_manifest():
    from updates.update_manifest import UpdateInfo, is_stale

    def info(published):
        return UpdateInfo(
            version="1.1.0", url="https://x/a.zip", size=1,
            sha256="a" * 64, sig="b" * 64, published_at=published,
        )

    # A manifest re-served after we acted on it is stale.
    assert is_stale(info("2026-01-02T00:00:00Z"), "2026-01-02T00:00:00Z") is True
    # An older release re-served later is also stale.
    assert is_stale(info("2026-01-01T00:00:00Z"), "2026-01-02T00:00:00Z") is True
    # A genuinely newer release is not.
    assert is_stale(info("2026-01-03T00:00:00Z"), "2026-01-02T00:00:00Z") is False
    # Nothing recorded yet -> never stale.
    assert is_stale(info("2026-01-01T00:00:00Z"), "") is False


def test_downgrade_is_never_offered():
    from updates.update_manifest import is_newer

    assert is_newer("1.0.0", "2.0.0") is False
    assert is_newer("0.9.9", "2.0.0") is False


# --------------------------------------------------------------------------
# BUG-013 — a failed update must never leave the install unbootable
# --------------------------------------------------------------------------
def _fake_frozen_apply(tmp_path, monkeypatch, exe_name="MTA Employees.exe"):
    """Wire update_apply into a fake frozen layout and return its namespace."""
    from updates import update_apply

    base = tmp_path / "install"
    base.mkdir()
    exe = base / exe_name
    exe.write_bytes(b"OLD-BINARY")
    monkeypatch.setattr(update_apply, "is_frozen", lambda: True)
    monkeypatch.setattr(update_apply, "app_dir", lambda: str(base))
    monkeypatch.setattr(update_apply, "current_exe", lambda: str(exe))
    return update_apply, str(exe), str(base)


def test_health_marker_written_only_when_requested(tmp_path, monkeypatch):
    mod, exe, base = _fake_frozen_apply(tmp_path, monkeypatch)
    marker = os.path.join(base, mod.HEALTH_MARKER)
    assert not os.path.exists(marker)
    mod.write_health_marker()
    assert os.path.isfile(marker)
    # source runs must not touch the filesystem
    monkeypatch.setattr(mod, "is_frozen", lambda: False)
    mod.write_health_marker()


def test_recover_rolls_back_when_marker_missing(tmp_path, monkeypatch):
    """A .old left behind with no health marker means the swap happened but the
    new build never came up -> restore the old binary."""
    mod, exe, base = _fake_frozen_apply(tmp_path, monkeypatch)
    with open(exe, "wb") as handle:
        handle.write(b"NEW-BROKEN")
    with open(exe + mod.BACKUP_SUFFIX, "wb") as handle:
        handle.write(b"OLD-GOOD")

    assert mod.recover_if_needed() is True
    assert open(exe, "rb").read() == b"OLD-GOOD"
    assert not os.path.exists(exe + mod.BACKUP_SUFFIX)


def test_recover_does_nothing_when_marker_present(tmp_path, monkeypatch):
    mod, exe, base = _fake_frozen_apply(tmp_path, monkeypatch)
    with open(exe, "wb") as handle:
        handle.write(b"NEW-GOOD")
    with open(exe + mod.BACKUP_SUFFIX, "wb") as handle:
        handle.write(b"OLD")
    mod.write_health_marker()

    assert mod.recover_if_needed() is False
    assert open(exe, "rb").read() == b"NEW-GOOD"


def test_recover_does_nothing_without_backup(tmp_path, monkeypatch):
    mod, exe, base = _fake_frozen_apply(tmp_path, monkeypatch)
    assert mod.recover_if_needed() is False
    assert open(exe, "rb").read() == b"OLD-BINARY"


def test_recover_does_nothing_outside_frozen_build(tmp_path, monkeypatch):
    from updates import update_apply

    monkeypatch.setattr(update_apply, "is_frozen", lambda: False)
    assert update_apply.recover_if_needed() is False
    assert update_apply.rollback() is False


def test_bootstrap_restores_backup_when_new_process_never_reports_healthy():
    """The generated PowerShell must put the old binary back on failure."""
    from updates import update_apply

    script = update_apply._bootstrap_script()
    assert "Move-Item -LiteralPath $backup -Destination $target" in script
    assert "MTA_UPDATE_MARKER" in script
    # the healthy path clears both marker and backup
    assert "Remove-Item -LiteralPath $marker" in script
    assert "Remove-Item -LiteralPath $backup" in script


def test_bootstrap_does_not_delete_backup_before_health_is_confirmed():
    from updates import update_apply

    script = update_apply._bootstrap_script()
    healthy_branch = script[script.index("if ($healthy)"):script.index("Remove-Item -LiteralPath $stageDir")]
    assert "Remove-Item -LiteralPath $backup" in healthy_branch
    # The backup must survive the failure path, so it is only removed inside
    # the healthy branch.
    failure_branch = script[script.index("} else {"):script.index("# Remove the staging tree")]
    assert "Move-Item -LiteralPath $backup -Destination $target" in failure_branch
    assert "Remove-Item -LiteralPath $backup" not in failure_branch


def test_stage_and_launch_clears_stale_marker(tmp_path, monkeypatch):
    """A leftover marker from an interrupted earlier attempt must not be read as
    this launch's health signal."""
    import zipfile

    mod, exe, base = _fake_frozen_apply(tmp_path, monkeypatch)
    marker = os.path.join(base, mod.HEALTH_MARKER)
    with open(marker, "w") as handle:
        handle.write("stale")

    staging_dir = os.path.join(base, "staging")
    os.makedirs(staging_dir, exist_ok=True)
    new_exe = os.path.join(staging_dir, "MTA Employees.exe")
    with open(new_exe, "wb") as handle:
        handle.write(b"NEW")

    archive = tmp_path / "app.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("MTA Employees.exe", b"NEW")

    captured: dict = {}

    def fake_popen(cmd, env=None, **kwargs):
        captured.update(env or {})
        return types.SimpleNamespace()

    monkeypatch.setattr(mod.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(mod.os, "getpid", lambda: 4242)

    mod.stage_and_launch(str(archive))
    assert captured["MTA_UPDATE_MARKER"] == marker
    assert not os.path.exists(marker), "stale marker was not cleared"


def test_stage_and_launch_rejects_archive_without_exe(tmp_path, monkeypatch):
    import zipfile

    mod, exe, base = _fake_frozen_apply(tmp_path, monkeypatch)
    archive = tmp_path / "app.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("readme.txt", "no binary here")

    with pytest.raises(mod.ApplyError):
        mod.stage_and_launch(str(archive))


def test_extract_rejects_zip_slip(tmp_path):
    import zipfile

    from updates import update_apply

    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../../escaped.txt", "pwned")

    with pytest.raises(update_apply.ApplyError):
        update_apply.extract(str(archive), str(tmp_path / "dest"))
    assert not (tmp_path / "escaped.txt").exists()
    assert not os.path.exists(os.path.join(os.path.dirname(tmp_path), "escaped.txt"))


def test_extract_replaces_previous_staging(tmp_path):
    import zipfile

    from updates import update_apply

    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "stale.txt").write_text("old")
    dest_new = str(dest) + ".new"
    os.makedirs(dest_new, exist_ok=True)
    with open(os.path.join(dest_new, "junk.txt"), "w") as handle:
        handle.write("junk")

    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("fresh.txt", "new")

    update_apply.extract(str(archive), str(dest))
    assert (dest / "fresh.txt").read_text() == "new"
    assert not (dest / "stale.txt").exists()
    assert not os.path.isdir(dest_new)

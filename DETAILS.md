# MTA Employees — Detailed Documentation

---

# English

This document provides a deeper, section-by-section walkthrough of the MTA Employees codebase. It is intended for developers maintaining or extending the project. All facts are extracted directly from the source; items marked `TODO` have no source in the project.

## 1. Architecture Overview

MTA Employees is a single-process desktop application with a clear layer separation:

| Layer | Modules | Responsibility |
|---|---|---|
| Presentation | `ui/` | All Tkinter widgets, dialogs, and the main `EmployeeManagementApp` window |
| Application | `ui/app.py` | Wires UI tabs to services; owns the root window, database, and all tab instances |
| Business logic | `services/` | CRUD operations, shift lifecycle, rank progression, backup, auto-sync |
| Persistence | `core/database.py` | SQLite connection management, schema, migrations, thread-safety |
| Configuration | `core/app_settings.py` | `settings.json` load/save; DPAPI-encrypted online-DB password |
| Internationalization | `core/i18n.py` | All user-visible strings; `I18n.t(key)` returns the localized string |
| Updates | `updates/` | Signed in-app update pipeline: fetch → verify → download → staged install |
| Mobile | `mobile/` | HTTP server on port 8765 + token-authenticated shift endpoints for phones |

### Execution flow

```
main.py
  → load_dotenv()
  → EmployeeManagementApp()  [ui/app.py]
      → AppSettings()        [core/app_settings.py]
      → I18n(settings)       [core/i18n.py]
      → ttk.Window          [root]
      → Database()          [core/database.py]
      → EmployeeService(db) [services/employee_service.py]
      → ShiftService(db)    [services/shift_service.py]
      → [tab init: DashboardTab, EmployeesTab, ShiftTab, LogsTab,
         MessagesTab, SettingsTab]
      → MobileShiftServer start (port 8765, best-effort)
      → _show_onboarding_if_needed()  [deferred via after_idle]
  → _check_for_updates()    [background thread]
  → app.run()               → root.mainloop()
```

## 2. Core Layer (`core/`)

### 2.1 `core/models.py`

Four dataclasses define the domain entities:

| Class | Fields |
|---|---|
| `Employee` | `name: str`, `referral: str` (unique), `job_role: int` (1–9), `join_date: str`, `id: Optional[int]` |
| `LogEntry` | `log_id: int`, `action_text: str`, `timestamp: str` |
| `Shift` | `employee_id: int`, `employee_name: str`, `location: str`, `duration_minutes: int`, `shift_type: str` ("Revive"/"Paziresh"/"Havaee"), `start_time: str`, `end_time: str`, `id: Optional[int]` |
| `ActiveShiftView` | `Shift` fields + `shift_id: int`, `remaining_seconds: int` |

`ActiveShiftView` is a read-only projection combining a shift row with its computed time remaining.

### 2.2 `core/constants.py`

Holds all application-wide enumerations:

- `JOB_POSITIONS` — dict mapping rank integers (1–9) to Persian-English role names (`R1 Emdadgar` … `R9 Modiriat`).
- `SHIFT_TYPES` — tuple `("Revive", "Paziresh", "Havaee")`.
- `SHIFT_LOCATIONS` — 16 built-in location strings.
- `SHIFT_PAZIRESH_LOCATIONS` — `["Orzhans", "Hq"]`, shown only for Paziresh shifts.
- `SHIFT_MIN_DURATION` / `SHIFT_MAX_DURATION` — 15 / 25 minutes.
- `HAVAEE_SHIFT_MIN_DURATION` / `HAVAEE_SHIFT_MAX_DURATION` — 25 / 35 minutes.
- `set_custom_locations(list)` and `set_custom_rank_names(dict)` — runtime overrides loaded from settings.
- `get_rank_name(role)` — returns the custom name if set, otherwise the default.

### 2.3 `core/database.py`

- `Database(db_name=None)` — opens a SQLite connection at `data_path("employees.db")` using `check_same_thread=False` and an `RLock`.
- PRAGMAs: `journal_mode=WAL`, `synchronous=NORMAL`, `cache_size=-64000`, `temp_store=MEMORY`, `busy_timeout=5000`.
- `create_tables()` creates `employees`, `logs`, and `shifts` tables (if not exist).
- `_migrate_logs_table()` and `_migrate_shifts_table()` — idempotent column migrations; a malicious DB file with crafted column names cannot inject SQL (H-02 whitelist fix).
- `_ensure_ranks_table()` and `_sync_ranks_to_constants()` — keep a `ranks` table in sync with the constants module.

**Thread-safety note**: The `RLock` (not `Lock`) is used because the connection is shared across the Tk main thread, the mobile HTTP thread, the auto-sync thread, and the dashboard loader. Re-entrant calls (e.g. `update_rank_name` re-reading ranks while holding the lock) are safe with `RLock`.

### 2.4 `core/app_settings.py`

`AppSettings` loads `settings.json` atomically and saves via write-to-tmp + `os.replace`.

| Property | Getter behaviour |
|---|---|
| `dark_mode` | `bool(data.get("dark_mode", False))` |
| `language` | returns `"en"` or `"fa"`; falls back to `"en"` |
| `notification_type` | `"app"` or `"windows"`; falls back to `"app"` |
| `auto_paste_enabled` | `bool` |
| `target_window` | `str`, empty if invalid |
| `db_type` | `"internal"` or `"online"`; falls back to `"internal"` |
| `online_db_config` | returns a dict; the `password` field is resolved via DPAPI on read, never written back in plaintext |
| `custom_locations` | `list[str]`, empty if invalid |
| `custom_rank_names` | `dict[int→str]`, keys clamped to 1–9, values max 60 chars |
| `onboarding_completed` | `bool` |
| `last_update_version` | `str` |
| `last_update_published_at` | `str` |

**DPAPI encryption** (Windows only): The online-DB password is encrypted with `CryptProtectData` (current-user scope) and stored as a base64 blob in `settings.json` under the key `_online_db_password_dpapi`. On non-Windows platforms the password is left blank (fail-secure — no plaintext fallback).

### 2.5 `core/paths.py`

`app_root()` resolves the anchor directory:
- Frozen build (`sys.frozen`): the folder containing the `.exe`.
- Source run: the project root (two levels up from `core/`).

`data_path(*parts)` joins `app_root()` with the given parts, so all runtime data files live next to the executable or the project root regardless of the current working directory.

### 2.6 `core/i18n.py`

- `I18n(settings)` — reads `settings.language` (`"en"` or `"fa"`).
- `I18n.t(key, **kwargs)` — looks up `key` in the translation dict and returns the localized string, formatting any `kwargs`. Falls back `en → key` if missing.
- `I18n.set_language(lang)` — switches language and persists to settings; all registered change listeners fire.
- `I18n.on_change(callback)` — registers a listener called when the language changes.

The `TEXT` table holds ~468 keys per language (EN and FA fully mirrored). `I18n.is_rtl` is `True` only for `"fa"`.

## 3. Services Layer (`services/`)

### 3.1 `services/employee_service.py`

`EmployeeService(db)` — CRUD operations on the `employees` table. Methods include add, edit, delete, search, and rank listing.

### 3.2 `services/shift_service.py`

`ShiftService(db)` — shift lifecycle:
- `start_shift(...)` — creates a new shift row with `start_time` and computed `end_time`.
- `end_shift(shift_id)` — closes a shift.
- `get_active_shifts()` — returns `list[ActiveShiftView]` with `remaining_seconds` computed from the current time.
- Enforces per-shift-type duration constraints from `core/constants.py`.

### 3.3 `services/rank_service.py`

`RankService` (no `db` argument — all methods are `@classmethod`) computes rank progression from days employed.

**Promotion thresholds** (`RANK_PROMOTION_DAYS`, days from the previous rank):

| Rank | Days required (cumulative) |
|---|---|
| 1 | 0 (starting rank) |
| 2 | 7 |
| 3 | 28 |
| 4 | 56 |
| 5 | 91 |
| 6 | 133 |

`MAX_RANK = 6` — ranks 7–9 exist in the DB but have no promotion logic.

**Key methods:**
- `cumulative_days_for_rank(rank)` — O(1) via a precomputed prefix-sum cache (`_CUMULATIVE_CACHE`).
- `eligible_rank_by_days(days)` — returns the highest rank the employee is entitled to given their tenure.
- `days_until_rank(days, target_rank)` — days remaining until a specific rank.
- `calculate_progress(employee, today=None)` — returns a `RankProgress` dataclass containing:
  - `current_rank` / `eligible_rank` (clamped to 1–6)
  - `days_employed`, `days_until_next`, `next_rank`
  - `steps` — one `RankStep` per rank 1–6 (`reached`, `days_remaining`)
  - `segments` — one `RankSegment` per 1→2, 2→3, …, 5→6 transition, with `is_green` set when the target rank ≤ current display rank

### 3.4 `services/kick_service.py`

Pure-function module (no `db` argument) that calculates kick FP values and builds the clipboard-formatted kick text.

**FP calculation** (`calculate_fp(rank, fw_count, special, manual_fp)`):

Priority order:
1. `manual_fp` override — wins over everything else.
2. Special condition (if not `"None"`) — overrides rank/FW; may append a `Blacklist` or ban-note annotation.
3. `base + fw_modifier` — default path.

Base FP by rank:

| Rank | Base FP |
|---|---|
| 1 | 60 |
| 2 | 55 |
| 3 | 45 |
| 4 | 35 |
| 5 | 25 |
| 6 | 15 |
| 7–9 | 15 (default) |

`FW_FP_PER = 15` (per Faction War).

**Special conditions** (8 total; 2 have `blacklist=True`, 1 has a 3-day re-entry ban note):

| Key | Label | FP |
|---|---|---|
| `insult_leader` | Insult to Leader | 110 |
| `insult_admin` | Insult to Admin | 130 |
| `absence_3d` | Absence > 3 days | 100 |
| `3fw_first_week` | 3 FWs in the first week | 100 |
| `severe_abuse` | Severe Abuse of faction abilities | 100 |
| `severe_insult` | Severe/sexual insult to faction players | 100 |
| `resignation_lt_week` | Resignation < 1 week after joining | 80 |
| `kick_during_resignation` | Kick during resignation review | 100 |

**`format_kick_form(data)`** — builds the `#Kick` clipboard text with fields: Name, Referral, Rank, Faction, Fw count, Kick reason, FP count, Date, Executed by, and optional Special Condition + notes.

### 3.5 `services/backup_service.py`

`BackupService(db)` — creates consistent, verifiable SQLite backups using the **SQLite online backup API** (not a raw file copy). A raw copy alongside its `-wal`/`-shm` sidecars is not atomic: a writer can commit between copies, producing a file that opens but is silently empty or missing recent rows. The backup API streams a coherent page snapshot, safe to run while the app is in use.

**File naming**: `backups/employees_backup_YYYYMMDD_HHMMSS.db` (second-resolution timestamp). On collision within the same second, `_2`, `_3`, … suffixes are appended.

**Verification**: After each backup, `verify()` runs `PRAGMA integrity_check` and a row probe (`SELECT 1 FROM employees LIMIT 1`). If either fails, the partial file (and its `-wal`/`-shm` sidecars) is discarded before the `BackupError` is raised.

**No import/restore method** — the service only produces backup files; restoring a `.db` is a manual operation (the Settings tab exposes "Create Backup" only).

### 3.6 `services/auto_sync_service.py`

Uses Playwright to sync members from a website. Prefers system Chrome/Edge; falls back to the on-demand Playwright content package (downloaded from the content URL when no browser is available). Stores a persistent browser profile in `browser_data/`.

### 3.7 `services/charts.py`

`ChartService` — Matplotlib figure builders used by the **Rank Progress dialog** (`ui/rank_progress_dialog.py`), not the dashboard. Three static methods:

- `create_job_role_bar_chart(counts)` — "Employees per Job Position" bar chart (ranks 1–9).
- `create_hiring_trend_chart(trend)` — line chart of new hires per month.
- `create_rank_progress_chart(progress)` — a horizontal rank-ladder timeline (ranks 1–6) with green (reached) / red (remaining) segments, current-rank marker, and a green/red day summary; driven by the `RankProgress` object.
- `embed_figure(parent, figure)` — wraps a `Figure` in `FigureCanvasTkAgg` and draws it into a Tkinter parent.

Note: the dashboard's rank bars and shift-distribution progressbars are hand-drawn on a `tk.Canvas` (see `ui/dashboard_tab.py`), so they do **not** use this module. Matplotlib therefore ships only for the rank-progress dialog.

### 3.8 Payroll (`core/payroll.py`, `core/jalali.py`, `services/payroll_service.py`, `services/payroll_fetch_service.py`)

The **محاسبه حقوق (Payroll)** tab calculates salaries for every member except rank 9 (leader).

- **Counts per member:** Revive, Paziresh, Havaee and LV shifts; RP 15, 30 and 60 min; mini RP 15 and 30 min; GST; FW. Blank counts are 0. LV is paid only in payroll; the shift log (`core/constants.SHIFT_TYPES`) is unchanged.
- **Rates (Settings → Payroll Amounts):** one amount per shift type (including LV), per RP kind, per mini RP kind and per GST; the amount for each activity-panel column (per point); and a fixed salary per rank (ranks 1–8).
- **FW:** each FW reduces the member's *calculated* salary by `fw_percent` (default 10 %) of that salary. At most 5 FW are counted (typing or saving more is refused). The fixed salary is not reduced. Rounding is half up.
- **Activity pay:** each activity column's total in the period is multiplied by its amount and added to the calculated salary (amounts default to 0).
- **Total:** calculated salary (after the FW reduction) + fixed salary for the rank.
- **Activity panel (پنل اکتیویتی):** one row per day with six categories. In **automatic** mode the panel shows only the 7-day period that ends on the most recent day set in Settings (default Tuesday): for a Thursday, the Wednesday of the previous week through that Tuesday. The fetch reads the site's 30-day range and keeps only the rows in the period. The period is saved with the entry, so totals do not change later. In **manual** mode the user adds, edits or removes day rows; every row in the list counts.
- **Member window:** scrollable; the shifts are on one row; the result (each pay line, FW reduction, calculated, fixed, final total) is at the bottom after saving.
- **Final list:** every member with a saved entry, the top three highlighted. Amount columns show counts; each pay is shown in the member window.
- **Storage:** `payroll_entries` (one row per member, `activity_json` for the activity panel). Columns from earlier builds (`rp`, `mini_rp`, `shifts`, `activity_panel`, `afdbl`) are left in place and ignored; their values are not moved to the new columns.
- **Site access:** the activity panel is read through the same internal browser and login as Auto-Sync (`services/payroll_fetch_service.py`). If nothing can be read, the fields stay as they are and manual entry remains available. The site selectors are not yet verified on the live site.

## 4. Update Pipeline (`updates/`)

The in-app update system is fail-closed at every stage:

```
update_config.py   → is_configured() gate; bakes URLs + public key into the exe
update_manifest.py → fetches manifest.json from MTA_UPDATE_URL; version comparison
update_verify.py   → verifies Ed25519 signature + SHA-256 hash of the downloaded file
update_download.py → resumable streaming download (resumes from partial file)
update_apply.py    → staged install: downloads to temp, verifies, swaps binary,
                     relaunches; recovers if the new build fails health check
content_packages.py→ on-demand Playwright (~90 MB) download to %LOCALAPPDATA%
```

**Security model**:
- The public key is read from `update_signing.key.pub` at build time and baked into `update_config_baked.py`.
- The private key (`update_signing.key`) is gitignored and must never be committed.
- If no public key is configured, the updater refuses all manifests.
- A manifest pointing at a file that has not finished uploading is never seen by a client (upload manifest last).

### Publishing a release

```bash
# 1. Bump APP_VERSION in build.py
# 2. Build
python build.py
# 3. Sign and package
python build.py publish --version 1.3.0 \
  --url "https://<bucket>/content/1.3.0/app.zip" \
  --notes "Release notes"
# 4. Upload Compile/release/MTA Employees-1.3.0.zip to the bucket
# 5. Upload Compile/release/manifest.json LAST
```

## 5. Mobile Shift Server (`mobile/`)

- `mobile_shift_service.py` — DB + token logic for remote shift management. Sessions live in the `mobile_shift_sessions` table. The token is `secrets.token_urlsafe(32)` (43 chars, the sole bearer credential); default timeout is 20 min, the reaper sweeps every 30 s, and the mobile page heartbeats every 25 s. `get_status()` deliberately omits the token.
- `mobile_shift_server.py` — stdlib `ThreadingHTTPServer` on port **8765** (no Flask), started best-effort in `EmployeeManagementApp.__init__`. If the port is busy it probes the next ~20 ports; if none work the server silently fails and `self.mobile_url` remains empty.

**Binding**: it binds to the machine's LAN IP by default (so a phone on the same Wi-Fi can reach it), falling back to `127.0.0.1` only when no LAN interface is usable — it never binds `0.0.0.0`.

**Key routes** (all JSON responses carry `{"ok": bool, ...}`):
`GET /health` · `GET /m/<token>` (mobile page) · `GET /api/mobile-shift/status` · `POST /api/mobile-shift/create` (the only token-free endpoint) · `POST /api/mobile-shift/heartbeat` / `release` · `GET /api/employees` · `GET /api/shifts/active` · `POST /api/shifts/assign` / `end` · `GET /api/meta`.

**Security**: token format is validated against `^[A-Za-z0-9_-]{43}$`, compared with `secrets.compare_digest`, redacted from logs; per-IP rate limit is 60 req/60 s; request bodies are capped at 32 KiB; no wildcard CORS; `X-Frame-Options: DENY`. The mobile UI is reached via a QR code (or manual URL) generated in the Shifts tab, and the phone must be on the same Wi-Fi network as the PC.

## 6. UI Layer (`ui/`)

### 6.1 `ui/app.py` — `EmployeeManagementApp`

The main window. Initialises all tabs, the database, services, mobile server, notification manager, and the onboarding dialog.

- `_show_onboarding_if_needed()` — deferred via `self.root.after_idle(...)`: runs after the event loop starts so the root window is already mapped and visible.
- `_onboarding_completed()` — callback when the tour finishes: marks `onboarding_completed`, then asks via `ask_confirm()` whether to open Settings.

### 6.2 `ui/onboarding_dialog.py` — `OnboardingDialog`

A dim overlay (`tk.Toplevel` with `overrideredirect`, `topmost=True`, alpha 0.5) plus a centred card (`ttk.Toplevel`). The card shows 7 tutorial steps with illustrations, progress dots, and keyboard navigation.

- `_reposition_overlay()` — called on `<Configure>` events on the main window so the overlay follows the main window when it moves or resizes.
- `_close_dialog()` — sets `topmost(False)` on the overlay, calls `withdraw()`, forces a redraw, then `grab_release()` + `destroy()`. Sets `self.dialog = None` and `self.overlay = None` to prevent stale references.

### 6.3 `ui/settings_tab.py`

Settings UI (scrollable): language radio, theme toggle, notification type (app/wins), backup button, DB type radio (internal/online) with online config fields, rank name editor (Treeview + edit dialog), custom locations editor, auto-paste target window, onboarding replay button.

**Note**: The "Update" section that existed in earlier builds was removed. The online DB panel is visible only when `db_type == "online"`; its "Apply" button always fails with `err.online_db_unavailable` because the SQLite layer cannot reach a remote PostgreSQL — the config is not persisted on success.

### 6.4 `ui/update_dialog.py`

Dialog for the in-app update check and the on-demand content download. Calls `updates/update_download.py` and `updates/content_packages.py`.

### 6.5 `ui/notification.py`

- `init_notifications(root, i18n)` — creates a global `NotificationManager`.
- `show_notification(ntype, title, message, timeout)` — in-app toast or native Windows toast (via `winotify`) depending on `notification_type` setting.
- `ask_confirm(parent, title, message)` — modal confirmation dialog (returns `bool`).

## 7. Configuration Files

### 7.1 `.env`

```
MTA_UPDATE_URL   # manifest.json URL on your update host (e.g. https://YourDomain.com/updates/manifest.json)
MTA_CONTENT_URL  # content.json URL on your update host (e.g. https://YourDomain.com/updates/content.json)
```

> `.env` is gitignored and not committed to the repository.

### 7.2 `settings.json`

Auto-created on first run. All keys are documented in the README. The `online_db_config.password` field never stores plaintext on disk (DPAPI on Windows; blank on other platforms).

## 8. Testing

The `tests/` directory contains:
- `test_auto_sync_extraction.py` — tests for the Playwright auto-sync DOM extraction.
- `test_capture_auto_sync_dom.py` — captures DOM state for debugging.
- `test_critical_fixes.py` — regression tests for security fixes (H-01, H-02).
- `tools/test_auto_sync_selectors.py` — selector validation for auto-sync.

Run with:
```bash
python -m pytest tests/ -v
```

## 9. Known Issues

- **Onboarding overlay ghost** (EN): Sometimes the Education tab goes underneath the black halo/overlay; moving the main tab fixes it temporarily. The overlay is a `tk.Toplevel` with `overrideredirect` and `topmost=True`; a rendering-order quirk between the overlay and the main window can leave the tutorial card visually behind the dim backdrop. The current fix in `_close_dialog()` (setting `topmost(False)` before `destroy()`) mitigates the post-close case; the mid-tour case where the overlay briefly covers the card is not yet fully resolved.
- **Onboarding overlay ghost** (FA): بعضی وقت‌ها تب آموزش زیر هاله سیاه می‌رود و اگر تب اصلی را تکون بدهی درست می‌شود.

## 10. Limitations & Constraints

| Limitation | Details |
|---|---|
| Windows-only | DPAPI password encryption and `winotify` toast notifications are Windows-specific; the app is intended to run on Windows 10/11 |
| Python ≥ 3.10 | PEP 604 union syntax (`str \| None`) is used throughout |
| Port 8765 fixed | The mobile shift server listens on port 8765; if that port is in use, the feature is silently disabled |
| Playwright on-demand | The Playwright content package (~90 MB) is not included in the core build; it is downloaded on first use of Auto-Sync |
| DPAPI user-scoped | Online DB password is encrypted to the current Windows user; switching users makes the password unreadable |

---

# فارسی

این سند یک توضیح عمیق و بخش‌به‌بخش از کدبیس MTA Employees است. این فایل برای توسعه‌دهندگانی در نظر گرفته شده که پروژه را نگهداری یا توسعه می‌دهند. تمام اطلاعات مستقیماً از سورس استخراج شده‌اند؛ مواردی با برچسب `TODO` منبعی در پروژه ندارند.

## ۱. معماری کلی

MTA Employees یک برنامه دسکتاپ تک-فرآیند است با تفکیک واضح لایه‌ها:

| لایه | ماژول‌ها | مسئولیت |
|---|---|---|
| نمایش | `ui/` | همه ویجت‌های Tkinter، دیالوگ‌ها و پنجره اصلی `EmployeeManagementApp` |
| اپلیکیشن | `ui/app.py` | اتصال تب‌های UI به سرویس‌ها؛ مالک پنجره ریشه، دیتابیس و تمام نمونه‌های تب |
| منطق کسب‌وکار | `services/` | عملیات CRUD، چرخه حیاتی شیفت، پیشرفت رتبه، پشتیبان‌گیری، همگام‌سازی |
| ذخیره‌سازی | `core/database.py` | مدیریت اتصال SQLite، schema، مهاجرت‌ها، thread-safety |
| پیکربندی | `core/app_settings.py` | خواندن/ذخیره `settings.json`؛ رمزگذاری DPAPI برای رمز دیتابیس آنلاین |
| چندزبانه | `core/i18n.py` | تمام رشته‌های قابل نمایش کاربر؛ `I18n.t(key)` رشته محلی‌سازی‌شده را برمی‌گرداند |
| بروزرسانی | `updates/` | پایپ‌لاین بروزرسانی امضای‌شده: دریافت → تأیید → دانلود → نصب مرحله‌ای |
| موبایل | `mobile/` | سرور HTTP روی پورت 8765 + endpointهای token-authenticated برای گوشی |

### جریان اجرا

```
main.py
  → load_dotenv()
  → EmployeeManagementApp()  [ui/app.py]
      → AppSettings()        [core/app_settings.py]
      → I18n(settings)       [core/i18n.py]
      → ttk.Window           [ریشه]
      → Database()           [core/database.py]
      → EmployeeService(db)  [services/employee_service.py]
      → ShiftService(db)     [services/shift_service.py]
      → [ایجاد تب‌ها: DashboardTab, EmployeesTab, ShiftTab, LogsTab,
         MessagesTab, SettingsTab]
      → شروع MobileShiftServer (پورت 8765، best-effort)
      → _show_onboarding_if_needed()  [تأخیر با after_idle]
  → _check_for_updates()    [فرایند background]
  → app.run()               → root.mainloop()
```

## ۲. لایه هسته‌ای (`core/`)

### ۲.۱ `core/models.py`

چهار dataclass موجودیت‌های دامنه را تعریف می‌کنند:

| کلاس | فیلدها |
|---|---|
| `Employee` | `name: str`, `referral: str` (منحصربه‌فرد), `job_role: int` (۱–۹), `join_date: str`, `id: Optional[int]` |
| `LogEntry` | `log_id: int`, `action_text: str`, `timestamp: str` |
| `Shift` | `employee_id: int`, `employee_name: str`, `location: str`, `duration_minutes: int`, `shift_type: str`, `start_time: str`, `end_time: str`, `id: Optional[int]` |
| `ActiveShiftView` | فیلدهای `Shift` + `shift_id: int`, `remaining_seconds: int` |

`ActiveShiftView` یک projection read-only است که ردیف شیفت را با زمان باقی‌مانده محاسبه‌شده ترکیب می‌کند.

### ۲.۲ `core/constants.py`

تمام enumerationهای application-wide در این ماژول هستند:

- `JOB_POSITIONS` — دیکشنری که اعداد رتبه (۱–۹) را به نام‌های فارسی-انگلیسی نقش‌ها (`R1 Emdadgar` … `R9 Modiriat`) نگاشت می‌کند.
- `SHIFT_TYPES` — tuple `("Revive", "Paziresh", "Havaee")`.
- `SHIFT_LOCATIONS` — ۱۶ مکان داخلی.
- `SHIFT_PAZIRESH_LOCATIONS` — `["Orzhans", "Hq"]`، فقط برای شیفت Paziresh نمایش داده می‌شود.
- `SHIFT_MIN_DURATION` / `SHIFT_MAX_DURATION` — ۱۵ / ۲۵ دقیقه.
- `HAVAEE_SHIFT_MIN_DURATION` / `HAVAEE_SHIFT_MAX_DURATION` — ۲۵ / ۳۵ دقیقه.
- `set_custom_locations(list)` و `set_custom_rank_names(dict)` — overrides runtime که از تنظیمات بارگذاری می‌شوند.
- `get_rank_name(role)` — نام سفارشی را برمی‌گرداند اگر تنظیم شده باشد، وگرنه پیش‌فرض.

### ۲.۳ `core/database.py`

- `Database(db_name=None)` — اتصال SQLite در `data_path("employees.db")` با `check_same_thread=False` و `RLock`.
- PRAGMAها: `journal_mode=WAL`، `synchronous=NORMAL`، `cache_size=-64000`، `temp_store=MEMORY`، `busy_timeout=5000`.
- `create_tables()` — جداول `employees`، `logs` و `shifts` (اگر وجود نداشته باشد).
- `_migrate_logs_table()` و `_migrate_shifts_table()` — مهاجرت‌های idempotent؛ دیتابیس بدخواه با ستون‌های جعلی نمی‌تواند SQL injection کند (اصلاح H-02 whitelist).
- `_ensure_ranks_table()` و `_sync_ranks_to_constants()` — جدول `ranks` را با ماژول constants همگام نگه می‌دارد.

**نکته thread-safety**: `RLock` (نه `Lock`) استفاده می‌شود چون اتصال در فرایند اصلی Tk، تِرِده HTTP موبایل، تِرِده auto-sync و loader داشبورد مشترک است. فراخوانی‌های re-entrant (مثل `update_rank_name` که ranks را دوباره می‌خواند در حالی که lock را نگه داشته) با `RLock` ایمن است.

### ۲.۴ `core/app_settings.py`

`AppSettings` فایل `settings.json` را به‌طور اتمیک لود و ذخیره می‌کند (write-to-tmp + `os.replace`).

| پروپرتی | رفتار getter |
|---|---|
| `dark_mode` | `bool(data.get("dark_mode", False))` |
| `language` | `"en"` یا `"fa"`؛ در صورت نامعتبر `"en"` |
| `notification_type` | `"app"` یا `"windows"`؛ در صورت نامعتبر `"app"` |
| `auto_paste_enabled` | `bool` |
| `target_window` | `str`، خالی اگر نامعتبر |
| `db_type` | `"internal"` یا `"online"`؛ در صورت نامعتبر `"internal"` |
| `online_db_config` | دیکشنری؛ فیلد `password` با DPAPI روی خواندن resolve می‌شود، هرگز به‌صورت plaintext روی دیسک نوشته نمی‌شود |
| `custom_locations` | `list[str]`، خالی اگر نامعتبر |
| `custom_rank_names` | `dict[int→str]`، کلیدها ۱–۹، مقادیر حداکثر ۶۰ کاراکتر |
| `onboarding_completed` | `bool` |
| `last_update_version` | `str` |
| `last_update_published_at` | `str` |

**رمزگذاری DPAPI** (فقط ویندوز): رمز دیتابیس آنلاین با `CryptProtectData` (حوزه user جاری) رمزگذاری و به‌صورت base64 blob در `settings.json` ذخیره می‌شود. روی پلتفرم‌های غیر-ویندوزی رمز خالی می‌ماند (fail-secure — fallback به plaintext نیست).

### ۲.۵ `core/paths.py`

`app_root()` دایره anchor را حل می‌کند:
- Build فریز (`sys.frozen`): پوشه‌ای که `.exe` در آن قرار دارد.
- اجرا از سورس: ریشه پروژه (دو سطح بالاتر از `core/`).

`data_path(*parts)` `app_root()` را با اجزای داده‌شده ترکیب می‌کند، بنابراین تمام فایل‌های runtime کنار اجرایی یا ریشه پروژه هستند، فارغ از current working directory.

### ۲.۶ `core/i18n.py`

- `I18n(settings)` — `settings.language` را می‌خواند (`"en"` یا `"fa"`).
- `I18n.t(key, **kwargs)` — `key` را در دیکشنری ترجمه‌ها جستجو و رشته محلی‌سازی‌شده را با فرمت `kwargs` برمی‌گرداند.
- `I18n.set_language(lang)` — زبان را تغییر می‌دهد و در تنظیمات ذخیره می‌کند؛ تمام listenerهای ثبت‌شده فراخوانی می‌شوند.
- `I18n.on_change(callback)` — ثبت listener برای تغییر زبان.

## ۳. لایه سرویس‌ها (`services/`)

### ۳.۱ `services/employee_service.py`

`EmployeeService(db)` — عملیات CRUD روی جدول `employees` (افزودن، ویرایش، حذف، جستجو، لیست رتبه‌ها).

### ۳.۲ `services/shift_service.py`

`ShiftService(db)` — چرخه حیاتی شیفت:
- `start_shift(...)` — ردیف جدید شیفت با `start_time` و `end_time` محاسبه‌شده ایجاد می‌کند.
- `end_shift(shift_id)` — یک شیفت را بسته می‌کند.
- `get_active_shifts()` — `list[ActiveShiftView]` با `remaining_seconds` محاسبه‌شده بر اساس زمان جاری.
- محدودیت‌های زمان شیفت بر اساس `core/constants.py` اعمال می‌شوند.

### ۳.۳ `services/rank_service.py`

`RankService` (بدون آرگومان `db` — تمام متدها `@classmethod` هستند) پیشرفت رتبه را بر اساس روزهای اشتغال محاسبه می‌کند.

**آستانه‌های ارتقا** (`RANK_PROMOTION_DAYS`، روز از رتبه قبلی):

| رتبه | روز مورد نیاز (تجمیعی) |
|---|---|
| ۱ | ۰ (رتبه شروع) |
| ۲ | ۷ |
| ۳ | ۲۸ |
| ۴ | ۵۶ |
| ۵ | ۹۱ |
| ۶ | ۱۳۳ |

`MAX_RANK = 6` — رتبه‌های ۷–۹ در دیتابیس وجود دارند ولی منطق ارتقا ندارند.

**متدهای کلیدی:**
- `cumulative_days_for_rank(rank)` — O(1) با cache prefix-sum از پیش‌محاسبه‌شده (`_CUMULATIVE_CACHE`).
- `eligible_rank_by_days(days)` — بالاترین رتبه‌ای که کارمند بر اساس سابقه‌اش حق دارد.
- `days_until_rank(days, target_rank)` — روزهای باقی‌مانده تا یک رتبه خاص.
- `calculate_progress(employee, today=None)` — یک `RankProgress` برمی‌گرداند شامل:
  - `current_rank` / `eligible_rank` (clamp به ۱–۶)
  - `days_employed`، `days_until_next`، `next_rank`
  - `steps` — یک `RankStep` برای هر رتبه ۱–۶ (`reached`، `days_remaining`)
  - `segments` — یک `RankSegment` برای گذر ۱→۲، ۲→۳، …، ۵→۶ با `is_green` وقتی rank مقصد ≤ rank فعلی نمایشی باشد

### ۳.۴ `services/kick_service.py`

ماژول pure-function (بدون آرگومان `db`) که مقادیر FP kick را محاسبه و متن clipboard فرم kick را می‌سازد.

**محاسبه FP** (`calculate_fp(rank, fw_count, special, manual_fp)`):

اولویت:
۱. override `manual_fp` — روی همه چیز اولویت دارد.
۲. شرط خاص (اگر `"None"` نباشد) — rank/FW را لغو می‌کند؛ ممکن است annotation `Blacklist` یا ban-note اضافه کند.
۳. `base + fw_modifier` — مسیر پیش‌فرض.

FP پایه بر اساس رتبه:

| رتبه | FP پایه |
|---|---|
| ۱ | ۶۰ |
| ۲ | ۵۵ |
| ۳ | ۴۵ |
| ۴ | ۳۵ |
| ۵ | ۲۵ |
| ۶ | ۱۵ |
| ۷–۹ | ۱۵ (پیش‌فرض) |

`FW_FP_PER = 15` (برای هر Faction War).

**شرط‌های خاص** (۸ عدد؛ ۲ مورد `blacklist=True`، ۱ مورد ban سه‌روزه):

| Key | Label | FP |
|---|---|---|
| `insult_leader` | Insult to Leader | 110 |
| `insult_admin` | Insult to Admin | 130 |
| `absence_3d` | Absence > 3 days | 100 |
| `3fw_first_week` | 3 FWs in the first week | 100 |
| `severe_abuse` | Severe Abuse of faction abilities | 100 |
| `severe_insult` | Severe/sexual insult to faction players | 100 |
| `resignation_lt_week` | Resignation < 1 week after joining | 80 |
| `kick_during_resignation` | Kick during resignation review | 100 |

**`format_kick_form(data)`** — متن clipboard `#Kick` را با فیلدهای Name، Referral، Rank، Faction، تعداد Fw، دلیل kick، تعداد FP، تاریخ، مجری، و (اختیاری) شرط خاص + یادداشت‌ها می‌سازد.

### ۳.۵ `services/backup_service.py`

`BackupService(db)` — پشتیبان‌گیری‌های SQLite سازگار و قابل‌تحقق با **SQLite online backup API** (نه کپی خام فایل). کپی خام کنار `-wal`/`-shm` اتمیک نیست: یک writer می‌تواند بین کپی‌ها commit کند و نتیجه فایل‌ای باشد که باز می‌شود ولی محتوایش خالی یا ناقص است. API پشتیبان‌گیری snapshot یکپارچه استریم می‌کند و ایمن برای اجرای همزمان با اپ است.

**نام‌گذاری فایل**: `backups/employees_backup_YYYYMMDD_HHMMSS.db` (دقت ثانیه). در برخورد هم‌ثانیه، پسوند `_2`، `_3`، … اضافه می‌شود.

**تأیید**: بعد از هر پشتیبان‌گیری، `verify()` `PRAGMA integrity_check` و row probe (`SELECT 1 FROM employees LIMIT 1`) اجرا می‌کند. اگر هر کدام شکست بخورد، فایل ناقص (و sidecarهای `-wal`/`-shm`) قبل از رفع `BackupError` حذف می‌شود.

**متد import/restore ندارد** — سرویس فقط فایل پشتیبان تولید می‌کند؛ بازیابی یک `.db` عملیات دستی است (تب تنظیمات فقط "Create Backup" را نشان می‌دهد).

### ۳.۶ `services/auto_sync_service.py`

با Playwright اعضا را از وب‌سایت همگام می‌کند. ترجیح: Chrome/Edge سیستمی؛ fallback: بسته محتوای Playwright (دانلود خودکار اگر مرورگر در دسترس نباشد). پروفایل مرورگر دائمی در `browser_data/` ذخیره می‌شود.

### ۳.۷ `services/charts.py`

`ChartService` — سازنده‌های figure با Matplotlib که توسط **دیالوگ Rank Progress** (`ui/rank_progress_dialog.py`) استفاده می‌شوند، نه داشبورد. سه متد statik:

- `create_job_role_bar_chart(counts)` — نمودار ستونی «افراد هر شغل» (رتبه‌های ۱–۹).
- `create_hiring_trend_chart(trend)` — نمودار خطی استخدام‌های ماهانه.
- `create_rank_progress_chart(progress)` — زمان‌بندی افقی پلکان رتبه (رتبه‌های ۱–۶) با بخش‌های سبز (رسیده) / قرمز (باقی‌مانده)، نشانگر رتبه فعلی و خلاصه روزهای سبز/قرمز؛ مبتنی بر آبجکت `RankProgress`.
- `embed_figure(parent, figure)` — یک `Figure` را در `FigureCanvasTkAgg` می‌پیچد و در والد Tkinter render می‌کند.

توجه: نوارهای رتبه داشبورد و progressbarهای توزیع شیفت به‌صورت دستی روی `tk.Canvas` (به `ui/dashboard_tab.py`) رسم می‌شوند و این ماژول را به کار نمی‌برند. بنابراین Matplotlib فقط برای دیالوگ rank-progress ship می‌شود.

## ۴. سیستم بروزرسانی (`updates/`)

سیستم بروزرسانی درون‌برنامه‌ای در هر مرحله fail-closed است:

```
update_config.py   → دروازه is_configured()؛ URLها + کلید عمومی را در exe bake می‌کند
update_manifest.py → manifest.json را از MTA_UPDATE_URL دریافت می‌کند؛ مقایسه نسخه
update_verify.py   → تأیید امضای Ed25519 + hash SHA-256 فایل دانلود‌شده
update_download.py → دانلود streamable قابل‌بازگشت (resume از فایل ناقص)
update_apply.py    → نصب مرحله‌ای: دانلود به temp، تأیید، تعویض binary، relaunch؛
                     اگر health check build جدید شکست بخورد، rollback
content_packages.py→ دانلود آنی Playwright (~90 MB) به %LOCALAPPDATA%
```

**مدل امنیت**:
- کلید عمومی در زمان build از `update_signing.key.pub` خوانده و در `update_config_baked.py` بسته می‌شود.
- کلید خصوصی (`update_signing.key`) gitignored است و هرگز commit نمی‌شود.
- اگر کلید عمومی تنظیم نشده باشد، updater تمام manifestها را رد می‌کند.
- یک manifest که به فایلی اشاره می‌کند که هنوز آپلود نشده، هرگز توسط مشتری دیده نمی‌شود (manifest آخرین آپلود می‌شود).

### انتشار یک نسخه

```bash
# ۱. APP_VERSION را در build.py افزایش دهید
# ۲. Build کنید
python build.py
# ۳. امضا و بسته‌بندی کنید
python build.py publish --version 1.3.0 \
  --url "https://<bucket>/content/1.3.0/app.zip" \
  --notes "Release notes"
# ۴. Compile/release/MTA Employees-1.3.0.zip را به bucket آپلود کنید
# ۵. Compile/release/manifest.json را آخر آپلود کنید
```

## ۵. سرور موبایل (`mobile/`)

- `mobile_shift_service.py` — منطق DB + token برای مدیریت از راه دور شیفت‌ها. sessionها در جدول `mobile_shift_sessions` نگهداری می‌شوند. token برابر `secrets.token_urlsafe(32)` (۴۳ کاراکتر، تنها بearer credential) است؛ timeout پیش‌فرض ۲۰ دقیقه، reaper هر ۳۰ ثانیه و heartbeat صفحه موبایل هر ۲۵ ثانیه. `get_status()` عمداً token را در خود ندارد.
- `mobile_shift_server.py` — `ThreadingHTTPServer` از stdlib روی پورت **8765** (بدون Flask)؛ در `EmployeeManagementApp.__init__` به‌صورت best-effort شروع می‌شود. اگر پورت در حال استفاده باشد، ~۲۰ پورت بعدی را probe می‌کند؛ اگر هیچ‌کدام کار نکرد سرور خاموشانه شکست می‌خورد و `self.mobile_url` خالی می‌ماند.

**بایند**: به‌صورت پیش‌فرض روی IP لاجان دستگاه بایند می‌شود (تا گوشی روی همان وای‌فای برسد) و فقط وقتی رابط لاجان نیست روی `127.0.0.1` fallback می‌کند — هرگز روی `0.0.0.0` بایند نمی‌شود.

**مسیرهای کلیدی** (همه پاسخ‌های JSON با `{"ok": bool, ...}`):
`GET /health` · `GET /m/<token>` (صفحه موبایل) · `GET /api/mobile-shift/status` · `POST /api/mobile-shift/create` (تنها endpoint بدون token) · `POST /api/mobile-shift/heartbeat` / `release` · `GET /api/employees` · `GET /api/shifts/active` · `POST /api/shifts/assign` / `end` · `GET /api/meta`.

**امنیت**: فرمت token با `^[A-Za-z0-9_-]{43}$` تأیید و با `secrets.compare_digest` مقایسه می‌شود، در لاگ redact است؛ rate-limit بر اساس IP: ۶۰ درخواست/۶۰ ثانیه؛ بدنه درخواست‌ها سقف ۳۲ KiB؛ بدون CORS wildcard؛ `X-Frame-Options: DENY`. رابط موبایل از طریق QR code (یا URL دستی) که در تب شیفت‌ها تولید می‌شود قابل دسترس است و گوشی باید در شبکه وای‌فای یکسان با PC باشد.

## ۶. لایه UI (`ui/`)

### ۶.۱ `ui/app.py` — `EmployeeManagementApp`

پنجره اصلی. تمام تب‌ها، دیتابیس، سرویس‌ها، سرور موبایل، notification manager و دیالوگ onboarding را initial می‌کند.

- `_show_onboarding_if_needed()` — با `self.root.after_idle(...)` تأخیر داده می‌شود: بعد از شروع event loop اجرا می‌شود تا پنجره ریشه map و visible باشد.
- `_onboarding_completed()` — callback هنگام پایان تور: `onboarding_completed` را true می‌کند، سپس با `ask_confirm()` می‌پرسد آیا تنظیمات باز شود یا خیر.

### ۶.۲ `ui/onboarding_dialog.py` — `OnboardingDialog`

یک overlay تیره (`tk.Toplevel` با `overrideredirect`، `topmost=True`، alpha 0.5) به‌علاوه یک card مرکزی (`ttk.Toplevel`). Card هفت گام آموزشی را با تصاویر، نوار پیشرفت (دات‌ها) و ناوبری صفحه‌کلید نشان می‌دهد.

- `_reposition_overlay()` — در رویدادهای `<Configure>` پنجره اصلی صدا زده می‌شود تا overlay با جابجایی/تغییر اندازه پنجره اصلی حرکت کند.
- `_close_dialog()` — `topmost(False)` را روی overlay می‌گذارد، `withdraw()` را صدا می‌زنید، redraw را مجبور می‌کند، سپس `grab_release()` + `destroy()`. مقادیر `self.dialog` و `self.overlay` را `None` می‌کند تا reference قدیمی باقی نماند.

### ۶.۳ `ui/settings_tab.py`

رابط تنظیمات (قابل اسکرول): radio زبان، toggle تم، نوع اعلان (app/wins)، دکمه پشتیبان‌گیری، radio نوع DB (internal/online) با فیلدهای تنظیمات آنلاین، ویرایشگر نام رتبه (Treeview + دیالوگ ویرایش)، ویرایشگر مکان‌های سفارشی، پنجره مقصد auto-paste، دکمه پخش مجدد onboarding.

**توجه**: بخش "بروزرسانی" که در نسخه‌های قبلی وجود داشت، حذف شده است. پنل دیتابیس آنلاین فقط وقتی `db_type == "online"` است نمایش داده می‌شود؛ دکمه "Apply" همیشه با خطای `err.online_db_unavailable` شکست می‌خورد چون لایه SQLite نمی‌تواند به PostgreSQL از راه دور وصل شود — تنظیمات در صورت موفقیت ذخیره نمی‌شوند.

### ۶.۴ `ui/update_dialog.py`

دیالوگ برای بررسی بروزرسانی درون‌برنامه‌ای و دانلود محتوای آنی. از `updates/update_download.py` و `updates/content_packages.py` فراخوانی می‌کند.

### ۶.۵ `ui/notification.py`

- `init_notifications(root, i18n)` — یک `NotificationManager` سراسری ایجاد می‌کند.
- `show_notification(ntype, title, message, timeout)` — toast داخل برنامه یا toast بومی ویندوز (با `winotify`) بر اساس تنظیم `notification_type`.
- `ask_confirm(parent, title, message)` — دیالوگ تأیید modal (مقدار `bool` برمی‌گرداند).

## ۷. فایل‌های پیکربندی

### ۷.۱ `.env`

```
MTA_UPDATE_URL   # آدرس manifest.json روی host بروزرسانی (مثلاً https://YourDomain.com/updates/manifest.json)
MTA_CONTENT_URL  # آدرس content.json روی host بروزرسانی (مثلاً https://YourDomain.com/updates/content.json)
```

> `.env` gitignored است و در گیت commmit نمی‌شود.

### ۷.۲ `settings.json`

در اولین اجرا به‌طور خودکار ساخته می‌شود. تمام کلیدها در README مستند شده‌اند. فیلد `online_db_config.password` هرگز plaintext روی دیسک ذخیره نمی‌شود (DPAPI روی ویندوز؛ خالی روی پلتفرم‌های دیگر).

## ۸. تست‌ها

دایره `tests/` شامل:
- `test_auto_sync_extraction.py` — تست‌های استخراج DOM از auto-sync با Playwright.
- `test_capture_auto_sync_dom.py` — ثبت state DOM برای debug.
- `test_critical_fixes.py` — تست‌های regression برای اصلاحات امنیتی (H-01، H-02).
- `tools/test_auto_sync_selectors.py` — اعتبارسنجی selectorها برای auto-sync.

اجرا:
```bash
python -m pytest tests/ -v
```

## ۹. مشکلات شناخته‌شده

- **هاله سیاه آموزش** (FA): بعضی وقت‌ها تب آموزش زیر هاله سیاه می‌رود و اگر تب اصلی را تکون بدهی درست می‌شود.
- **Onboarding overlay ghost** (EN): Sometimes the Education tab goes underneath the black halo/overlay; moving the main tab fixes it temporarily.

**علت**: Overlay یک `tk.Toplevel` با `overrideredirect` و `topmost=True` است. یک quirk ترتیب‌بندی rendering بین overlay و پنجره اصلی می‌تواند card آموزش را موقتاً پشت backdrop تیره بگذارد. رفع فعلی در `_close_dialog()` (setting `topmost(False)` قبل از `destroy()`) مورد post-close را حل می‌کند؛ مورد حین تور که overlay به‌طور موقت card را می‌پوشاند، هنوز به‌طور کامل حل نشده است.

## ۱۰. محدودیت‌ها و قیود

| محدودیت | توضیحات |
|---|---|
| فقط ویندوز | رمزگذاری DPAPI و toast های winotify خاص ویندوز هستند؛ برنامه برای ویندوز 10/11 طراحی شده |
| پایتون ≥ 3.10 | سینتکس PEP 604 union (`str \| None`) در سراسر کد استفاده شده |
| پورت 8765 ثابت | سرور موبایل روی پورت 8765 گوش می‌کند؛ اگر پورت در حال استفاده باشد، ویژگی بدون اطلاع خاموش می‌شود |
| Playwright آنی | بسته محتوای Playwright (~90 MB) در build اصلی نیست؛ هنگام اولین استفاده از Auto-Sync دانلود می‌شود |
| DPAPI user-scoped | رمز دیتابیس آنلاین به user جاری ویندوز رمزگذاری می‌شود؛ تعویض user، رمز را غیرقابل‌خواندن می‌سازد |

# MTA Server Employees

> MTA server staff & shift management — employees, ranks, shifts, logs, and mobile shift control for MTA server admins.

## English

MTA Server Employees is an employee management system for managing staff, shifts, and activity logs for MTA server administration. The application is built with Python, Tkinter, and [ttkbootstrap](https://ttkbootstrap.readthedocs.io/) and ships as a standalone Windows executable.

### Features

- **Employee management** — add, edit, delete, and search employees (R1–R9 rank system).
- **Shift assignment & tracking** — start and end shifts of three types: *Revive*, *Paziresh*, and *Havaee* with countdown timers and active-shift monitoring.
- **Dashboard** — real-time statistics: shift distribution, recent activity, rank breakdown, and custom charts.
- **Database** — internal SQLite (WAL mode, thread-safe); consistent online-backup-API snapshots. An "online PostgreSQL" setting exists in the UI but is not functional (see Known Issues).
- **In-app updates** — signed (Ed25519 + SHA-256), resumable download, staged install; no reinstall required.
- **Mobile shift management** — assign/end shifts from a phone over the same Wi-Fi network via a local HTTP server and QR code.
- **Auto-paste** — automatically paste shift information into a target window (Windows only).
- **Auto-sync** — sync members from a website using Playwright (delivered on-demand as a content package).
- **Custom locations & rank names** — user-defined shift locations and editable rank labels.
- **Dark/light themes** — toggle in Settings.
- **Multi-language** — English and Persian (Farsi) UI; switch in Settings → Language.
- **Activity logs** — chronological log of all actions.
- **Payroll (حقوق)** — salary calculation for every member except the leader (rank 9). Each member has their own window with shifts (Revive, Paziresh, Havaee, LV), RP (15, 30 and 60 min), mini RP (15 and 30 min), GST and FW, plus an activity panel whose columns have their own amounts for the 7-day period ending on Tuesday (manual or auto-fetch). FW reduces the calculated salary by 10 % each (at most 5). Amounts and fixed salaries by rank are set in Settings, and the final list shows the top three.
- **Onboarding** — a guided tour shown on first launch, with a language prompt before the tour starts.
- **Notifications** — in-app toasts or native Windows notifications.

### Prerequisites

| Requirement | Version | Notes |
|---|---|---|
| Python | ≥ 3.10 | The codebase uses `str \| None` union syntax (PEP 604) |
| PyInstaller | latest | Needed only for building the `.exe` |
| 7-Zip | any | Needed only for the `publish` step of `build.py` |
| Windows | 10 / 11 | The application targets Windows (Tkinter + DPAPI + winotify) |

### Installation & Running from Source

1. Clone or extract the project.
2. (Optional) Create and activate a virtual environment:
   ```bash
   python -m venv venv
   venv\Scripts\activate   # Windows
   source venv/bin/activate # Unix / macOS
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Set environment variables (optional, for the update endpoint):
   Create or edit `.env` in the project root:
   ```
   MTA_UPDATE_URL=https://YourDomain.com/updates/manifest.json
   MTA_CONTENT_URL=https://YourDomain.com/updates/content.json
   ```
5. Run the application:
   ```bash
   python main.py
   ```

On first launch the app asks for a language, then shows the onboarding tour. Completing or skipping the tour sets `onboarding_completed` in `settings.json` so it will not appear again.

### Configuration

All runtime data is anchored next to the executable (frozen build) or the project root (source run), resolved by `core/paths.py`. The following files are created at first run:

| File | Purpose |
|---|---|
| `settings.json` | User preferences: language, theme, notification type, DB type, custom locations, rank names, onboarding flag |
| `employees.db` | SQLite database (employees, shifts, logs) |
| `backups/` | Exported database backups (user-generated) |
| `browser_data/` | Persistent Playwright browser profile (auto-sync feature) |
| `.env` | Environment variables (update URLs) — **not committed** |

### Settings Reference

| Key | Type | Default | Description |
|---|---|---|---|
| `dark_mode` | bool | `false` | Toggle light/dark theme |
| `language` | `"en"` / `"fa"` | `"en"` | UI language |
| `notification_type` | `"app"` / `"windows"` | `"app"` | In-app toasts or native Windows notifications |
| `auto_paste_enabled` | bool | `false` | Enable auto-paste of shift info to a target window |
| `target_window` | string | `""` | Target window title/class for auto-paste |
| `db_type` | `"internal"` / `"online"` | `"internal"` | SQLite or online PostgreSQL |
| `online_db_config.host` | string | `""` | PostgreSQL host |
| `online_db_config.port` | string | `"5432"` | PostgreSQL port |
| `online_db_config.database` | string | `""` | PostgreSQL database name |
| `online_db_config.user` | string | `""` | PostgreSQL username |
| `online_db_config.password` | string | `""` | Stored via Windows DPAPI; never plaintext on disk |
| `custom_locations` | list[str] | `[]` | User-defined shift locations (merged with built-in list) |
| `custom_rank_names` | dict[int→str] | `{}` | Rank name overrides (keys 1–9, max 60 chars) |
| `onboarding_completed` | bool | `false` | Set `true` after first-launch tour |
| `last_update_version` | string | `""` | Highest update version this install has seen (prevents rollback) |
| `last_update_published_at` | string | `""` | Timestamp of the last installed update |

### Shift Types & Locations

| Shift type | Locations | Duration range |
|---|---|---|
| Revive | 16 built-in locations (Pd, FBI, Medic, …) | 15–25 min |
| Paziresh | 16 built-in + `Orzhans`, `Hq` | 15–25 min |
| Havaee | No location (free-floating) | 25–35 min |

### Building a Windows Executable

```bash
python build.py
```

Output: `Compile/MTA Employees.exe` (~45 MB). Playwright and Qt bindings are excluded at build time; Playwright is offered as an on-demand content package at runtime.

### Publishing an Update

```bash
python build.py publish --version 1.1.0 \
  --url "https://<bucket>/content/1.1.0/app.zip" \
  --notes "What's new in 1.1.0"
```

This zips the exe, signs a `manifest.json` with the Ed25519 private key, and writes both to `Compile/release/`. Upload the zip first, then the manifest (last), so a client never sees a manifest pointing at a missing file.

#### One-time update infrastructure setup

1. Create a public HTTP endpoint (e.g. a bucket on your hosting service, path `updates/`).
2. Generate a signing key (private key is gitignored; public key is committed):
   ```bash
   python tools/sign_update.py keygen
   ```
3. Add to `.env`:
   ```
   MTA_UPDATE_URL=https://YourDomain.com/updates/manifest.json
   MTA_CONTENT_URL=https://YourDomain.com/updates/content.json
   ```
4. Rebuild — `build.py` bakes the URLs and public key into the exe.

### Project Structure

```
MTA Employees/
├── main.py                  # Entry point
├── build.py                 # PyInstaller builder + publisher
├── requirements.txt         # Python dependencies
├── .env                     # Environment variables (gitignored)
├── settings.json            # User settings (gitignored, auto-created)
├── employees.db             # SQLite database (gitignored, auto-created)
├── assets/                  # Icons bundled into the exe at build time
├── core/                    # Shared foundations
│   ├── constants.py         # Rank names, shift types, locations
│   ├── models.py            # Dataclasses: Employee, LogEntry, Shift, ActiveShiftView
│   ├── database.py          # SQLite wrapper (WAL, RLock, migrations)
│   ├── app_settings.py      # Persistent settings (JSON + DPAPI encryption)
│   ├── i18n.py              # English / Persian translations
│   ├── theme_manager.py     # Light/dark theme handling
│   └── paths.py             # App-root anchor for runtime data files
├── services/                # Business logic
│   ├── employee_service.py  # Employee CRUD
│   ├── shift_service.py     # Shift start/end, active shifts
│   ├── rank_service.py      # Rank progression
│   ├── kick_service.py      # Kick form
│   ├── backup_service.py    # DB backup/restore
│   ├── auto_sync_service.py # Auto-sync members from website (Playwright)
│   └── charts.py            # Matplotlib chart builders
├── updates/                 # In-app update system
│   ├── update_config.py     # Update endpoints + public key
│   ├── update_manifest.py   # Manifest fetch & version compare
│   ├── update_verify.py     # Ed25519 + SHA-256 verification (fail-closed)
│   ├── update_download.py   # Resumable streaming download
│   ├── update_apply.py      # Staged install and relaunch
│   └── content_packages.py  # On-demand component downloads (Playwright)
├── mobile/                  # Mobile shift backend
│   ├── mobile_shift_service.py  # DB + token logic
│   └── mobile_shift_server.py  # HTTP server for phone UI
├── ui/                      # Tkinter UI
│   ├── app.py               # Main window (EmployeeManagementApp)
│   ├── dashboard_tab.py
│   ├── employees_tab.py
│   ├── shift_tab.py
│   ├── logs_tab.py
│   ├── messages_tab.py
│   ├── settings_tab.py
│   ├── onboarding_dialog.py # First-launch guided tour
│   ├── update_dialog.py     # Update + content download UI
│   ├── notification.py      # Toast + confirmation dialogs
│   └── ...
├── tools/
│   ├── sign_update.py       # Keygen + manifest signing
│   └── serve_updates.py     # Local update bucket stand-in
└── tests/                   # Test scripts
```

### Usage

| Tab | Function |
|---|---|
| **Dashboard** | Statistics, shift distribution, recent activity, rank breakdown |
| **Employees** | Add / edit / delete / search employees; manage ranks |
| **Shifts** | Start or end shifts; view active shifts with countdown timers |
| **Logs** | Chronological activity log |
| **Messages** | Manage reusable text snippets (add / edit / insert to clipboard, optional auto-paste, recently-used list) |
| **Settings** | Theme, language, notification type, auto-paste, DB type + online config, custom locations, rank names, backup, onboarding replay |

### Troubleshooting

| Symptom | Cause / Fix |
|---|---|
| App does not start from source | `python-dotenv` missing from the environment — run `pip install -r requirements.txt` |
| In-app update not offered | `MTA_UPDATE_URL` not set in `.env` at build time — rebuild with the URL configured |
| Update verification fails | The public key (`update_signing.key.pub`) was not baked in — rebuild; or the manifest was tampered — re-sign with `tools/sign_update.py` |
| Auto-sync browser not found | Playwright is delivered on-demand; press Auto-Sync once to trigger the download, or install Chrome/Edge on the machine |
| Mobile shift server not reachable | Ensure phone and PC are on the same Wi-Fi; the server listens on port 8765 |
| Settings not persisting | `settings.json` is anchored to the app root — check that the app runs from the same directory (or is the frozen exe in the right folder) |
| Online DB password not saved | DPAPI is required (Windows only); on non-Windows platforms the password is not stored securely |

### Known Issues

- **Onboarding overlay ghost**: Sometimes the onboarding tutorial card ends up behind the black dim overlay; moving (dragging) the main window temporarily fixes it. This is a rendering/ordering quirk between the overlay `Toplevel` and the main window. The post-close case is mitigated (`_close_dialog()` drops the overlay's `topmost` flag and withdraws it before destroying, so no ghost lingers after the tour). The mid-tour case, where the overlay can briefly cover the card, is not yet fully resolved.
- **Online database is not functional**: The "Online PostgreSQL" panel in Settings exists, but its "Apply" button always fails with *Online database unavailable* — the app's persistence layer is SQLite-only, so the online backend is not reachable. The setting cannot be persisted as verified.
- **Rank progression caps at 6**: Ranks 7–9 exist in the data (and are protected from kick/delete) but `rank_service` has no promotion logic above rank 6; it only reports the *eligible* rank, it never auto-promotes.

### Contribution

This project is proprietary and not open source. External contributions are not accepted. If you work on the MTA server team: clone the repo, follow the module layout in the Project Structure section, and keep `core/` → `services/` → `ui/` layering intact. Run `python -m pytest tests/ -v` before submitting any internal change, and run `graphify update .` to keep the knowledge graph current.

### License

This project is proprietary and licensed for internal MTA server administration use only. No third-party license applies.

---

## فارسی

> مدیریت کارکنان و شیفت سرور MTA — پرسنل، رتبه‌ها، شیفت‌ها، لاگ‌ها و کنترل شیفت از موبایل برای مدیران سرور MTA.

MTA Server Employees (MTA Employee Management) یک سیستم مدیریت پرسنل برای مدیریت کارکنان، شیفت‌ها و لاگ فعالیت‌ها در مدیریت سرور MTA است. برنامه با پایتون، Tkinter و [ttkbootstrap](https://ttkbootstrap.readthedocs.io/) ساخته شده و به‌صورت یک اجرایی مستقل ویندوزی منتشر می‌شود.

### ویژگی‌ها

- **مدیریت پرسنل** — افزودن، ویرایش، حذف و جستجوی کارکنان (سیستم رتبه R1 تا R9).
- **تخصیص و ردیابی شیفت** — شروع و پایان شیفت‌های سه نوع: *ریوایو* (Revive)، *پذیرش* (Paziresh) و *هوایی* (Havaee) با تایمرهای شمارش معکوس و پایش لحظه‌ای.
- **داشبورد** — آمار لحظه‌ای: توزیع شیفت‌ها، فعالیت اخیر، تفکیک رتبه‌ها و نمودارهای سفارشی.
- **پایگاه داده** — SQLite داخلی (حالت WAL، thread-safe)؛ snapshotهای سازگار با API online-backup. یک تنظیم «PostgreSQL آنلاین» در UI وجود دارد ولی عملیاتی نیست (باز «مشکلات شناخته‌شده»).
- **بروزرسانی درون‌برنامه‌ای** — امضای‌شده (Ed25519 + SHA-256)، دانلود قابل‌بازگشت، نصب مرحله‌ای؛ بدون نیاز به نصب مجدد.
- **مدیریت شیفت از موبایل** — تخصیص/پایان شیفت از گوشی از طریق شبکه وای‌فای مشترک، با سرور HTTP محلی و QR code.
- **خودکار پست** — پست خودکار اطلاعات شیفت به پنجره مقصد (فقط ویندوز).
- **همگام‌سازی خودکار** — همگام‌سازی اعضا از وب‌سایت با Playwright (به‌صورت یک بسته محتوای آنی تحویل می‌شود).
- **مکان‌ها و نام رتبه‌های سفارشی** — مکان‌های شیفت تعریف‌شده توسط کاربر و برچسب‌های رتبه قابل ویرایش.
- **تم تاریک/روشن** — تغییر در تنظیمات.
- **چندزبانه** — رابط انگلیسی و فارسی؛ تغییر زبان در تنظیمات → Language.
- **لاگ فعالیت** — لاگ زمانی از همه عملیات.
- **آموزش کاربری** — یک تور گام‌به‌گام در اولین اجرا، با پرسش زبان قبل از شروع آموزش.
- **اعلان‌ها** — اعلان‌های داخل برنامه یا اعلان‌های بومی ویندوز.

### پیش‌نیازها

| پیش‌نیاز | نسخه | توضیحات |
|---|---|---|
| پایتون | ≥ 3.10 | کد از سینتکس PEP 604 (`str \| None`) استفاده می‌کند |
| PyInstaller | جدیدترین | فقط برای ساخت `.exe` لازم است |
| 7-Zip | هر نسخه | فقط برای مرحله `publish` اسکریپت `build.py` لازم است |
| ویندوز | 10 / 11 | برنامه برای ویندوز است (Tkinter + DPAPI + winotify) |

### نصب و اجرا از سورس

1. مخزن را clone یا استخراج کنید.
2. (اختیاری) یک محیط مجازی ایجاد و فعال کنید:
   ```bash
   python -m venv venv
   venv\Scripts\activate   # Windows
   source venv/bin/activate # Unix / macOS
   ```
3. وابستگی‌ها را نصب کنید:
   ```bash
   pip install -r requirements.txt
   ```
4. متغیرهای محیطی را تنظیم کنید (اختیاری، برای آدرس‌های بروزرسانی):
   فایل `.env` را در ریشه پروژه ایجاد یا ویرایش کنید:
   ```
   MTA_UPDATE_URL=https://YourDomain.com/updates/manifest.json
   MTA_CONTENT_URL=https://YourDomain.com/updates/content.json
   ```
5. برنامه را اجرا کنید:
   ```bash
   python main.py
   ```

در اولین اجرا برنامه از زبان می‌پرسد و سپس آموزش کاربری را نشان می‌دهد. تمام یا رد کردن آموزش، `onboarding_completed` در `settings.json` را روی `true` می‌گذارد و دیگر تکرار نمی‌شود.

### پیکربندی

همه داده‌های اجرای برنامه در کنار اجرایی (build فریز) یا ریشه پروژه (اجرا از سورس) قرار دارند و با `core/paths.py` حل می‌شوند. فایل‌های زیر در اولین اجرا ساخته می‌شوند:

| فایل | منظور |
|---|---|
| `settings.json` | ترجیحات کاربر: زبان، تم، نوع اعلان، نوع DB، مکان‌های سفارشی، نام رتبه‌ها، پرچم آموزش |
| `employees.db` | پایگاه داده SQLite (پرسنل، شیفت‌ها، لاگ) |
| `backups/` | پشتیبان‌های export‌شده دیتابیس (توسط کاربر) |
| `browser_data/` | پروفایل مرورگر Playwright دائمی (ویژگی auto-sync) |
| `.env` | متغیرهای محیطی (URLهای بروزرسانی) — **در گیت نیست** |

### مرجع تنظیمات

| کلید | نوع | پیش‌فرض | توضیح |
|---|---|---|---|
| `dark_mode` | bool | `false` | تم روشن/تاریک |
| `language` | `"en"` / `"fa"` | `"en"` | زبان رابط |
| `notification_type` | `"app"` / `"windows"` | `"app"` | اعلان داخل برنامه یا اعلان بومی ویندوز |
| `auto_paste_enabled` | bool | `false` | فعال‌سازی خودکار پست اطلاعات شیفت به پنجره مقصد |
| `target_window` | string | `""` | عنوان/کلاس پنجره مقصد برای خودکار پست |
| `db_type` | `"internal"` / `"online"` | `"internal"` | SQLite یا PostgreSQL آنلاین |
| `online_db_config.host` | string | `""` | هاست PostgreSQL |
| `online_db_config.port` | string | `"5432"` | پورت PostgreSQL |
| `online_db_config.database` | string | `""` | نام دیتابیس PostgreSQL |
| `online_db_config.user` | string | `""` | نام کاربری PostgreSQL |
| `online_db_config.password` | string | `""` | با DPAPI ویندوز ذخیره می‌شود؛ روی دیسک به‌صورت plaintext نیست |
| `custom_locations` | list[str] | `[]` | مکان‌های شیفت تعریف‌شده توسط کاربر (با لیست داخلی ترکیب می‌شود) |
| `custom_rank_names` | dict[int→str] | `{}` | تعویض نام رتبه (کلیدها 1–9، حداکثر 60 کاراکتر) |
| `onboarding_completed` | bool | `false` | بعد از تور اولین اجرا `true` می‌شود |
| `last_update_version` | string | `""` | بالاترین نسخه بروزرسانی‌شده (جلوگیری از rollback) |
| `last_update_published_at` | string | `""` | زمان آخرین بروزرسانی نصب‌شده |

### انواع و مکان‌های شیفت

| نوع شیفت | مکان‌ها | محدوده زمان |
|---|---|---|
| Revive | ۱۶ مکان داخلی (Pd, FBI, Medic, …) | ۱۵–۲۵ دقیقه |
| Paziresh | ۱۶ مکان داخلی + `Orzhans`، `Hq` | ۱۵–۲۵ دقیقه |
| Havaee | بدون مکان | ۲۵–۳۵ دقیقه |

### ساخت اجرایی ویندوز

```bash
python build.py
```

خروجی: `Compile/MTA Employees.exe` (~45 MB). Playwright و Qt bindings در زمان build خارج می‌شوند؛ Playwright در زمان اجرا به‌صورت بسته محتوای آنی تحویل می‌شود.

### انتشار یک بروزرسانی

```bash
python build.py publish --version 1.1.0 \
  --url "https://<bucket>/content/1.1.0/app.zip" \
  --notes "What's new in 1.1.0"
```

این فرمان exe را zip می‌کند، `manifest.json` را با کلید خصوصی Ed25519 امضا می‌کند و هر دو را در `Compile/release/` می‌نویسد. ابتدا zip و سپس manifest (آخر) را آپلود کنید تا مشتری هرگز manifestی را نبیند که به فایل موجود اشاره نکند.

#### تنظیمات زیرساخت بروزرسانی (یک‌بار)

1. یک endpoint عمومی HTTP بسازید (مثلاً یک bucket روی hosting خودتان، با مسیر `updates/`).
2. یک کلید امضا تولید کنید (کلید خصوصی gitignored است؛ کلید عمومی committed است):
   ```bash
   python tools/sign_update.py keygen
   ```
3. به `.env` اضافه کنید:
   ```
   MTA_UPDATE_URL=https://YourDomain.com/updates/manifest.json
   MTA_CONTENT_URL=https://YourDomain.com/updates/content.json
   ```
4. دوباره build کنید — `build.py` URLها و کلید عمومی را در exe baked می‌کند.

### ساختار پروژه

```
MTA Employees/
├── main.py                  # نقطه ورود
├── build.py                 # ساخت‌کننده PyInstaller + انتشار
├── requirements.txt         # وابستگی‌های پایتون
├── .env                     # متغیرهای محیطی (gitignored)
├── settings.json            # تنظیمات کاربر (gitignored، خودکار ساخته می‌شود)
├── employees.db             # پایگاه داده SQLite (gitignored، خودکار)
├── assets/                  # آیکون‌ها (در زمان build به exe بسته می‌شود)
├── core/                    # بنیان‌های مشترک
│   ├── constants.py         # نام رتبه‌ها، انواع شیفت، مکان‌ها
│   ├── models.py            # Dataclassها: Employee, LogEntry, Shift, ActiveShiftView
│   ├── database.py          # Wrapper SQLite (WAL, RLock, migrations)
│   ├── app_settings.py      # تنظیمات پایدار (JSON + رمزنگاری DPAPI)
│   ├── i18n.py              # ترجمه انگلیسی / فارسی
│   ├── theme_manager.py     # مدیریت تم روشن/تاریک
│   └── paths.py             # ریشه‌ی فایل‌های runtime
├── services/                # منطق کسب‌وکار
│   ├── employee_service.py  # CRUD پرسنل
│   ├── shift_service.py     # شروع/پایان شیفت، شیفت‌های فعال
│   ├── rank_service.py      # پیشرفت رتبه
│   ├── kick_service.py      # فرم Kick
│   ├── backup_service.py    # پشتیبان‌گیری/بازیابی DB
│   ├── auto_sync_service.py # همگام‌سازی اعضا از وب (Playwright)
│   └── charts.py            # ساختن نمودار Matplotlib
├── updates/                 # سیستم بروزرسانی درون‌برنامه‌ای
│   ├── update_config.py     # URLها + کلید عمومی
│   ├── update_manifest.py   # دریافت manifest و مقایسه نسخه
│   ├── update_verify.py     # تأیید Ed25519 + SHA-256 (fail-closed)
│   ├── update_download.py   # دانلود streamable قابل بازگشت
│   ├── update_apply.py      # نصب مرحله‌ای و relaunch
│   └── content_packages.py  # دانلود آنی بسته‌ها (Playwright)
├── mobile/                  # بک‌اند شیفت موبایل
│   ├── mobile_shift_service.py  # منطق DB + token
│   └── mobile_shift_server.py  # سرور HTTP برای UI موبایل
├── ui/                      # رابط کاربری Tkinter
│   ├── app.py               # پنجره اصلی (EmployeeManagementApp)
│   ├── dashboard_tab.py
│   ├── employees_tab.py
│   ├── shift_tab.py
│   ├── logs_tab.py
│   ├── messages_tab.py
│   ├── settings_tab.py
│   ├── onboarding_dialog.py # تور اولین اجرا
│   ├── update_dialog.py     # UI بروزرسانی + دانلود محتوا
│   ├── notification.py      # اعلان‌ها + دیالوگ تأیید
│   └── ...
├── tools/
│   ├── sign_update.py       # keygen + امضای manifest
│   └── serve_updates.py     # bucket محلی برای تست
└── tests/                   # تست‌ها
```

### استفاده

| تب | عملکرد |
|---|---|
| **داشبورد** | آمار، توزیع شیفت، فعالیت اخیر، تفکیک رتبه |
| **پرسنل** | افزودن / ویرایش / حذف / جستجوی کارکنان؛ مدیریت رتبه‌ها |
| **شیفت‌ها** | شروع یا پایان شیفت؛ مشاهده شیفت‌های فعال با تایمر |
| **لاگ** | لاگ زمانی فعالیت‌ها |
| **پیام‌ها** | مدیریت متن‌های قابل‌استفاده مجدد (افزودن / ویرایش / درج در clipboard، auto-paste اختیاری، فهرست موارد اخیر) |
| **تنظیمات** | تم، زبان، نوع اعلان، خودکار پست، نوع DB + تنظیمات آنلاین، مکان‌های سفارشی، نام رتبه‌ها، پشتیبان، پخش مجدد onboarding |

### عیب‌یابی

| مشکل | علت / راه‌حل |
|---|---|
| برنامه از سورس شروع نمی‌شود | `python-dotenv` در محیط نصب نیست — `pip install -r requirements.txt` را اجرا کنید |
| بروزرسانی ارائه نمی‌شود | `MTA_UPDATE_URL` در `.env` هنگام build تنظیم نشده — دوباره build کنید |
| تأیید بروزرسانی شکست می‌خورد | کلید عمومی (`update_signing.key.pub`) baked نشده — دوباره build کنید؛ یا manifest دستکاری شده — با `tools/sign_update.py` دوباره امضا کنید |
| مرورگر Auto-sync پیدا نمی‌شود | Playwright به‌صورت آنی تحویل می‌شود؛ یک‌بار Auto-Sync را بزنید تا دانلود شود، یا Chrome/Edge روی دستگاه نصب باشد |
| سرور موبایل در دسترس نیست | گوشی و PC باید در وای‌فای یکسان باشند؛ سرور روی پورت 8765 گوش می‌کند |
| تنظیمات ذخیره نمی‌شوند | `settings.json` به ریشه برنامه anchor شده — مطمئن شوید از همان دی렉توری اجرا می‌کنید |
| رمز دیتابیس آنلاین ذخیره نمی‌شود | DPAPI فقط روی ویندوز موجود است؛ روی پلتفرم‌های دیگر رمز به‌صورت امن ذخیره نمی‌شود |

### مشکلات شناخته‌شده

- **هاله سیاه آموزش**: بعضی وقت‌ها کارت آموزش زیر هاله سیاه می‌رود و اگر پنجره اصلی را جابه‌جا (تکون) بدهی موقتاً درست می‌شود. این یک quirk ترتیب‌بندی rendering بین overlay `Toplevel` و پنجره اصلی است. مورد post-close اصلاح شده (`_close_dialog()` پیش از destroy، پرچم `topmost` overlay را پایین می‌آورد و آن را withdraw می‌کند، پس هیچ هاله‌ای پس از تور باقی نمی‌ماند). مورد حین تور، که overlay به‌طور موقت کارت را می‌پوشاند، هنوز به‌طور کامل حل نشده است.
- **دیتابیس آنلاین فعال نیست**: پنل «PostgreSQL آنلاین» در تنظیمات وجود دارد، ولی دکمه «Apply» همیشه با خطای *Online database unavailable* شکست می‌خورد — لایه ذخیره‌سازی اپ فقط SQLite است و backend آنلاین قابل‌دسترس نیست. بنابراین تنظیم به‌عنوان verify‌شده ذخیره نمی‌شود.
- **پیشرفت رتبه در ۶ سقف دارد**: رتبه‌های ۷–۹ در داده وجود دارند (و از kick/حذف محافظت‌شده‌اند) ولی `rank_service` منطق ارتقا بالاتر از رتبه ۶ ندارد؛ فقط رتبه *حقوقی* را گزارش می‌کند و هرگز خودکار ارتقا نمی‌دهد.

### مشارکت

این پروژه مالکیت خصوصی است و open-source نیست. مشارکت بیرونی پذیرفته نمی‌شود. اگر در تیم سرور MTA کار می‌کنید: مخزن را clone کنید، ساختار ماژول‌ها در بخش «ساختار پروژه» را رعایت کنید و لایه‌بندی `core/` ← `services/` ← `ui/` را دست‌نخورده نگه دارید. پیش از هر تغییر داخلی، `python -m pytest tests/ -v` را اجرا کنید و برای تازه‌نگه‌داشتن گراف دانش، `graphify update .` را بزنید.

### لایسنس

این پروژه مالکیت خصوصی است و فقط برای استفاده داخلی مدیریت سرور MTA لایسنس‌دهی شده است. هیچ لایسنس شخص ثالثی اعمال نمی‌شود.

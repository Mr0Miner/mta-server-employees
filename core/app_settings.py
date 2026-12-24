import base64
import ctypes
import json
import os

from core.paths import data_path
from core.payroll import normalize_payroll_settings

SETTINGS_FILE = "settings.json"


def _settings_path() -> str:
    """Absolute path to ``settings.json``, anchored next to the app (or exe).

    Using :func:`core.paths.data_path` means the file is found no matter what the
    current working directory is (source run, shortcut, or frozen build).
    """
    return data_path(SETTINGS_FILE)

# ---------------------------------------------------------------------------
# DPAPI helpers (Windows) — ctypes wrapper around CryptProtectData /
# CryptUnprotectData. No external dependency. Falls back gracefully on
# non-Windows or if the API is unavailable.
# ---------------------------------------------------------------------------

def _dpapi_available() -> bool:
    try:
        return hasattr(ctypes.windll, "crypt32") and hasattr(ctypes.windll, "kernel32")
    except Exception:
        return False


def _dpapi_encrypt(plaintext: str) -> str | None:
    """Encrypt with current-user DPAPI, return base64 or None on failure."""
    if not plaintext or not _dpapi_available():
        return None
    try:
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        def _blob_from_bytes(data: bytes) -> DATA_BLOB:
            buf = ctypes.create_string_buffer(data)
            return DATA_BLOB(ctypes.sizeof(buf) - 1 if data else 0, ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32

        raw = plaintext.encode("utf-8")
        blob_in = DATA_BLOB(len(raw), ctypes.cast(ctypes.create_string_buffer(raw), ctypes.POINTER(ctypes.c_char)))
        blob_out = DATA_BLOB()

        # CryptProtectData(DATA_BLOB *pDataIn, LPCWSTR szDataDescr, DATA_BLOB *pOptionalEntropy,
        #                  PVOID pvReserved, CRYPTPROTECT_PROMPTSTRUCT *pPromptStruct,
        #                  DWORD dwFlags, DATA_BLOB *pDataOut)
        ok = crypt32.CryptProtectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        )
        if not ok or not blob_out.pbData:
            return None
        try:
            enc = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            return base64.b64encode(enc).decode("ascii")
        finally:
            try:
                kernel32.LocalFree(blob_out.pbData)
            except Exception:
                pass
    except Exception:
        return None


def _dpapi_decrypt(b64: str) -> str | None:
    """Decrypt a DPAPI base64 blob, return plaintext or None on failure."""
    if not b64 or not _dpapi_available():
        return None
    try:
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32

        raw = base64.b64decode(b64.encode("ascii"))
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = DATA_BLOB()

        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        )
        if not ok or not blob_out.pbData:
            return None
        try:
            dec = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            return dec.decode("utf-8")
        finally:
            try:
                kernel32.LocalFree(blob_out.pbData)
            except Exception:
                pass
    except Exception:
        return None


class AppSettings:
    def __init__(self):
        self.data = self._load()

    def _load(self) -> dict:
        if os.path.isfile(_settings_path()):
            try:
                with open(_settings_path(), "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if isinstance(data, dict):
                    return data
            except (OSError, json.JSONDecodeError):
                pass
        return {
            "dark_mode": False,
            "language": "en",
            "notification_type": "app",
            "auto_paste_enabled": False,
            "target_window": "",
            "db_type": "internal",
            "online_db_config": {
                "host": "",
                "port": "5432",
                "database": "",
                "user": "",
                "password": "",
            },
            "custom_locations": [],
            "custom_rank_names": {},
            "onboarding_completed": False,
        }

    def save(self) -> None:
        """Write settings atomically.

        The previous implementation truncated the file in place, so a crash or
        power loss mid-write left a corrupt settings.json that silently loaded as
        the built-in defaults — losing the user's language, theme and saved
        credentials with no warning.
        """
        path = _settings_path()
        tmp = path + ".tmp"
        try:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(self.data, handle, indent=2, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            try:
                if os.path.isfile(tmp):
                    os.remove(tmp)
            except OSError:
                pass

    # -- update state ------------------------------------------------------
    # Records which update releases this install has already seen, so a
    # re-served (replayed) signed manifest cannot be installed twice or used to
    # move the app backwards.  Losing this only means an update is offered
    # again; it never affects user data.

    @property
    def last_update_version(self) -> str:
        return str(self.data.get("last_update_version") or "")

    @last_update_version.setter
    def last_update_version(self, value: str) -> None:
        self.data["last_update_version"] = value if isinstance(value, str) else ""
        self.save()

    @property
    def last_update_published_at(self) -> str:
        return str(self.data.get("last_update_published_at") or "")

    @last_update_published_at.setter
    def last_update_published_at(self, value: str) -> None:
        self.data["last_update_published_at"] = value if isinstance(value, str) else ""
        self.save()

    @property
    def dark_mode(self) -> bool:
        return bool(self.data.get("dark_mode", False))

    @dark_mode.setter
    def dark_mode(self, value: bool) -> None:
        self.data["dark_mode"] = bool(value)
        self.save()

    @property
    def language(self) -> str:
        lang = self.data.get("language", "en")
        return lang if lang in ("en", "fa") else "en"

    @language.setter
    def language(self, value: str) -> None:
        self.data["language"] = value if value in ("en", "fa") else "en"
        self.save()

    @property
    def notification_type(self) -> str:
        value = self.data.get("notification_type", "app")
        return value if value in ("app", "windows") else "app"

    @notification_type.setter
    def notification_type(self, value: str) -> None:
        self.data["notification_type"] = (
            value if value in ("app", "windows") else "app"
        )
        self.save()

    @property
    def auto_paste_enabled(self) -> bool:
        return bool(self.data.get("auto_paste_enabled", False))

    @auto_paste_enabled.setter
    def auto_paste_enabled(self, value: bool) -> None:
        self.data["auto_paste_enabled"] = bool(value)
        self.save()

    @property
    def target_window(self) -> str:
        value = self.data.get("target_window", "")
        return value if isinstance(value, str) else ""

    @target_window.setter
    def target_window(self, value: str) -> None:
        self.data["target_window"] = value if isinstance(value, str) else ""
        self.save()

    @property
    def db_type(self) -> str:
        return self.data.get("db_type", "internal")

    @db_type.setter
    def db_type(self, value: str) -> None:
        self.data["db_type"] = value if value in ("internal", "online") else "internal"
        self.save()

    @property
    def online_db_config(self) -> dict:
        raw = self.data.get("online_db_config", {})
        if not isinstance(raw, dict):
            raw = {}
        cfg = {
            "host": raw.get("host", ""),
            "port": raw.get("port", "5432"),
            "database": raw.get("database", ""),
            "user": raw.get("user", ""),
            "password": "",
        }
        stored = raw.get("password", "")
        if isinstance(stored, str) and stored:
            # Secure storage holds the real value; the plaintext key is never
            # written back to disk.
            cfg["password"] = self._load_online_db_password(stored)
        return cfg

    @online_db_config.setter
    def online_db_config(self, value: dict) -> None:
        if not isinstance(value, dict):
            value = {}
        # The plaintext password is lifted out before the dict is persisted;
        # only a keyring handle (or a DPAPI blob) is written to settings.json.
        raw = {
            "host": value.get("host", ""),
            "port": value.get("port", "5432"),
            "database": value.get("database", ""),
            "user": value.get("user", ""),
            "password": "",
        }
        password = value.get("password", "")
        if isinstance(password, str) and password:
            handle = self._store_online_db_password(password)
            if handle:
                raw["password"] = handle
        self.data["online_db_config"] = raw
        self.save()

    # Key under which the encrypted online-DB password blob is kept.
    _ONLINE_DB_SECRET_KEY = "_online_db_password_dpapi"

    def _store_online_db_password(self, plaintext: str) -> str:
        """Persist the online DB password securely and return its storage handle.

        Returns an empty string when no secure store is available, in which
        case the caller leaves the password blank rather than writing plaintext.
        """
        enc = _dpapi_encrypt(plaintext)
        if enc is None:
            # Fail secure: do not fall back to plaintext.
            return ""
        self.data[self._ONLINE_DB_SECRET_KEY] = enc
        return self._ONLINE_DB_SECRET_KEY

    def _load_online_db_password(self, handle: str) -> str:
        """Resolve a stored handle back to the plaintext password, migrating
        legacy plaintext values on first read."""
        if not isinstance(handle, str):
            return ""
        if handle == self._ONLINE_DB_SECRET_KEY:
            blob = self.data.get(self._ONLINE_DB_SECRET_KEY, "")
            if isinstance(blob, str) and blob:
                return _dpapi_decrypt(blob) or ""
            return ""
        # Legacy installs stored the real password here in plaintext. Migrate it
        # once, and only drop the plaintext after the secure copy is verified.
        if handle:
            enc = _dpapi_encrypt(handle)
            if enc is not None:
                # Verify the round-trip before discarding the plaintext, so a
                # failed DPAPI call can never lose the credential.
                if _dpapi_decrypt(enc) == handle:
                    self.data[self._ONLINE_DB_SECRET_KEY] = enc
                    self.data["online_db_config"]["password"] = self._ONLINE_DB_SECRET_KEY
                    self.save()
            return handle
        return ""

    @property
    def custom_locations(self) -> list:
        value = self.data.get("custom_locations", [])
        return value if isinstance(value, list) else []

    @custom_locations.setter
    def custom_locations(self, value: list) -> None:
        self.data["custom_locations"] = value if isinstance(value, list) else []
        self.save()

    @property
    def custom_rank_names(self) -> dict:
        v = self.data.get("custom_rank_names", {})
        if not isinstance(v, dict):
            return {}
        out: dict = {}
        for k, val in v.items():
            try:
                rk = int(k)
            except Exception:
                continue
            if isinstance(val, str) and val.strip():
                out[str(rk)] = val.strip()[:60]
            elif val:
                out[str(rk)] = str(val).strip()[:60]
        return out

    @custom_rank_names.setter
    def custom_rank_names(self, value: dict) -> None:
        if not isinstance(value, dict):
            value = {}
        cleaned: dict = {}
        for k, v in value.items():
            try:
                rk = int(k)
            except Exception:
                continue
            if 1 <= rk <= 9 and isinstance(v, str) and v.strip():
                cleaned[str(rk)] = v.strip()[:60]
            elif 1 <= rk <= 9 and v:
                cleaned[str(rk)] = str(v).strip()[:60]
        self.data["custom_rank_names"] = cleaned
        self.save()

    # -- Payroll (حقوق) ----------------------------------------------------
    # Per-unit amounts, fixed salaries by rank and the activity-page URL used
    # by auto-fetch. Stored as plain numbers/strings; no secrets live here.

    @property
    def payroll(self) -> dict:
        return normalize_payroll_settings(self.data.get("payroll"))

    @payroll.setter
    def payroll(self, value: dict) -> None:
        self.data["payroll"] = normalize_payroll_settings(value)
        self.save()

    # -- Onboarding --------------------------------------------------------
    # Tracks whether the user has completed the first-launch tutorial.

    @property
    def onboarding_completed(self) -> bool:
        return bool(self.data.get("onboarding_completed", False))

    @onboarding_completed.setter
    def onboarding_completed(self, value: bool) -> None:
        self.data["onboarding_completed"] = bool(value)
        self.save()




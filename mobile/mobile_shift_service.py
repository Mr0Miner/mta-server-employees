"""Mobile Shift Management — concurrency / session service.

Single source of truth for ``is_mobile_shift_active`` state.
Stored in SQLite (same DB file as the rest of the app) so every thread
and the HTTP server see the same state.  A background reaper thread
releases stale sessions that missed their heartbeat.

Thread-safety
-------------
* All DB access goes through ``Database._lock`` (shared RLock-like).
* ``MobileShiftService`` adds its own ``threading.RLock`` around
  create/heartbeat/release to prevent TOCTOU races.

Token
-----
``secrets.token_urlsafe(32)`` — 256-bit entropy, URL-safe, ~43 chars.
The token is the sole auth for the mobile session (bearer).
"""

from __future__ import annotations

import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from typing import Dict, Optional


# Default inactivity timeout (seconds).  Requirement says 15-30 min;
# we default to 20 min; configurable per session.
DEFAULT_TIMEOUT_SECONDS = 20 * 60

# How often the reaper sweeps for expired sessions (seconds).
REAPER_INTERVAL = 30

# How often the PC polls for lock state (ms) — see shift_tab.py.
PC_POLL_MS = 2000

# How often the mobile browser heartbeats (ms).
MOBILE_HEARTBEAT_MS = 25_000


class MobileShiftService:
    """DB-backed mobile-shift lock + session lifecycle."""

    def __init__(self, db, timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS):
        self.db = db
        self.default_timeout = int(timeout_seconds)
        self._lock = threading.RLock()
        self._reaper_thread: Optional[threading.Thread] = None
        self._reaper_stop = threading.Event()
        self._ensure_table()

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------
    def _ensure_table(self) -> None:
        try:
            with self.db._lock:
                cur = self.db.conn.cursor()
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS mobile_shift_sessions(
                        token           TEXT PRIMARY KEY,
                        created_at      TEXT NOT NULL,
                        last_heartbeat  TEXT NOT NULL,
                        expires_at      TEXT NOT NULL,
                        is_active       INTEGER NOT NULL DEFAULT 1,
                        timeout_seconds INTEGER NOT NULL
                    )
                    """
                )
                # Helpful index for active lookup
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_mobile_active "
                    "ON mobile_shift_sessions(is_active, expires_at)"
                )
                self.db.conn.commit()
        except sqlite3.Error:
            pass

    # ------------------------------------------------------------------
    # Time helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _now_dt() -> datetime:
        return datetime.now()

    @staticmethod
    def _fmt(dt: datetime) -> str:
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _parse(s: str) -> datetime:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")

    # ------------------------------------------------------------------
    # Internal: expire stale rows (idempotent)
    # ------------------------------------------------------------------
    def _expire_stale(self) -> int:
        """Mark expired active sessions as inactive. Return count expired."""
        now = self._fmt(self._now_dt())
        try:
            with self._lock:
                with self.db._lock:
                    cur = self.db.conn.cursor()
                    cur.execute(
                        """
                        UPDATE mobile_shift_sessions
                        SET is_active = 0
                        WHERE is_active = 1
                          AND (expires_at <= ? OR last_heartbeat <= ?)
                        """,
                        (now, self._fmt(self._now_dt() - timedelta(seconds=self.default_timeout))),
                    )
                    # Also catch any row whose last_heartbeat is too old
                    # even if expires_at was extended — heartbeat is source of truth.
                    # The query above already handles last_heartbeat staleness
                    # via the second condition; we commit and return rowcount.
                    self.db.conn.commit()
                    return cur.rowcount
        except sqlite3.Error:
            return 0
        return 0

    def _is_heartbeat_stale(self, last_hb_str: str, timeout: int) -> bool:
        try:
            last = self._parse(last_hb_str)
        except Exception:
            return True
        age = (self._now_dt() - last).total_seconds()
        return age > timeout

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def get_active_session(self) -> Optional[Dict]:
        """Return the current active session dict or None (lazy-expires stale)."""
        try:
            with self.db._lock:
                cur = self.db.conn.cursor()
                cur.execute(
                    """
                    SELECT token, created_at, last_heartbeat, expires_at,
                           is_active, timeout_seconds
                    FROM mobile_shift_sessions
                    WHERE is_active = 1
                    ORDER BY created_at DESC
                    LIMIT 1
                    """
                )
                row = cur.fetchone()
        except sqlite3.Error:
            return None
        if row is None:
            return None
        d = {
            "token": row["token"],
            "created_at": row["created_at"],
            "last_heartbeat": row["last_heartbeat"],
            "expires_at": row["expires_at"],
            "is_active": int(row["is_active"]),
            "timeout_seconds": int(row["timeout_seconds"]),
        }
        # Lazy expiry: if heartbeat is stale or expires_at passed, expire it now.
        if self._is_heartbeat_stale(d["last_heartbeat"], d["timeout_seconds"]):
            self.release(token=d["token"])
            return None
        try:
            if self._parse(d["expires_at"]) <= self._now_dt():
                self.release(token=d["token"])
                return None
        except Exception:
            pass
        return d

    def is_locked(self) -> bool:
        """True if a mobile session currently holds the PC lock."""
        return self.get_active_session() is not None

    def get_status(self) -> Dict:
        """Status payload for PC polling / mobile heartbeat response.

        Never includes the session token: this payload is served over HTTP, so a
        credential here would be readable by any device that can reach the port.
        Callers that legitimately hold the token (the desktop UI) keep their own
        copy.
        """
        sess = self.get_active_session()
        if sess is None:
            return {"active": False, "remaining_seconds": 0}
        try:
            expires = self._parse(sess["expires_at"])
            remaining = max(0, int((expires - self._now_dt()).total_seconds()))
        except Exception:
            remaining = 0
        # Remaining by heartbeat timeout as well
        try:
            last = self._parse(sess["last_heartbeat"])
            hb_remaining = max(0, int(sess["timeout_seconds"] - (self._now_dt() - last).total_seconds()))
            remaining = min(remaining, hb_remaining)
        except Exception:
            pass
        return {
            "active": True,
            "created_at": sess["created_at"],
            "last_heartbeat": sess["last_heartbeat"],
            "expires_at": sess["expires_at"],
            "timeout_seconds": sess["timeout_seconds"],
            "remaining_seconds": remaining,
        }

    def validate_token(self, token: str) -> bool:
        if not token or not isinstance(token, str):
            return False
        sess = self.get_active_session()
        if sess is None:
            return False
        # Use secrets.compare_digest to avoid timing side-channel
        try:
            return secrets.compare_digest(sess["token"], token.strip())
        except Exception:
            return sess["token"] == token.strip()

    def create_session(self, timeout_seconds: Optional[int] = None) -> Dict:
        """Create a mobile session, or report that one is already active.

        The returned dict always carries ``created``.  When ``created`` is False
        an active session already exists and its token is **not** included: only
        the owner of the current session may see its credential.  Handing the
        live token to a fresh caller would let any unauthenticated device on the
        LAN take over shift control.
        """
        timeout = int(timeout_seconds) if timeout_seconds else self.default_timeout
        # Clamp to sane bounds (allow 2 s for tests; production uses 15-30 min)
        timeout = max(2, min(3600, timeout))

        with self._lock:
            existing = self.get_active_session()
            if existing is not None:
                return {
                    "created": False,
                    "active": True,
                    "token": None,
                    "created_at": existing["created_at"],
                    "last_heartbeat": existing["last_heartbeat"],
                    "expires_at": existing["expires_at"],
                    "timeout_seconds": existing["timeout_seconds"],
                }

            token = secrets.token_urlsafe(32)
            now = self._now_dt()
            expires = now + timedelta(seconds=timeout)
            row = {
                "token": token,
                "created_at": self._fmt(now),
                "last_heartbeat": self._fmt(now),
                "expires_at": self._fmt(expires),
                "timeout_seconds": timeout,
            }
            try:
                with self.db._lock:
                    cur = self.db.conn.cursor()
                    cur.execute(
                        """
                        INSERT INTO mobile_shift_sessions
                            (token, created_at, last_heartbeat, expires_at, is_active, timeout_seconds)
                        VALUES (?, ?, ?, ?, 1, ?)
                        """,
                        (row["token"], row["created_at"], row["last_heartbeat"], row["expires_at"], row["timeout_seconds"]),
                    )
                    self.db.conn.commit()
            except sqlite3.Error as exc:
                from core.database import DatabaseError
                raise DatabaseError(f"Failed to create mobile session: {exc}") from exc

            # Log for audit trail
            try:
                self.db.add_log(f"Mobile shift session created (expires {row['expires_at']})")
            except Exception:
                pass
            row["created"] = True
            row["active"] = True
            return row

    def heartbeat(self, token: str) -> Optional[Dict]:
        """Refresh last_heartbeat for *token*. Return updated session or None if invalid/expired."""
        if not token or not isinstance(token, str):
            return None
        token = token.strip()
        with self._lock:
            sess = self.get_active_session()
            if sess is None or not self.validate_token(token):
                return None
            # Check heartbeat staleness before refreshing
            if self._is_heartbeat_stale(sess["last_heartbeat"], sess["timeout_seconds"]):
                self.release(token=token)
                return None
            now = self._now_dt()
            new_expires = now + timedelta(seconds=sess["timeout_seconds"])
            try:
                with self.db._lock:
                    cur = self.db.conn.cursor()
                    cur.execute(
                        """
                        UPDATE mobile_shift_sessions
                        SET last_heartbeat = ?, expires_at = ?
                        WHERE token = ? AND is_active = 1
                        """,
                        (self._fmt(now), self._fmt(new_expires), token),
                    )
                    self.db.conn.commit()
                    if cur.rowcount == 0:
                        return None
            except sqlite3.Error:
                return None
            sess["last_heartbeat"] = self._fmt(now)
            sess["expires_at"] = self._fmt(new_expires)
            return sess

    def release(self, token: Optional[str] = None) -> bool:
        """Release the lock. If *token* given, only that session; else active one.

        Returns True if something was released.
        """
        with self._lock:
            try:
                with self.db._lock:
                    cur = self.db.conn.cursor()
                    if token:
                        cur.execute(
                            "UPDATE mobile_shift_sessions SET is_active = 0 WHERE token = ? AND is_active = 1",
                            (token.strip(),),
                        )
                    else:
                        cur.execute(
                            "UPDATE mobile_shift_sessions SET is_active = 0 WHERE is_active = 1"
                        )
                    self.db.conn.commit()
                    released = cur.rowcount > 0
            except sqlite3.Error:
                return False
            if released:
                try:
                    self.db.add_log("Mobile shift session released")
                except Exception:
                    pass
            return released

    # ------------------------------------------------------------------
    # Reaper thread — auto-releases stale sessions even if nobody polls
    # ------------------------------------------------------------------
    def start_reaper(self) -> None:
        if self._reaper_thread is not None and self._reaper_thread.is_alive():
            return
        self._reaper_stop.clear()

        def _loop():
            while not self._reaper_stop.wait(REAPER_INTERVAL):
                try:
                    sess = self.get_active_session()
                    # get_active_session already lazy-expires; just calling it
                    # is enough to reap.  We also sweep any orphans.
                    if sess is None:
                        # Sweep any lingering rows that slipped past lazy check
                        try:
                            with self.db._lock:
                                cur = self.db.conn.cursor()
                                cur.execute(
                                    "UPDATE mobile_shift_sessions SET is_active = 0 "
                                    "WHERE is_active = 1 AND expires_at <= ?",
                                    (self._fmt(self._now_dt()),),
                                )
                                self.db.conn.commit()
                        except Exception:
                            pass
                except Exception:
                    pass

        self._reaper_thread = threading.Thread(target=_loop, name="mobile-shift-reaper", daemon=True)
        self._reaper_thread.start()

    def stop_reaper(self) -> None:
        self._reaper_stop.set()
        if self._reaper_thread is not None:
            self._reaper_thread.join(timeout=2)
            self._reaper_thread = None

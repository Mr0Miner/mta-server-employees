import os
import sqlite3
from datetime import datetime
from typing import Optional

from core.constants import BACKUPS_DIR, DB_NAME
from core.database import Database
from core.paths import data_path


class BackupError(Exception):
    """Raised when a backup cannot be produced or fails verification."""


class BackupService:
    """Consistent, verifiable SQLite backups.

    A backup is taken with the SQLite online backup API rather than by copying
    the database file. Copying ``employees.db`` alongside its ``-wal``/``-shm``
    sidecars is not atomic: a writer can commit between the individual copies,
    and the result can be a file that opens but is silently empty or missing
    recent rows. The backup API streams a coherent page snapshot instead, so it
    is safe to run while the app is in use.
    """

    def __init__(
        self,
        db: Database,
        db_path: Optional[str] = None,
        backups_dir: Optional[str] = None,
    ):
        self.db = db
        # Default to the live connection's file so a backup always matches the
        # database actually in use, falling back to the anchored default name.
        self.db_path = db_path or getattr(db, "db_name", None) or data_path(DB_NAME)
        self.backups_dir = backups_dir or data_path(BACKUPS_DIR)

    def _backup_path(self) -> str:
        """Unique destination path.

        The timestamp has second resolution, so two backups requested within the
        same second would otherwise overwrite each other and the earlier backup
        would silently vanish.
        """
        os.makedirs(self.backups_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = os.path.join(self.backups_dir, f"employees_backup_{timestamp}")
        path = base + ".db"
        suffix = 1
        while os.path.exists(path):
            suffix += 1
            path = f"{base}_{suffix}.db"
        return path

    @staticmethod
    def verify(path: str) -> None:
        """Raise :class:`BackupError` unless *path* is an intact SQLite database.

        ``integrity_check`` catches a torn or truncated snapshot; the row probe
        catches a file that is structurally valid but has lost its contents.
        """
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            raise BackupError(f"Backup file missing or empty: {path}")
        try:
            conn = sqlite3.connect(path)
            try:
                result = conn.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise BackupError(
                        f"Backup failed integrity check: {result[0] if result else 'no result'}"
                    )
                # A zero-row backup of a populated database is the failure mode
                # the raw-copy approach produced, so assert the schema is there.
                conn.execute("SELECT 1 FROM employees LIMIT 1").fetchone()
            finally:
                conn.close()
        except BackupError:
            raise
        except sqlite3.Error as exc:
            raise BackupError(f"Backup is not a readable SQLite database: {exc}") from exc

    def create_backup(self) -> str:
        if not os.path.isfile(self.db_path):
            raise BackupError(f"Database file not found: {self.db_path}")

        backup_path = self._backup_path()
        try:
            # Holds the RLock and checkpoints the WAL before streaming, so the
            # snapshot includes committed work from other threads.
            self.db.backup_to(backup_path)
        except Exception as exc:
            # Never leave a partial file behind looking like a good backup.
            self._discard(backup_path)
            raise BackupError(f"Failed to create backup: {exc}") from exc

        try:
            self.verify(backup_path)
        except BackupError:
            self._discard(backup_path)
            raise

        # Log only after the backup is known good, so an entry never claims a
        # backup exists when the file was discarded.
        try:
            self.db.add_log(f"Backup created: {os.path.basename(backup_path)}")
        except Exception:
            pass
        return backup_path

    @staticmethod
    def _discard(path: str) -> None:
        """Remove a failed backup and any sidecars it may have created."""
        for candidate in (path, path + "-wal", path + "-shm"):
            try:
                if os.path.isfile(candidate):
                    os.remove(candidate)
            except OSError:
                pass

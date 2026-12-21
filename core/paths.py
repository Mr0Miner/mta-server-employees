"""Filesystem anchors that resolve the same way from source and from a frozen exe.

Runtime data (the SQLite database, ``settings.json``, ``browser_data/``,
``update_config.json``, backups) is anchored to :func:`app_root` so it never
follows the module that happens to reference it. From source that is the project
root (the folder holding ``main.py``); in a PyInstaller build it is the folder
containing the executable.
"""

from __future__ import annotations

import os
import sys


def app_root() -> str:
    """Directory that anchors runtime data files."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    # core/paths.py -> core -> project root
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_path(*parts: str) -> str:
    """Absolute path to a runtime data file/folder anchored at :func:`app_root`.

    Keeps the database, ``settings.json``, ``backups/`` and friends next to the
    executable (frozen) or the project root (source), no matter what the current
    working directory happens to be.
    """
    return os.path.join(app_root(), *parts)

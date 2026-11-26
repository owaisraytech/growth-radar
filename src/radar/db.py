"""Where the current database lives and how to open it.

Every load writes a new file `radar_<timestamp>.duckdb` and then moves the small
`CURRENT` pointer to it. The running app keeps reading the old file until it sees
the pointer change, so a refresh never fights the app for a file lock (Windows).
"""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path

import duckdb

POINTER = "CURRENT"
DB_GLOB = "radar_*.duckdb"


def set_current(db_dir: Path, db_path: Path) -> None:
    """Point CURRENT at db_path (atomic replace, retried if Windows briefly locks it)."""
    tmp = db_dir / f"{POINTER}.tmp"
    tmp.write_text(db_path.name, encoding="utf-8")
    for attempt in range(10):
        try:
            os.replace(tmp, db_dir / POINTER)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.1)


def current_db_path(db_dir: Path) -> Path | None:
    """The database the app should read, or None if nothing has been loaded yet."""
    pointer = db_dir / POINTER
    if not pointer.is_file():
        return None
    path = db_dir / pointer.read_text(encoding="utf-8").strip()
    return path if path.is_file() else None


def connect_read_only(db_path: Path) -> duckdb.DuckDBPyConnection:
    """Read-only connection that cannot touch other files (used by the app and chat)."""
    return duckdb.connect(str(db_path), read_only=True, config={"enable_external_access": False})


def read_meta(db_path: Path) -> dict[str, str]:
    """Key/value facts written at load time (as_of, loaded_at, source, row counts)."""
    con = connect_read_only(db_path)
    try:
        return dict(con.execute("SELECT key, value FROM _meta").fetchall())
    finally:
        con.close()


def prune_old(db_dir: Path, keep: int = 3) -> list[Path]:
    """Delete old database versions, keeping the newest `keep` and the current one.

    Files still open by a running app are skipped and retried on the next load.
    """
    current = current_db_path(db_dir)
    files = sorted(db_dir.glob(DB_GLOB), key=lambda p: p.name, reverse=True)
    removed: list[Path] = []
    for path in files[keep:]:
        if current is not None and path == current:
            continue
        with contextlib.suppress(PermissionError, OSError):
            path.unlink()
            wal = path.with_name(path.name + ".wal")
            if wal.exists():
                wal.unlink()
            removed.append(path)
    return removed

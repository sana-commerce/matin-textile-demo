# -*- coding: utf-8 -*-
"""SANA SQLite storage foundation: safe connections, schema versioning and backups.

The module is deliberately small and dependency-free. It does not make an
ephemeral hosting filesystem durable; production deployments must mount durable
storage or use a managed database and an off-host backup destination.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1

def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def connect_database(path, timeout=20):
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
    if str(db_path) != ":memory:":
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
        if mode != "wal":
            conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    return conn

def initialize_metadata(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sana_schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL,
            description TEXT NOT NULL
        )
    """)
    row = conn.execute(
        "SELECT MAX(version) AS version FROM sana_schema_migrations"
    ).fetchone()
    current = int(row["version"] or 0)
    if current > SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema version {current} is newer than supported {SCHEMA_VERSION}."
        )
    if current < 1:
        conn.execute(
            "INSERT INTO sana_schema_migrations(version, applied_at, description) VALUES(?,?,?)",
            (1, utc_now(), "Initialize SANA schema version tracking"),
        )
    conn.commit()
    return SCHEMA_VERSION

def database_health(conn):
    result = conn.execute("PRAGMA quick_check").fetchone()
    integrity = result[0] if result else "unknown"
    row = conn.execute(
        "SELECT MAX(version) AS version FROM sana_schema_migrations"
    ).fetchone()
    return {
        "ok": integrity == "ok",
        "integrity": integrity,
        "schema_version": int(row["version"] or 0) if row else 0,
    }

def create_backup(source_path, backup_dir=None, keep=14):
    """Create a transactionally consistent SQLite backup and prune old backups."""
    source = Path(source_path)
    if not source.exists():
        raise FileNotFoundError(f"Database file does not exist: {source}")
    target_dir = Path(
        backup_dir or os.environ.get(
            "SANA_BACKUP_DIR", str(source.parent / "backups")
        )
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = target_dir / f"{source.stem}-{stamp}.sqlite3"
    fd, temp_name = tempfile.mkstemp(
        prefix=".sana-backup-", suffix=".sqlite3", dir=str(target_dir)
    )
    os.close(fd)
    temp = Path(temp_name)
    try:
        src = sqlite3.connect(str(source), timeout=30)
        dst = sqlite3.connect(str(temp), timeout=30)
        try:
            src.backup(dst)
            check = dst.execute("PRAGMA integrity_check").fetchone()
            if not check or check[0] != "ok":
                raise RuntimeError("Backup integrity check failed.")
            dst.commit()
        finally:
            dst.close()
            src.close()
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, target)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    backups = sorted(
        target_dir.glob(f"{source.stem}-*.sqlite3"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in backups[max(1, int(keep)):]:
        old.unlink(missing_ok=True)
    return target

def verify_backup(path):
    conn = sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return bool(row and row[0] == "ok")
    finally:
        conn.close()

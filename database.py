"""Upgrade only the schema used on main. The 2025 prototypes are unrelated."""
import sqlite3

VERSION = 1
# Frozen starting point. Apply migrations to fresh installations as well.
BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    uid INTEGER PRIMARY KEY, active INTEGER NOT NULL DEFAULT 1,
    stage TEXT NOT NULL DEFAULT '', signature TEXT NOT NULL, last_share INTEGER, last_active INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS stories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author INTEGER NOT NULL REFERENCES users ON DELETE CASCADE, body TEXT NOT NULL,
    created INTEGER NOT NULL, deadline INTEGER,
    state TEXT NOT NULL CHECK(state IN ('draft','open','closed')),
    quick_only INTEGER NOT NULL DEFAULT 0, mode TEXT NOT NULL, extra_at INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS single_draft ON stories(author) WHERE state='draft';
CREATE INDEX IF NOT EXISTS due ON stories(state,deadline);
CREATE TABLE IF NOT EXISTS invitations (
    sid INTEGER NOT NULL REFERENCES stories ON DELETE CASCADE,
    reader INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
    state TEXT NOT NULL DEFAULT 'waiting' CHECK(state IN ('waiting','answered','skipped')),
    signature TEXT NOT NULL, feedback TEXT, answered_at INTEGER, PRIMARY KEY(sid,reader));
CREATE INDEX IF NOT EXISTS waiting_by_user ON invitations(reader,state);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,
    sid INTEGER REFERENCES stories ON DELETE CASCADE, by_reader INTEGER, kind TEXT NOT NULL,
    method TEXT NOT NULL, body TEXT NOT NULL, due INTEGER NOT NULL, attempts INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS received (id INTEGER PRIMARY KEY, stamp INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, val INTEGER NOT NULL);
"""

_BASE_COLUMNS = {
    "users": "uid active stage signature last_share last_active",
    "stories": "id author body created deadline state quick_only mode extra_at",
    "invitations": "sid reader state signature feedback answered_at",
    "outbox": "id uid sid by_reader kind method body due attempts",
    "received": "id stamp",
    "meta": "name val",
}


def _check_version(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= VERSION:
        raise ValueError(f"Версия базы Грелки {version} не поддерживается. "
                         f"Этот код поддерживает версии 0–{VERSION}. Проверь версию приложения.")
    return version


def _upgrade_unversioned(db):
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    if not tables:
        # executescript would implicitly commit the migration.
        for sql in BASE_SCHEMA.split(";"):
            if sql.strip():
                db.execute(sql)
    elif tables != _BASE_COLUMNS.keys() or any(
            [row[1] for row in db.execute(f"PRAGMA table_info({name})")] != columns.split()
            for name, columns in _BASE_COLUMNS.items()):
        raise ValueError("Неизвестная схема SQLite. Нужна база Грелки из main или новый файл.")

    db.execute("CREATE INDEX IF NOT EXISTS queue_chat ON outbox(uid,id) WHERE kind<>'callback'")
    # Version 0 lost the only evidence of an answer when the reader erased
    # their profile. Do not re-broadcast those legacy stories on upgrade.
    db.execute("UPDATE stories SET extra_at=NULL WHERE extra_at IS NOT NULL")
    db.execute("PRAGMA user_version=1")


def connect(path):
    db = sqlite3.connect(path)
    try:
        db.row_factory = sqlite3.Row
        version = _check_version(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA journal_mode=WAL")
        if version < VERSION:
            with db:
                db.execute("BEGIN IMMEDIATE")
                # A concurrent process may have completed migration while we waited.
                if _check_version(db) == 0:
                    _upgrade_unversioned(db)
        return db
    except BaseException:
        db.close()
        raise

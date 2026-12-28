"""SQLite database: one file for all servers (guilds), created and upgraded automatically."""
import os
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone

from .config import DATA_DIR, CONFIG

DB_PATH = os.path.join(DATA_DIR, "bot.db")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")

SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id INTEGER PRIMARY KEY,
    state INTEGER,
    alliance_tag TEXT DEFAULT '',
    alliance_name TEXT DEFAULT '',
    admin_role_id INTEGER,
    code_channel_id INTEGER,
    reminder_channel_id INTEGER,
    log_channel_id INTEGER,
    ocr_channel_id INTEGER,
    event_role_id INTEGER,
    auto_redeem INTEGER DEFAULT 1,
    minister_positions TEXT DEFAULT 'Bau,Forschung,Training',
    minister_slot_minutes INTEGER DEFAULT 30,
    language TEXT DEFAULT 'de',
    member_role_id INTEGER,
    friend_role_id INTEGER,
    calendar_channel_id INTEGER,
    calendar_message_id INTEGER
);

CREATE TABLE IF NOT EXISTS user_settings (
    discord_id INTEGER PRIMARY KEY,
    timezone TEXT
);

CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    fid TEXT NOT NULL,
    name TEXT NOT NULL,
    state INTEGER,
    furnace TEXT DEFAULT '',
    power INTEGER DEFAULT 0,
    rank TEXT DEFAULT '',
    discord_id INTEGER,
    active INTEGER DEFAULT 1,
    note TEXT DEFAULT '',
    joined_at TEXT,
    updated_at TEXT,
    UNIQUE (guild_id, fid)
);

CREATE TABLE IF NOT EXISTS member_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER, fid TEXT, metric TEXT, old_value TEXT, new_value TEXT, at TEXT
);

CREATE TABLE IF NOT EXISTS power_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER, fid TEXT, name TEXT, power INTEGER, at TEXT
);

CREATE TABLE IF NOT EXISTS gift_codes (
    guild_id INTEGER, code TEXT, added_by INTEGER, added_at TEXT,
    status TEXT DEFAULT 'aktiv', last_run TEXT,
    PRIMARY KEY (guild_id, code)
);

CREATE TABLE IF NOT EXISTS code_redemptions (
    guild_id INTEGER, code TEXT, fid TEXT, status TEXT, at TEXT,
    PRIMARY KEY (guild_id, code, fid)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER, name TEXT, first_utc TEXT, repeat_hours INTEGER DEFAULT 0,
    alert_minutes TEXT DEFAULT '30,10,0', role_id INTEGER, channel_id INTEGER,
    note TEXT DEFAULT '', active INTEGER DEFAULT 1, created_by INTEGER,
    duration_minutes INTEGER DEFAULT 0, auto_poll INTEGER DEFAULT 0, bear_trap INTEGER DEFAULT 0
);

-- One row per event occurrence that the bot announced: poll, end message, bear screenshot window
CREATE TABLE IF NOT EXISTS event_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER, guild_id INTEGER, occurrence TEXT, channel_id INTEGER,
    poll_session_id INTEGER, poll_message_id INTEGER, ended INTEGER DEFAULT 0,
    bear_trap INTEGER DEFAULT 0, bear_until TEXT, hunt_id INTEGER,
    UNIQUE (event_id, occurrence)
);

CREATE TABLE IF NOT EXISTS event_alerts (
    event_id INTEGER, occurrence TEXT, minutes INTEGER,
    PRIMARY KEY (event_id, occurrence, minutes)
);

CREATE TABLE IF NOT EXISTS bear_hunts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER, day TEXT, trap INTEGER DEFAULT 1, total INTEGER DEFAULT 0,
    created_by INTEGER, created_at TEXT, note TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS bear_damage (
    hunt_id INTEGER, name TEXT, fid TEXT, damage INTEGER
);

CREATE TABLE IF NOT EXISTS attendance_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER, event_name TEXT, day TEXT, source TEXT,
    channel_id INTEGER, message_id INTEGER, created_by INTEGER, created_at TEXT, closed INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS attendance (
    session_id INTEGER, fid TEXT, name TEXT, discord_id INTEGER, status TEXT,
    PRIMARY KEY (session_id, fid)
);

CREATE TABLE IF NOT EXISTS rallies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER, target TEXT, leader_id INTEGER, leader_name TEXT, start_utc TEXT,
    note TEXT DEFAULT '', status TEXT DEFAULT 'geplant', result TEXT DEFAULT '',
    channel_id INTEGER, message_id INTEGER, created_by INTEGER, created_at TEXT, alerted INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS rally_joins (
    rally_id INTEGER, discord_id INTEGER, joined_at TEXT,
    PRIMARY KEY (rally_id, discord_id)
);

CREATE TABLE IF NOT EXISTS state_rankings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER, captured_at TEXT, position INTEGER, name TEXT, power INTEGER
);

CREATE TABLE IF NOT EXISTS minister_slots (
    guild_id INTEGER, day TEXT, position TEXT, slot TEXT, discord_id INTEGER, name TEXT,
    PRIMARY KEY (guild_id, day, position, slot)
);

CREATE INDEX IF NOT EXISTS ix_members_guild ON members (guild_id);
CREATE INDEX IF NOT EXISTS ix_power_guild ON power_snapshots (guild_id, at);
CREATE INDEX IF NOT EXISTS ix_bear_hunt ON bear_damage (hunt_id);
CREATE INDEX IF NOT EXISTS ix_rank_guild ON state_rankings (guild_id, captured_at);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect() -> sqlite3.Connection:
    os.makedirs(DATA_DIR, exist_ok=True)
    # check_same_thread=False: backups run in a helper thread (the bot itself uses one thread)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=OFF")
    return conn


_conn = None


def db() -> sqlite3.Connection:
    """Shared connection (the bot runs in one thread)."""
    global _conn
    if _conn is None:
        _conn = connect()
        _conn.executescript(SCHEMA)
        _migrate(_conn)
        _conn.commit()
    return _conn


# Columns added in later versions: (table, column, definition)
MIGRATIONS = [
    ("guild_settings", "language", "TEXT DEFAULT 'de'"),
    ("events", "duration_minutes", "INTEGER DEFAULT 0"),
    ("events", "auto_poll", "INTEGER DEFAULT 0"),
    ("events", "bear_trap", "INTEGER DEFAULT 0"),
    ("guild_settings", "member_role_id", "INTEGER"),
    ("guild_settings", "friend_role_id", "INTEGER"),
    ("guild_settings", "calendar_channel_id", "INTEGER"),
    ("guild_settings", "calendar_message_id", "INTEGER"),
    ("guild_settings", "auto_fetch", "INTEGER DEFAULT 1"),
]


def _migrate(conn: sqlite3.Connection) -> None:
    """Adds missing columns to databases from older versions (data stays)."""
    for table_name, column, definition in MIGRATIONS:
        columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table_name})")}
        if column not in columns:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column} {definition}")


def q(sql: str, *args) -> list:
    return db().execute(sql, args).fetchall()


def one(sql: str, *args):
    return db().execute(sql, args).fetchone()


def run(sql: str, *args) -> int:
    """Executes a change and returns the new row id."""
    cur = db().execute(sql, args)
    db().commit()
    return cur.lastrowid


def run_many(sql: str, rows) -> None:
    db().executemany(sql, rows)
    db().commit()


# ---------- Guild settings ----------

def settings(guild_id: int) -> sqlite3.Row:
    row = one("SELECT * FROM guild_settings WHERE guild_id = ?", guild_id)
    if row is None:
        run("INSERT INTO guild_settings (guild_id) VALUES (?)", guild_id)
        row = one("SELECT * FROM guild_settings WHERE guild_id = ?", guild_id)
    return row


def set_setting(guild_id: int, key: str, value) -> None:
    settings(guild_id)
    allowed = {"state", "alliance_tag", "alliance_name", "admin_role_id", "code_channel_id", "reminder_channel_id",
               "log_channel_id", "ocr_channel_id", "event_role_id", "auto_redeem", "minister_positions",
               "minister_slot_minutes", "language", "member_role_id", "friend_role_id", "calendar_channel_id",
               "calendar_message_id", "auto_fetch"}
    if key not in allowed:
        raise ValueError(key)
    run(f"UPDATE guild_settings SET {key} = ? WHERE guild_id = ?", value, guild_id)


# ---------- Backups ----------

def user_timezone(discord_id: int):
    row = one("SELECT timezone FROM user_settings WHERE discord_id = ?", discord_id)
    return row["timezone"] if row else None


def set_user_timezone(discord_id: int, name) -> None:
    run("INSERT OR REPLACE INTO user_settings (discord_id, timezone) VALUES (?, ?)", discord_id, name)


def backup() -> str:
    """Consistent copy of the database in data/backups, keeps the last N days."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    target = os.path.join(BACKUP_DIR, f"bot_{datetime.now().strftime('%Y-%m-%d_%H-%M')}.db")
    dest = sqlite3.connect(target)
    with dest:
        db().backup(dest)
    dest.close()
    keep = int(CONFIG.get("backup_keep_days", 14))
    limit = datetime.now() - timedelta(days=keep)
    for name in os.listdir(BACKUP_DIR):
        path = os.path.join(BACKUP_DIR, name)
        try:
            if datetime.fromtimestamp(os.path.getmtime(path)) < limit:
                os.remove(path)
        except OSError:
            pass
    return target


def restore(path: str) -> None:
    """Replaces the database by a backup file (the current state is saved first)."""
    global _conn
    backup()
    if _conn is not None:
        _conn.close()
        _conn = None
    shutil.copyfile(path, DB_PATH)
    for suffix in ("-wal", "-shm"):
        try:
            os.remove(DB_PATH + suffix)
        except OSError:
            pass
    db()

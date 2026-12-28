"""SQLite-Speicher von ServerPilot – alles liegt in DATA_DIR (data/), damit Backups und Updates es behalten.
von FGSeRaser – https://github.com/FGSeRaser"""
import json
import os
import sqlite3
import threading

DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "serverpilot.db")
_lock = threading.RLock()
_con = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (guild_id INTEGER PRIMARY KEY, data TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS xp (guild_id INTEGER, user_id INTEGER, xp INTEGER DEFAULT 0, msgs INTEGER DEFAULT 0,
                               last REAL DEFAULT 0, PRIMARY KEY (guild_id, user_id));
CREATE TABLE IF NOT EXISTS warns (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER,
                                  mod_id INTEGER, reason TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS backups (id TEXT PRIMARY KEY, owner_id INTEGER, guild_id INTEGER, guild_name TEXT,
                                    name TEXT, created REAL, size INTEGER);
CREATE TABLE IF NOT EXISTS giveaways (message_id INTEGER PRIMARY KEY, guild_id INTEGER, channel_id INTEGER,
                                      prize TEXT, winners INTEGER, ends REAL, host_id INTEGER, ended INTEGER DEFAULT 0,
                                      entrants TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS tickets (channel_id INTEGER PRIMARY KEY, guild_id INTEGER, user_id INTEGER, opened REAL,
                                    topic TEXT);
CREATE TABLE IF NOT EXISTS tempvoice (channel_id INTEGER PRIMARY KEY, guild_id INTEGER, owner_id INTEGER);
"""


def con() -> sqlite3.Connection:
    global _con
    with _lock:
        if _con is None:
            _con = sqlite3.connect(DB_PATH, check_same_thread=False)
            _con.row_factory = sqlite3.Row
            _con.executescript(SCHEMA)
            _con.commit()
        return _con


def run(sql: str, *args):
    with _lock:
        cur = con().execute(sql, args)
        con().commit()
        return cur.lastrowid


def one(sql: str, *args):
    with _lock:
        return con().execute(sql, args).fetchone()


def q(sql: str, *args):
    with _lock:
        return con().execute(sql, args).fetchall()


# ---------- Einstellungen pro Server (JSON) ----------

DEFAULTS = {
    "lang": None,                 # "de" / "en" – None = Serversprache
    "logs": {},                   # typ -> channel_id
    "status_channel": None, "status_message": None,
    "welcome": {"channel": None, "text": None, "leave_text": None, "dm": False, "card": True},
    "autoroles": [],
    "levels": {"on": True, "channel": None, "roles": {}, "stack": True, "no_xp_channels": []},
    "automod": {"invites": True, "links": False, "spam": True, "caps": False, "words": [], "ignore_roles": [],
                "action": "delete"},
    "tickets": {"category": None, "support_role": None, "log": None, "count": 0},
    "tempvoice": {"hub": None, "category": None},
    "mod_role": None,
}


def settings(guild_id: int) -> dict:
    row = one("SELECT data FROM settings WHERE guild_id = ?", guild_id)
    data = json.loads(row["data"]) if row else {}
    merged = json.loads(json.dumps(DEFAULTS))
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k].update(v)
        else:
            merged[k] = v
    return merged


def save(guild_id: int, data: dict) -> None:
    run("INSERT INTO settings (guild_id, data) VALUES (?, ?) ON CONFLICT(guild_id) DO UPDATE SET data = excluded.data",
        guild_id, json.dumps(data, ensure_ascii=False))


def update(guild_id: int, **changes) -> dict:
    s = settings(guild_id)
    for k, v in changes.items():
        s[k] = v
    save(guild_id, s)
    return s

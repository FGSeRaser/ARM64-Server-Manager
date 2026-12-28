"""
Server move: takes over everything from a deleted / old Discord server to a new one.

Every table that has a guild_id column is moved (members, power history, codes, events, bear stats, attendance,
minister plans, alliances, state info …). Discord IDs of channels, roles and messages from the old server
are useless on the new one, so they are cleared – /setup server creates fresh channels and roles afterwards.
A backup is made first. by FGSeRaser – https://github.com/FGSeRaser
"""
from . import db

# Settings that are worth keeping (everything else in guild_settings is a channel / role / message ID)
SETTINGS_KEEP = ("state", "alliance_tag", "alliance_name", "auto_redeem", "minister_positions",
                 "minister_slot_minutes", "language")
# Only Discord objects of the old server -> simply dropped
DROP_TABLES = {"server_layout", "guide_posts", "translate_channels", "minister_board"}
DISCORD_ID_SUFFIXES = ("channel_id", "role_id", "message_id", "_msg")


def _tables():
    conn = db.db()
    out = []
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"):
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({name})")]
        if "guild_id" in cols:
            out.append((name, cols))
    return out


def counts(guild_id: int) -> dict:
    c = {}
    for table, key in (("members", "members"), ("events", "events"), ("gift_codes", "codes"),
                       ("bear_hunts", "bears"), ("power_snapshots", "power")):
        try:
            c[key] = db.one(f"SELECT COUNT(*) AS n FROM {table} WHERE guild_id = ?", guild_id)["n"]
        except Exception:
            c[key] = 0
    return c


def candidates(current_guild_ids) -> list:
    """Old servers in the database that the bot is no longer on and that hold real data."""
    ids = set()
    for table, _ in _tables():
        if table in DROP_TABLES:
            continue
        for row in db.q(f"SELECT DISTINCT guild_id FROM {table}"):
            if row["guild_id"]:
                ids.add(int(row["guild_id"]))
    out = []
    for gid in ids - set(current_guild_ids):
        c = counts(gid)
        if not any(c.values()):
            continue
        s = db.one("SELECT * FROM guild_settings WHERE guild_id = ?", gid)
        out.append({"guild_id": gid, "tag": (s["alliance_tag"] if s else "") or "", "name": (s["alliance_name"] if s else "") or "",
                    "state": s["state"] if s else None, **c})
    out.sort(key=lambda x: (-x["members"], -x["events"]))
    return out


def target_is_fresh(guild_id: int) -> bool:
    return counts(guild_id)["members"] == 0


def move(old: int, new: int) -> dict:
    """Moves all data from old to new in one transaction. Returns rows moved per table."""
    if old == new:
        raise ValueError("same server")
    db.backup()
    db.settings(new)
    conn = db.db()
    moved = {}
    with conn:
        old_settings = conn.execute("SELECT * FROM guild_settings WHERE guild_id = ?", (old,)).fetchone()
        if old_settings is not None:
            keys = [k for k in SETTINGS_KEEP if k in old_settings.keys()]
            conn.execute(f"UPDATE guild_settings SET {', '.join(k + ' = ?' for k in keys)} WHERE guild_id = ?",
                         [old_settings[k] for k in keys] + [new])
            conn.execute("DELETE FROM guild_settings WHERE guild_id = ?", (old,))
        for table, cols in _tables():
            if table == "guild_settings":
                continue
            if table in DROP_TABLES:
                conn.execute(f"DELETE FROM {table} WHERE guild_id = ?", (old,))
                continue
            n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE guild_id = ?", (old,)).fetchone()[0]
            if not n:
                continue
            # the new server is fresh: whatever it already has in this table was created automatically
            conn.execute(f"DELETE FROM {table} WHERE guild_id = ?", (new,))
            conn.execute(f"UPDATE {table} SET guild_id = ? WHERE guild_id = ?", (new, old))
            stale = [c for c in cols if c != "guild_id" and c.endswith(DISCORD_ID_SUFFIXES)]
            if stale:
                conn.execute(f"UPDATE {table} SET {', '.join(c + ' = NULL' for c in stale)} WHERE guild_id = ?", (new,))
            moved[table] = n
    return moved


def reconnect(guild_id: int) -> None:
    """After /setup server built the new channels: point events and state messages at them."""
    s = db.settings(guild_id)
    db.run("UPDATE events SET channel_id = ? WHERE guild_id = ? AND channel_id IS NULL", s["reminder_channel_id"], guild_id)
    db.run("UPDATE events SET role_id = ? WHERE guild_id = ? AND role_id IS NULL", s["event_role_id"], guild_id)
    try:
        row = db.one("SELECT * FROM state_info WHERE guild_id = ?", guild_id)
        if row is not None and s["calendar_channel_id"]:
            db.run("UPDATE state_info SET channel_id = ? WHERE guild_id = ? AND channel_id IS NULL", s["calendar_channel_id"], guild_id)
    except Exception:
        pass

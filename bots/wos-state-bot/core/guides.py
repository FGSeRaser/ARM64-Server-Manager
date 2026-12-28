"""
Guides (bear trap line-ups, Crazy Joe, Foundry …) as text files in guides/*.md.
Leaders can upload their own version per server (/guide hochladen) – it is stored in data/guides/<server id>/.
:emoji_names: are turned into real emojis: the server's own emojis first (e.g. hero icons :jeronimo:),
then the bot's icons, then normal emojis; unknown names become bold text (**Jeronimo**).
"""
import os
import re

import discord

from . import db, emojis
from .config import BASE_DIR, DATA_DIR

GUIDE_DIR = os.path.join(BASE_DIR, "guides")

# key -> (emoji, German title, English title, German channel, English channel, words in event names that link to it)
GUIDES = {
    "bear_trap": ("🐻", "Bärenfalle – Aufstellung", "Bear Trap – line-ups", "🐻-bear-trap", "🐻-bear-trap", ("bär", "bear")),
    "crazy_joe": ("🧟", "Crazy Joe", "Crazy Joe", "🧟-crazy-joe", "🧟-crazy-joe", ("crazy joe", "joe")),
    "foundry": ("🏭", "Foundry Battle", "Foundry Battle", "🏭-foundry", "🏭-foundry", ("foundry",)),
    "canyon_clash": ("🏜️", "Canyon Clash", "Canyon Clash", "🏜️-canyon-clash", "🏜️-canyon-clash", ("canyon",)),
    "labyrinth": ("🧩", "Labyrinth", "Labyrinth", "🧩-labyrinth", "🧩-labyrinth", ("labyrinth",)),
    "svs": ("⚔️", "SvS – Punkte", "SvS – points", "⚔️-svs", "⚔️-svs", ("svs",)),
    "frostfire": ("🔥", "Frostfire-Mine", "Frostfire Mine", "🔥-frostfire-mine", "🔥-frostfire-mine", ("frostfire", "frost fire")),
    "f2p": ("❄️", "F2P-Guide", "F2P guide", "🛒-f2p-guide", "🛒-f2p-guide", ()),
}

# Standard emoji names used in the guides (bots must send the real character, Discord does not convert :names: for them)
UNICODE = {
    "bear": "🐻", "fire": "🔥", "pushpin": "📌", "zombie": "🧟", "house": "🏠", "heavy_check_mark": "✔️", "shield": "🛡️",
    "dagger": "🗡️", "x": "❌", "white_check_mark": "✅", "office": "🏢", "bow_and_arrow": "🏹", "rotating_light": "🚨",
    "arrows_counterclockwise": "🔄", "trophy": "🏆", "muscle": "💪", "factory": "🏭", "exclamation": "❗", "dart": "🎯",
    "hourglass_flowing_sand": "⏳", "first_place": "🥇", "second_place": "🥈", "third_place": "🥉", "crossed_swords": "⚔️",
    "rocket": "🚀", "arrow_right": "➡️", "stopwatch": "⏱️", "firecracker": "🧨", "heart": "❤️", "skull": "💀", "brain": "🧠",
    "one": "1️⃣", "two": "2️⃣", "three": "3️⃣", "four": "4️⃣", "five": "5️⃣", "desert": "🏜️", "european_castle": "🏰",
    "tokyo_tower": "🗼", "no_entry_sign": "🚫", "snowflake": "❄️", "stadium": "🏟️", "jigsaw": "🧩", "shopping_cart": "🛒",
    "volcano": "🌋", "feet": "🐾", "handshake": "🤝", "construction_site": "🏗️", "test_tube": "🧪", "gem": "💎",
    "fast_forward": "⏩", "sparkles": "✨", "books": "📚", "ferris_wheel": "🎡", "dna": "🧬", "blue_circle": "🔵",
    "purple_circle": "🟣", "yellow_circle": "🟡", "evergreen_tree": "🌲", "cut_of_meat": "🥩", "wood": "🪵", "rock": "🪨",
    "chains": "⛓️", "wolf": "🐺", "superhero": "🦸", "gear": "⚙️", "nut_and_bolt": "🔩", "military_medal": "🎖️", "boom": "💥",
    "pick": "⛏️", "moneybag": "💰", "round_pushpin": "📍", "smiling_imp": "😈", "banana": "🍌",
    "star": "⭐", "warning": "⚠️", "check": "✅", "zap": "⚡", "crown": "👑", "clock": "🕒", "calendar": "📅", "tada": "🎉",
}

HEROES = {"alonso", "bahiti", "blanchette", "bradley", "flint", "gregory", "gwen", "hector", "jeronimo", "ligeia", "lynn",
          "magnus", "mia", "molly", "natalia", "philly", "reina", "renee", "rufus", "sergey", "sonya", "wayne"}

SHORTCODE = re.compile(r":([a-z0-9_]{2,32}):", re.IGNORECASE)


def override_path(guild_id: int, key: str) -> str:
    return os.path.join(DATA_DIR, "guides", str(guild_id), f"{key}.md")


def load(guild_id: int, key: str) -> str:
    path = override_path(guild_id, key)
    if not os.path.exists(path):
        path = os.path.join(GUIDE_DIR, f"{key}.md")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def is_custom(guild_id: int, key: str) -> bool:
    return os.path.exists(override_path(guild_id, key))


def save_custom(guild_id: int, key: str, text: str) -> None:
    path = override_path(guild_id, key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.strip() + "\n")


def reset_custom(guild_id: int, key: str) -> None:
    try:
        os.remove(override_path(guild_id, key))
    except OSError:
        pass


def render(text: str, guild) -> str:
    """:names: -> server emoji / bot icon / unicode / **Name**."""
    server = {e.name.lower(): e for e in getattr(guild, "emojis", []) or []}

    def replace(match):
        name = match.group(1).lower()
        if name in server:                       # the server's own emoji (e.g. a hero picture you uploaded)
            return str(server[name])
        if name in UNICODE:
            return UNICODE[name]
        if name in HEROES:                       # heroes: only the name, never a picture
            return f"**{name.capitalize()}**"
        icon = emojis.text(name)                 # the bot's own icons (furnace, FC, ranks)
        if icon:
            return icon
        return f"**{match.group(1).capitalize()}**"
    return SHORTCODE.sub(replace, text)


def chunks(text: str, limit: int = 3900) -> list:
    """Splits at empty lines so a section is never cut in half."""
    parts, current = [], ""
    for block in text.split("\n\n"):
        if current and len(current) + len(block) + 2 > limit:
            parts.append(current)
            current = ""
        current = f"{current}\n\n{block}" if current else block
        while len(current) > limit:          # one huge block: hard cut
            parts.append(current[:limit])
            current = current[limit:]
    if current:
        parts.append(current)
    return parts


def embeds(guild, key: str, color=None) -> list:
    """The guide as embeds (one per part). The first line of the file is the title."""
    from .util import COLOR
    text = render(load(guild.id, key), guild)
    if not text:
        return []
    out = []
    for part in chunks(text):
        e = discord.Embed(description=part, color=color or COLOR)
        out.append(e)
    from .config import BOT_NAME, AUTHOR
    out[-1].set_footer(text=f"{BOT_NAME} · {AUTHOR} · github.com/{AUTHOR}")
    return out


# ---------- Where a guide is posted ----------

def _table():
    db.run("CREATE TABLE IF NOT EXISTS guide_posts (guild_id INTEGER, key TEXT, channel_id INTEGER, message_ids TEXT DEFAULT '', "
           "PRIMARY KEY (guild_id, key))")


def channel_of(guild_id: int, key: str):
    _table()
    row = db.one("SELECT channel_id FROM guide_posts WHERE guild_id = ? AND key = ?", guild_id, key)
    return row["channel_id"] if row else None


def set_channel(guild_id: int, key: str, channel_id: int) -> None:
    _table()
    db.run("INSERT INTO guide_posts (guild_id, key, channel_id) VALUES (?, ?, ?) "
           "ON CONFLICT(guild_id, key) DO UPDATE SET channel_id = excluded.channel_id", guild_id, key, channel_id)


async def post(guild, key: str, channel) -> int:
    """(Re)posts a guide: removes the bot's old guide messages there, then posts the current text."""
    _table()
    row = db.one("SELECT * FROM guide_posts WHERE guild_id = ? AND key = ?", guild.id, key)
    if row and row["message_ids"] and row["channel_id"] == channel.id:
        for mid in row["message_ids"].split(","):
            try:
                await channel.get_partial_message(int(mid)).delete()
            except (discord.HTTPException, ValueError):
                pass
    ids = []
    for e in embeds(guild, key):
        msg = await channel.send(embed=e)
        ids.append(str(msg.id))
    db.run("INSERT INTO guide_posts (guild_id, key, channel_id, message_ids) VALUES (?, ?, ?, ?) "
           "ON CONFLICT(guild_id, key) DO UPDATE SET channel_id = excluded.channel_id, message_ids = excluded.message_ids",
           guild.id, key, channel.id, ",".join(ids))
    return len(ids)


def for_event(name: str):
    """Which guide belongs to an event name ('Bärenfalle 1' -> bear_trap)."""
    n = (name or "").lower()
    for key, (*_, words) in GUIDES.items():
        if any(w in n for w in words):
            return key
    return None

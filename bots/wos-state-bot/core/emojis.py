"""
The bot's own icons (assets/icons/*.png) as Discord application emojis.
Application emojis belong to the bot, not to the server: they use none of the server's emoji slots
and work on every server the bot is on. Changed PNG files are uploaded again at the next start.
"""
import hashlib
import logging
import os

import discord

from . import db
from .config import BASE_DIR, DATA_DIR
from .util import normalize_furnace

ICON_DIR = os.path.join(BASE_DIR, "assets", "icons")
CUSTOM_DIR = os.path.join(DATA_DIR, "icons")      # imported pictures (/emojis importieren) – win over assets, kept on updates
EXTS = (".png", ".gif", ".webp", ".jpg", ".jpeg")
PREFIX = "wos_"           # emoji names on Discord: wos_fc5, wos_f30, wos_r4 …
EMOJIS: dict = {}         # icon name -> discord.Emoji

log_ = logging.getLogger("emojis")

# Furnace choices shown in the menus: (stored value, icon name, label)
FURNACES = [("<25", "flow", "< 25")] + [(str(lv), f"f{lv}", str(lv)) for lv in range(25, 31)] + \
           [(f"FC{lv}", f"fc{lv}", f"FC{lv}") for lv in range(1, 11)]
RANKS = [(f"R{r}", f"r{r}") for r in (5, 4, 3, 2, 1)]


def _hash(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()[:16]


async def sync(bot: discord.Client) -> None:
    """Uploads missing or changed icons. Errors only cost the icons (texts still work)."""
    files = icon_files()
    if not files:
        return
    db.run("CREATE TABLE IF NOT EXISTS emoji_cache (name TEXT PRIMARY KEY, hash TEXT, emoji_id INTEGER)")
    try:
        existing = {e.name: e for e in await bot.fetch_application_emojis()}
    except (discord.HTTPException, AttributeError) as error:
        log_.warning("Emojis konnten nicht geladen werden: %s", error)
        return
    # old hero placeholder emojis the bot uploaded earlier -> delete (heroes now show their name only)
    for hero in _heroes():
        emoji = existing.get(PREFIX + hero)
        if emoji is not None and hero not in files:
            try:
                await emoji.delete()
                db.run("DELETE FROM emoji_cache WHERE name = ?", hero)
                EMOJIS.pop(hero, None)
                log_.info("Platzhalter entfernt: %s", hero)
            except discord.HTTPException:
                pass
    for name, path in sorted(files.items()):
        digest = _hash(path)
        cached = db.one("SELECT * FROM emoji_cache WHERE name = ?", name)
        emoji = existing.get(PREFIX + name)
        try:
            if emoji is not None and cached and cached["hash"] != digest:
                await emoji.delete()          # the picture was replaced -> upload the new one
                emoji = None
            if emoji is None:
                with open(path, "rb") as f:
                    emoji = await bot.create_application_emoji(name=PREFIX + name, image=f.read())
                log_.info("Icon hochgeladen: %s", name)
            db.run("INSERT OR REPLACE INTO emoji_cache (name, hash, emoji_id) VALUES (?, ?, ?)", name, digest, emoji.id)
            EMOJIS[name] = emoji
        except discord.HTTPException as error:
            log_.warning("Icon %s: %s", name, error)


def _heroes() -> set:
    from .guides import HEROES
    return HEROES


def icon_files() -> dict:
    """name -> file path. Imported pictures in data/icons replace the bot's own ones with the same name.
    Heroes have no pictures – they show their name only."""
    files = {}
    heroes = _heroes()
    for folder in (ICON_DIR, CUSTOM_DIR):
        if not os.path.isdir(folder):
            continue
        for file in os.listdir(folder):
            stem, ext = os.path.splitext(file)
            if ext.lower() not in EXTS:
                continue
            if stem.lower() in heroes:             # heroes have no pictures any more (also not imported ones)
                continue
            files[stem.lower()] = os.path.join(folder, file)
    return files


def is_custom(name: str) -> bool:
    """True if a picture with this name was imported (data/icons)."""
    if not os.path.isdir(CUSTOM_DIR):
        return False
    return any(os.path.splitext(f)[0].lower() == name and os.path.splitext(f)[1].lower() in EXTS for f in os.listdir(CUSTOM_DIR))


def get(name: str):
    """The emoji object for a select option or button (None = no icon)."""
    return EMOJIS.get(name)


def text(name: str, fallback: str = "") -> str:
    """The emoji inside a message text, e.g. '<:wos_fc5:123>'."""
    e = EMOJIS.get(name)
    return str(e) if e else fallback


def furnace_icon(value: str) -> str:
    """Icon name for a stored furnace value ('FC5' -> 'fc5', '30' -> 'f30', '22' -> 'flow')."""
    v = normalize_furnace(value or "")
    if v.startswith("FC"):
        return "fc" + v[2:].split("-")[0]
    if v.isdigit():
        return f"f{v}" if 25 <= int(v) <= 30 else "flow"
    return "flow" if v else ""


def furnace_text(value: str) -> str:
    """'FC5' with its icon in front (for embeds)."""
    if not value:
        return "—"
    icon = text(furnace_icon(value))
    return f"{icon} {value}".strip()

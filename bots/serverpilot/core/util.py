"""Gemeinsame Helfer: Sprache, Embeds, Rechte. von FGSeRaser – https://github.com/FGSeRaser"""
import time

import discord

from core import db

NAME = "ServerPilot"
VERSION = "1.0.0"
AUTHOR = "FGSeRaser"
GITHUB = "https://github.com/FGSeRaser"
FOOTER = f"{NAME} · von {AUTHOR} · github.com/{AUTHOR}"

BLUE, GREEN, RED, ORANGE, GREY, PURPLE = 0x3B82F6, 0x22C55E, 0xEF4444, 0xF59E0B, 0x6B7280, 0x8B5CF6
STARTED = time.time()


def lang(guild: discord.Guild | None) -> str:
    if guild is None:
        return "en"
    s = db.settings(guild.id)
    if s.get("lang") in ("de", "en"):
        return s["lang"]
    return "de" if str(guild.preferred_locale).startswith("de") else "en"


def T(guild, de: str, en: str) -> str:
    return de if lang(guild) == "de" else en


def embed(title: str = None, text: str = None, color: int = BLUE, **kw) -> discord.Embed:
    e = discord.Embed(title=title, description=text, color=color, **kw)
    e.set_footer(text=FOOTER)
    return e


def is_mod(member: discord.abc.User) -> bool:
    if not isinstance(member, discord.Member):
        return False
    p = member.guild_permissions
    if p.administrator or p.manage_guild or p.moderate_members:
        return True
    role = db.settings(member.guild.id).get("mod_role")
    return bool(role and any(r.id == role for r in member.roles))


def fmt_user(u: discord.abc.User) -> str:
    return f"{u.mention} (`{u}` · `{u.id}`)"


def ts(t: float | None = None, style: str = "f") -> str:
    return f"<t:{int(t or time.time())}:{style}>"


def parse_duration(text: str) -> int | None:
    """'10m', '2h', '1d', '1h30m', '90' (Minuten) -> Sekunden"""
    import re
    text = (text or "").strip().lower().replace(" ", "")
    if text.isdigit():
        return int(text) * 60
    parts = re.findall(r"(\d+)([smhdw])", text)
    if not parts or "".join(a + b for a, b in parts) != text:
        return None
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
    return sum(int(a) * mult[b] for a, b in parts)

"""Helpers: numbers like 1.2M, times, permissions, embeds, name matching."""
import difflib
import re
import unicodedata
from datetime import datetime, timedelta, timezone

import discord

from . import db
from .config import CONFIG, AUTHOR, GITHUB, BOT_NAME
from .i18n import T, UserError, current

# All times are typed in game time (UTC) – the time the game itself shows.
# Discord shows every time in each reader's own time zone, so nobody has to convert anything.
GAME_TZ = timezone.utc


# Colors in the style of the game (ice blue)
COLOR = discord.Color.from_rgb(102, 192, 244)
GOOD = discord.Color.from_rgb(92, 184, 96)
WARN = discord.Color.from_rgb(238, 182, 64)
BAD = discord.Color.from_rgb(229, 83, 75)


# ---------- Numbers ----------

_SUFFIX = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000, "g": 1_000_000_000, "t": 1_000_000_000_000}


def parse_number(text: str):
    """'12,345,678' / '12.345.678' / '1.2M' / '850K' / '3,4 Mio' -> int, or None."""
    if text is None:
        return None
    t = str(text).strip().lower().replace(" ", "").replace("mio", "m").replace("mrd", "b")
    m = re.fullmatch(r"([0-9][0-9.,']*)([kmbgt]?)", t)
    if not m:
        return None
    digits, suffix = m.group(1), m.group(2)
    if suffix:
        # "1.2" / "1,2" is a decimal number in front of a suffix
        value = float(digits.replace("'", "").replace(",", "."))
        return int(round(value * _SUFFIX[suffix]))
    cleaned = re.sub(r"[.,']", "", digits)
    return int(cleaned) if cleaned else None


def fmt_num(value) -> str:
    """1234567 -> '1.234.567' (German) or '1,234,567' (English)."""
    if value is None:
        return "–"
    text = f"{int(value):,}"
    return text.replace(",", ".") if current() == "de" else text


def fmt_short(value) -> str:
    """1234567 -> '1,23 Mio' (German) or '1.23M' (English)."""
    if value is None:
        return "–"
    v = float(value)
    if current() == "de":
        for limit, label in ((1e12, "Bio"), (1e9, "Mrd"), (1e6, "Mio"), (1e3, "Tsd")):
            if abs(v) >= limit:
                return f"{v / limit:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " " + label
    else:
        for limit, label in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
            if abs(v) >= limit:
                return f"{v / limit:,.2f}{label}"
    return fmt_num(v)


def fmt_delta(value) -> str:
    if value is None or value == 0:
        return "±0"
    return ("+" if value > 0 else "−") + fmt_short(abs(value))


# ---------- Furnace levels ----------

def normalize_furnace(text: str) -> str:
    """'30' / 'FC5' / 'fc 5' / 'FC5-2' -> canonical text."""
    t = (text or "").strip().upper().replace(" ", "")
    if not t:
        return ""
    m = re.fullmatch(r"(?:FC|F)(\d{1,2})(?:[-.](\d))?", t)
    if m:
        return f"FC{m.group(1)}" + (f"-{m.group(2)}" if m.group(2) else "")
    if t.isdigit():
        return t
    return t[:10]


def furnace_sort_key(text: str) -> float:
    """Sortable value: 30 < FC1 < FC1-2 < FC10."""
    t = normalize_furnace(text)
    if t.startswith("FC"):
        main, _, sub = t[2:].partition("-")
        try:
            return 100 + int(main) + (int(sub) / 10 if sub else 0)
        except ValueError:
            return 0
    try:
        return float(t)
    except ValueError:
        return 0


# ---------- Times ----------

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


_TIME_HELP = ("Zeit nicht erkannt. Spielzeit (UTC) eingeben, z. B. 20:30 · morgen 20:30 · 26.10.2026 20:30 · in 15",
              "Time not recognised. Type game time (UTC), e.g. 20:30 · tomorrow 20:30 · 2026-10-26 20:30 · in 15")
_DAY_HELP = ("Datum nicht erkannt. Beispiele: heute · morgen · 26.10.2026 · 2026-10-26",
             "Date not recognised. Examples: today · tomorrow · 2026-10-26 · 26.10.2026")
_DAY_WORDS = {"heute": 0, "today": 0, "morgen": 1, "tomorrow": 1, "übermorgen": 2, "gestern": -1, "yesterday": -1}


def parse_local_datetime(text: str, tz=None) -> datetime:
    """
    '20:30', 'morgen 20:30' / 'tomorrow 20:30', '26.10.2026 20:30', '2026-10-26 20:30',
    'in 15' / '+15' (minutes), 'in 2h'. A trailing 'UTC' means game time.
    Times are in the given time zone (the user's own one). Returns an aware UTC datetime.
    """
    t = (text or "").strip().lower()
    tz = tz or GAME_TZ
    if t.endswith("utc"):
        t, tz = t[:-3].strip(), timezone.utc
    now = datetime.now(tz)
    m = re.fullmatch(r"(?:in|\+)\s*(\d{1,4})\s*(m|min|mins|minuten|minutes|h|std|stunden|hours?)?", t)
    if m:
        amount = int(m.group(1))
        hours = (m.group(2) or "").startswith(("h", "s"))
        return (now + (timedelta(hours=amount) if hours else timedelta(minutes=amount))).astimezone(timezone.utc)
    m = re.fullmatch(r"([a-zäöü]+)\s*,?\s*(\d{1,2})[:.](\d{2})", t)
    if m and m.group(1) in _DAY_WORDS:
        day = now + timedelta(days=_DAY_WORDS[m.group(1)])
        return day.replace(hour=int(m.group(2)), minute=int(m.group(3)), second=0, microsecond=0).astimezone(timezone.utc)
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{2,4})?\s*,?\s*(\d{1,2})[:.](\d{2})", t)
    if m:
        day, month, year, hour, minute = m.groups()
        year = int(year) if year else now.year
        if year < 100:
            year += 2000
        try:
            dt = datetime(year, int(month), int(day), int(hour), int(minute), tzinfo=tz)
        except ValueError:
            raise UserError(*_TIME_HELP)
        return dt.astimezone(timezone.utc)
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})[ t](\d{1,2}):(\d{2})", t)
    if m:
        y, mo, d, h, mi = map(int, m.groups())
        try:
            return datetime(y, mo, d, h, mi, tzinfo=tz).astimezone(timezone.utc)
        except ValueError:
            raise UserError(*_TIME_HELP)
    m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", t)
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        dt = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        if dt < now - timedelta(minutes=1):
            dt += timedelta(days=1)
        return dt.astimezone(timezone.utc)
    raise UserError(*_TIME_HELP)


def parse_day(text: str, tz=None):
    """'heute' / 'today' / 'morgen' / '26.10.2026' / '26.10.' / '2026-10-26' -> date."""
    t = (text or "").strip().lower()
    today = datetime.now(tz or GAME_TZ).date()
    if t == "":
        return today
    if t in _DAY_WORDS:
        return today + timedelta(days=_DAY_WORDS[t])
    try:
        m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{2,4})?", t)
        if m:
            year = int(m.group(3)) if m.group(3) else today.year
            if year < 100:
                year += 2000
            return datetime(year, int(m.group(2)), int(m.group(1))).date()
        m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
        if m:
            return datetime(*map(int, m.groups())).date()
    except ValueError:
        pass
    raise UserError(*_DAY_HELP)


def ts(dt: datetime, style: str = "f") -> str:
    """Discord timestamp: shows the time in every reader's own time zone."""
    return f"<t:{int(dt.timestamp())}:{style}>"


def parse_duration(text) -> int:
    """'30' / '90m' / '2h' / '3d' / '3 Tage' / '1 week' -> minutes (0 = no duration)."""
    t = str(text or "").strip().lower().replace(" ", "")
    if not t:
        return 0
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)(m|min|minuten|minutes|h|std|stunden|hours?|d|t|tag|tage|days?|w|woche|wochen|weeks?)?", t)
    if not m:
        raise UserError("Dauer nicht erkannt. Beispiele: 30 (Minuten) · 2h · 3d · 3 Tage",
                        "Duration not recognised. Examples: 30 (minutes) · 2h · 3d · 3 days")
    value = float(m.group(1).replace(",", "."))
    unit = (m.group(2) or "m")[0]
    factor = {"m": 1, "h": 60, "s": 60, "d": 1440, "t": 1440, "w": 10080}[unit]
    return min(int(value * factor), 60 * 24 * 60)


def duration_text(minutes: int) -> str:
    if not minutes:
        return ""
    if minutes % 1440 == 0:
        d = minutes // 1440
        return T(f"{d} Tag" + ("e" if d != 1 else ""), f"{d} day" + ("s" if d != 1 else ""))
    if minutes % 60 == 0:
        return T(f"{minutes // 60} Std.", f"{minutes // 60} h")
    return T(f"{minutes} Min.", f"{minutes} min")


def when_text(dt: datetime, style: str = "t") -> str:
    """'20:30 UTC game time · 21:30 your time' – Discord fills in the reader's own time."""
    game = dt.astimezone(GAME_TZ).strftime("%H:%M")
    if style == "f":
        game = dt.astimezone(GAME_TZ).strftime("%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M")
    if current() == "both":
        return f"**{game} UTC** · 🕒 {ts(dt, style)}"
    return T(f"**{game} UTC** Spielzeit · {ts(dt, style)} deine Zeit", f"**{game} UTC** game time · {ts(dt, style)} your time")


def day_text(day) -> str:
    return day.strftime("%d.%m.%Y") if current() in ("de", "both") else day.strftime("%Y-%m-%d")


def short_day(day) -> str:
    """Short date for chart labels: 26.10. / 10-26"""
    return day.strftime("%d.%m.") if current() == "de" else day.strftime("%m-%d")


# ---------- Permissions ----------

def is_admin(member: discord.abc.User, guild_id: int) -> bool:
    """Server admins, 'Manage server' or the configured leader role (R4/R5)."""
    if not isinstance(member, discord.Member):
        return False
    perms = member.guild_permissions
    if perms.administrator or perms.manage_guild:
        return True
    role_id = db.settings(guild_id)["admin_role_id"]
    return bool(role_id) and any(r.id == role_id for r in member.roles)


async def require_admin(interaction: discord.Interaction) -> bool:
    if interaction.guild is None:
        await interaction.response.send_message(T("Nur auf einem Server möglich.", "Only possible on a server."), ephemeral=True)
        return False
    if is_admin(interaction.user, interaction.guild.id):
        return True
    await interaction.response.send_message(T(
        "⛔ Das dürfen nur Leiter (Admin, „Server verwalten“ oder die Leiter-Rolle aus `/setup`).",
        "⛔ Leaders only (admin, \"Manage Server\" or the leader role from `/setup`)."), ephemeral=True)
    return False


async def deny(interaction: discord.Interaction, de: str, en: str) -> None:
    """Short private answer (error, missing rights …)."""
    text = T(de, en)
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True)
    else:
        await interaction.response.send_message(text, ephemeral=True)


# ---------- Embeds ----------

def embed(title: str, description: str = "", color: discord.Color = COLOR) -> discord.Embed:
    e = discord.Embed(title=title, description=description, color=color)
    e.set_footer(text=f"{BOT_NAME} · {T('von', 'by')} {AUTHOR} · github.com/{AUTHOR}")
    return e


def github_view() -> discord.ui.View:
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label=f"{AUTHOR} {T('auf', 'on')} GitHub", url=GITHUB))
    return view


def table(rows, widths, aligns=None) -> str:
    """Monospace table in a code block (Discord shows it aligned)."""
    aligns = aligns or ["<"] * len(widths)
    lines = []
    for row in rows:
        cells = []
        for value, width, align in zip(row, widths, aligns):
            text = str(value)
            if len(text) > width:
                text = text[: width - 1] + "…"
            cells.append(f"{text:{align}{width}}")
        lines.append(" ".join(cells).rstrip())
    return "```\n" + "\n".join(lines) + "\n```"


def chunks(lines, limit: int = 3900):
    """Splits lines into blocks that fit into an embed description."""
    block, size = [], 0
    for line in lines:
        if size + len(line) + 1 > limit and block:
            yield "\n".join(block)
            block, size = [], 0
        block.append(line)
        size += len(line) + 1
    if block:
        yield "\n".join(block)


# ---------- Names ----------

def clean_name(name: str) -> str:
    """Comparable form: no alliance tag [ABC], no accents, lower case, no spaces/symbols."""
    n = re.sub(r"^\s*[\[(【].{1,6}?[\])】]\s*", "", name or "")
    n = unicodedata.normalize("NFKD", n)
    n = "".join(c for c in n if not unicodedata.combining(c))
    return re.sub(r"[^0-9a-zа-яё぀-ヿ一-鿿가-힯]", "", n.lower())


def match_member(name: str, members, cutoff: float = 0.74):
    """Best member for an OCR name (tolerates typical OCR errors), or None."""
    key = clean_name(name)
    if not key:
        return None
    by_key = {}
    for m in members:
        by_key.setdefault(clean_name(m["name"]), m)
    if key in by_key:
        return by_key[key]
    best = difflib.get_close_matches(key, list(by_key), n=1, cutoff=cutoff)
    return by_key[best[0]] if best else None


def guild_members(guild_id: int, active_only: bool = True):
    sql = "SELECT * FROM members WHERE guild_id = ?" + (" AND active = 1" if active_only else "")
    return db.q(sql + " ORDER BY name COLLATE NOCASE", guild_id)


async def log(bot: discord.Client, guild_id: int, de: str, en: str = None) -> None:
    """Short note in the log channel (if one is set), in the server language."""
    from .i18n import pick, guild_lang
    channel_id = db.settings(guild_id)["log_channel_id"]
    channel = bot.get_channel(channel_id) if channel_id else None
    if channel is not None:
        try:
            await channel.send(pick(guild_lang(guild_id), de, en or de)[:1900], allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

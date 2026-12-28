"""
SvS: next date at a glance and the results archive – screenshot of the score, win or loss, kept on Discord.

- /svs naechstes     → next battle day, preparation start, countdown, our record
- /svs ergebnis      → screenshot (+ optional points / opponent); the bot reads the points from the picture,
                        asks which number is ours, then posts the result with the picture in #🏆-svs-results
- /svs verlauf       → all results, wins / losses
- Day after a battle day the leaders get a reminder if no result was saved yet.
- #📣-next-svs: Sunday after a battle (after the reset) = the next SvS is posted and pinned (countdown updates daily),
  Sunday before = plan of the week, Mon–Fri at 00:00 UTC = the text of that preparation day
  (change with /svs tagtext), Saturday = battle day.
by FGSeRaser – https://github.com/FGSeRaser
"""
import io
import logging
from datetime import date, timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

from core import db
from core.i18n import T, use_guild, use_user
from core.util import embed, require_admin, parse_day, day_text, fmt_num, parse_number, log, GOOD, WARN, BAD


def utc_today() -> date:
    """Spieltag = UTC-Datum (Reset 00:00 UTC), nicht die Uhrzeit des Handys."""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).date()

log_ = logging.getLogger("svs")


def _table() -> None:
    db.run("CREATE TABLE IF NOT EXISTS svs_results (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, battle_day TEXT, "
           "opponent_state INTEGER, our_points INTEGER, their_points INTEGER, result TEXT, note TEXT DEFAULT '', "
           "image_url TEXT DEFAULT '', channel_id INTEGER, message_id INTEGER, created_by INTEGER, created_at TEXT)")
    db.run("CREATE TABLE IF NOT EXISTS svs_reminded (guild_id INTEGER, battle_day TEXT, PRIMARY KEY (guild_id, battle_day))")
    db.run("CREATE TABLE IF NOT EXISTS svs_daytext (guild_id INTEGER, day INTEGER, text TEXT, PRIMARY KEY (guild_id, day))")
    db.run("CREATE TABLE IF NOT EXISTS svs_pin (guild_id INTEGER PRIMARY KEY, channel_id INTEGER, message_id INTEGER, day TEXT)")
    db.run("CREATE TABLE IF NOT EXISTS auto_event_times (guild_id INTEGER, key TEXT, time TEXT, PRIMARY KEY (guild_id, key))")
    db.run("CREATE TABLE IF NOT EXISTS auto_daily_msg (guild_id INTEGER PRIMARY KEY, day TEXT, channel_id INTEGER, message_id INTEGER, ping TEXT)")
    db.run("CREATE TABLE IF NOT EXISTS auto_event_dates (guild_id INTEGER, day TEXT, key TEXT, time TEXT, PRIMARY KEY (guild_id, day, key))")
    db.run("CREATE TABLE IF NOT EXISTS auto_event_sent (guild_id INTEGER, day TEXT, key TEXT, PRIMARY KEY (guild_id, day, key))")
    db.run("CREATE TABLE IF NOT EXISTS auto_events (guild_id INTEGER PRIMARY KEY, active INTEGER DEFAULT 1, channel_id INTEGER, last_day TEXT)")
    db.run("CREATE TABLE IF NOT EXISTS svs_posted (guild_id INTEGER, battle_day TEXT, key TEXT, PRIMARY KEY (guild_id, battle_day, key))")


# Texts for the preparation days (Mon–Fri) – leaders change them with /svs tagtext
DEFAULT_DAYS = {
    1: """DAY 1 – CITY CONSTRUCTION

🔥 Use 1 Fire Crystal (building) → 2,000 pts
🔥 Use 1 Fire Crystal Shard (research) → 1,000 pts
💎 Use 1 Refined Fire Crystal → 30,000 pts
⏱️ Use 1 min Speedups → 30 pts
🧿 Raise Chief Charm max score by 1 → 70 pts""",
    2: """DAY 2 – BASIC SKILLS UP

💎 Use 1 Refined Fire Crystal (building) → 30,000 pts
🎡 Spin the Lucky Wheel 1x → 8,000 pts
📜 Use 1 Expert Sigil (not Common) → 6,000 pts
🦸 Use 1 Mythic Hero Shard → 3,040 pts
🔬 Best day for research speedups and Fire Crystal Shards""",
    3: """DAY 3 – BEAST SLAY

🐻 Rally 1 Polar Terror → 30,000 pts
🐾 Use 1 Advanced Wild Mark (pet refinement) → 15,000 pts
🗡️ Defeat 1 Beast Lv. 26–30 → 12,000 pts
🗡️ Defeat 1 Beast Lv. 21–25 → 11,250 pts
⚡ Save chief stamina for today""",
    4: """DAY 4 – HERO DEVELOPMENT

⚒️ Use 1 Mithril → 144,000 pts
🧩 Use 1 Hero Exclusive Gear Widget → 8,000 pts
🧿 Use 1 Charm Guide / Charm Design → 2,800 pts
💠 Use 1 Hero Gear Essence Stone → 4,000 pts
🪖 Train 1 Lv. 11 troop → 75 pts""",
    5: """DAY 5 – POWER BOOST

⚒️ Use 1 Mithril → 144,000 pts
💎 Use 1 Refined Fire Crystal (building) → 30,000 pts
🐾 Use 1 Advanced Wild Mark (pet refinement) → 15,000 pts
🧩 Use 1 Hero Exclusive Gear Widget → 8,000 pts
🛡️ Chief Gear upgrades and everything left over""",
}


def day_text_of(guild_id: int, day: int) -> str:
    row = db.one("SELECT text FROM svs_daytext WHERE guild_id = ? AND day = ?", guild_id, day)
    if row and row["text"].strip():
        return row["text"].strip()
    return DEFAULT_DAYS.get(day, "")


def next_svs_channel(guild: discord.Guild):
    from core.server_blueprint import layout_get
    ch = guild.get_channel(layout_get(guild.id, "ch:next_svs") or 0)
    if ch is None:
        ch = guild.get_channel(db.settings(guild.id)["reminder_channel_id"] or 0)
    return ch


def day_embed(guild_id: int, day: int, on: date) -> discord.Embed:
    text = day_text_of(guild_id, day)
    lines = text.splitlines()
    title = lines[0].strip() if lines else f"DAY {day}"
    body = "\n".join(lines[1:]).strip() if len(lines) > 1 else ""
    if not text:
        title = T(f"Tag {day}", f"Day {day}")
        body = T("*Für diesen Tag ist noch kein Text hinterlegt – Leitung: `/svs tagtext tag:" + str(day) + "`*",
                 "*No text for this day yet – leaders: `/svs tagtext tag:" + str(day) + "`*")
    e = embed(f"⚔️ {title}", body[:4000], WARN)
    e.set_author(name=T(f"SvS-Vorbereitung · Tag {day} von 5 · {day_text(on)}", f"SvS preparation · day {day} of 5 · {day_text(on)}"))
    return e


def battle_days(guild_id: int):
    """(next battle day, last battle day, estimated?) or None if the state schedule is not set up."""
    from cogs.staat import info_row, svs_termine
    row = info_row(guild_id)
    if row is None or not row["open_date"]:
        return None
    upcoming, estimated = svs_termine(row, date.fromisoformat(row["open_date"]), 2)
    interval = int(row["svs_interval"] or 28)
    nxt = upcoming[0]
    today = utc_today()
    last = nxt if nxt <= today else nxt - timedelta(days=interval)
    return nxt, last, estimated


def record(guild_id: int) -> dict:
    rows = db.q("SELECT result FROM svs_results WHERE guild_id = ?", guild_id)
    return {"win": sum(r["result"] == "win" for r in rows), "lose": sum(r["result"] == "lose" for r in rows),
            "draw": sum(r["result"] == "draw" for r in rows)}


def record_text(guild_id: int) -> str:
    r = record(guild_id)
    total = r["win"] + r["lose"] + r["draw"]
    if not total:
        return T("Noch keine Ergebnisse gespeichert.", "No results saved yet.")
    rate = round(100 * r["win"] / total)
    return T(f"🏆 **{r['win']} Siege** · 💀 **{r['lose']} Niederlagen**" + (f" · 🤝 {r['draw']}" if r["draw"] else "") + f" · {rate} % gewonnen",
             f"🏆 **{r['win']} wins** · 💀 **{r['lose']} losses**" + (f" · 🤝 {r['draw']}" if r["draw"] else "") + f" · {rate} % won")


def result_label(result: str) -> str:
    return {"win": T("🏆 SIEG", "🏆 WIN"), "lose": T("💀 NIEDERLAGE", "💀 LOSS"), "draw": T("🤝 UNENTSCHIEDEN", "🤝 DRAW")}.get(result, "?")


def result_embed(row) -> discord.Embed:
    color = {"win": GOOD, "lose": BAD}.get(row["result"], WARN)
    d = date.fromisoformat(row["battle_day"])
    opp = T(f"gegen Staat {row['opponent_state']}", f"vs state {row['opponent_state']}") if row["opponent_state"] else ""
    e = embed(f"{result_label(row['result'])} {opp}".strip(), T(f"SvS-Kampftag {day_text(d)}", f"SvS battle day {day_text(d)}"), color)
    if row["our_points"] is not None:
        e.add_field(name=T("Unsere Punkte", "Our points"), value=f"**{fmt_num(row['our_points'])}**")
    if row["their_points"] is not None:
        e.add_field(name=T("Gegner", "Opponent"), value=f"**{fmt_num(row['their_points'])}**")
    if row["our_points"] is not None and row["their_points"] is not None:
        diff = row["our_points"] - row["their_points"]
        e.add_field(name=T("Abstand", "Difference"), value=("+" if diff >= 0 else "") + fmt_num(diff))
    if row["note"]:
        e.add_field(name=T("Notiz", "Note"), value=row["note"][:1000], inline=False)
    e.set_footer(text=f"#{row['id']} · " + T("eingetragen von", "entered by") + f" {row['created_by']}")
    return e


def results_channel(guild: discord.Guild):
    from core.server_blueprint import layout_get
    ch = guild.get_channel(layout_get(guild.id, "ch:svs_results") or 0)
    if ch is None:
        ch = guild.get_channel(db.settings(guild.id)["calendar_channel_id"] or 0)
    return ch


# ---------- Event cycle: veteran states share a 4-week rotation anchored on SvS ----------
# Offsets in days from the Monday of the SvS week (M0). Sources: wostools.net, wosguru.com, gamingroute.com (12/2026).
CYCLE = [
    # (key, German, English, first day offset, last day offset)
    ("am", "Allianz-Mobilisierung", "Alliance Mobilization", -7, -2),
    ("canyon", "Canyon Clash", "Canyon Clash", -2, -2),
    ("joe", "Crazy Joe", "Crazy Joe", 1, 1),
    ("joe", "Crazy Joe", "Crazy Joe", 3, 3),
    ("showdown", "Allianz-Showdown", "Alliance Showdown", 7, 12),
    ("koi", "King of Icefield", "King of Icefield", 14, 20),
    ("joe", "Crazy Joe", "Crazy Joe", 15, 15),
    ("joe", "Crazy Joe", "Crazy Joe", 17, 17),
]
ICONS = {"am": "🤝", "canyon": "🏜️", "joe": "🧟", "showdown": "⚔️", "koi": "👑", "foundry": "🏭"}
TIMED = {"joe": "Crazy Joe", "canyon": "Canyon Clash", "foundry": "Foundry Battle"}   # events with a start time
LEGIONS = {"canyon", "foundry"}                                # two legions, each with its own time


def slots(key: str, stored) -> list:
    """Stored time -> [(label, 'HH:MM')]. Legion events store 'L1|L2' (either may be empty)."""
    if not stored:
        return []
    if key not in LEGIONS:
        return [("", stored.split("|")[0])] if stored.split("|")[0] else []
    parts = (stored.split("|") + [""])[:2]
    return [(f"Legion {i + 1}", t) for i, t in enumerate(parts) if t]


def parse_event_day(text: str):
    """'3.1' · '03.01' · '03.01.' · '03.01.27' · '03/01' · '2027-01-03' · 'morgen' -> next such date (never in the past)."""
    import re
    t = (text or "").strip().lower().rstrip(".")
    today = utc_today()
    words = {"heute": 0, "today": 0, "morgen": 1, "tomorrow": 1}
    if t in words:
        return today + timedelta(days=words[t])
    try:
        m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
        if m:
            return date(*map(int, m.groups()))
        m = re.fullmatch(r"(\d{1,2})\s*[./,-]\s*(\d{1,2})(?:\s*[./,-]\s*(\d{2,4}))?", t)
        if m:
            d, mo = int(m.group(1)), int(m.group(2))
            if m.group(3):
                y = int(m.group(3))
                return date(y + 2000 if y < 100 else y, mo, d)
            out = date(today.year, mo, d)
            return out if out >= today - timedelta(days=1) else date(today.year + 1, mo, d)
    except ValueError:
        return None
    return None


def remember_daily(guild_id: int, day: date, msg, ping: str) -> None:
    db.run("INSERT OR REPLACE INTO auto_daily_msg (guild_id, day, channel_id, message_id, ping) VALUES (?, ?, ?, ?, ?)",
           guild_id, day.isoformat(), msg.channel.id, msg.id, ping)


async def refresh_daily(guild: discord.Guild) -> bool:
    """Times changed -> edit today's daily message in place."""
    row = db.one("SELECT * FROM auto_daily_msg WHERE guild_id = ?", guild.id)
    if not row or row["day"] != utc_today().isoformat():
        return False
    channel = guild.get_channel(row["channel_id"])
    if channel is None:
        return False
    try:
        msg = await channel.fetch_message(row["message_id"])
        await msg.edit(content=((row["ping"] or "") + daily_message(guild.id, utc_today()))[:2000])
        return True
    except discord.HTTPException:
        return False


def foundry_anchor(guild_id: int):
    row = db.one("SELECT time FROM auto_event_times WHERE guild_id = ? AND key = 'foundry_day'", guild_id)
    try:
        return date.fromisoformat(row["time"]) if row else None
    except ValueError:
        return None


def events_on(guild_id: int, day: date) -> list:
    """[(German, English, 'Tag x/y' info)] for one day, from the SvS rotation. [] if the schedule is unknown."""
    days = battle_days(guild_id)
    if not days:
        return foundry_on(guild_id, day)
    out = []
    for battle in (days[0] - timedelta(days=28), days[0], days[0] + timedelta(days=28)):
        m0 = battle - timedelta(days=5)
        for key, de, en, a, b in CYCLE:
            start, end = m0 + timedelta(days=a), m0 + timedelta(days=b)
            if start <= day <= end:
                n, total = (day - start).days + 1, (end - start).days + 1
                out.append((de, en, (n, total) if total > 1 else None, key))
    return out + foundry_on(guild_id, day)


def foundry_on(guild_id: int, day: date) -> list:
    """Foundry Battle runs every 14 days – from the date the leaders entered once."""
    anchor = foundry_anchor(guild_id)
    if anchor and (day - anchor).days % 14 == 0:
        return [("Foundry Battle", "Foundry Battle", None, "foundry")]
    return []


def events_line(guild_id: int, day: date) -> str:
    parts = []
    for de, en, nt, _ in events_on(guild_id, day):
        extra = T(f" (Tag {nt[0]}/{nt[1]})", f" (day {nt[0]}/{nt[1]})") if nt else ""
        parts.append(f"**{T(de, en)}**{extra}")
    return " · ".join(parts)


def event_time(guild_id: int, key: str, day: date = None):
    """Time for that date (answered the day before) – otherwise the fixed time – otherwise None. 'skip' = no time."""
    if day is not None:
        row = db.one("SELECT time FROM auto_event_dates WHERE guild_id = ? AND day = ? AND key = ?", guild_id, day.isoformat(), key)
        if row:
            return None if row["time"] == "skip" else row["time"]
    row = db.one("SELECT time FROM auto_event_times WHERE guild_id = ? AND key = ?", guild_id, key)
    return row["time"] if row else None


def parse_time(text: str):
    """'14' · '14:00' · '14.00' · '14 utc' · '9:30' -> '14:00' or None"""
    import re
    m = re.fullmatch(r"\s*(\d{1,2})(?:\s*[:.,h]\s*(\d{2}))?\s*(?:uhr|utc|h)?\s*", (text or "").lower())
    if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
        return None
    return f"{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}"


def configured_today(guild_id: int, day: date) -> list:
    """Events made with /event (bear trap, foundry …) that start today: [(datetime, name)]."""
    from datetime import datetime, timezone
    from core.util import from_iso
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    out = []
    for row in db.q("SELECT * FROM events WHERE guild_id = ? AND active = 1", guild_id):
        first = from_iso(row["first_utc"])
        period = row["repeat_hours"]
        if not period:
            if start <= first < end:
                out.append((first, row["name"]))
            continue
        span = timedelta(hours=period)
        k = max(0, -(-(start - first) // span)) if first < start else 0
        t = first + span * k
        while t < end:
            if t >= start:
                out.append((t, row["name"]))
            t += span
    return sorted(out)


def daily_message(guild_id: int, day: date) -> str:
    """The readable English post for #📋-daily-tasks (plain text, so the notification shows it)."""
    from datetime import datetime, timezone
    lines = [f"📋 **Daily Tasks – {day.strftime('%a, %d %b %Y')} (UTC)**", "",
             "🔄 **00:00 UTC** – Daily reset: Daily Missions, Intel, Arena, Shop"]
    timed = []
    try:
        from cogs.events import PRESETS
        english = {v["de"]: v["en"] for v in PRESETS.values()}
    except Exception:
        english = {}
    english.update({"Tagesreset": "Daily reset", "Bärenfalle": "Bear Trap"})
    seen = set()
    for when, name in configured_today(guild_id, day):
        if " / " in name:                       # "Tagesreset / Daily reset" -> English half
            name = name.split(" / ", 1)[1].strip()
        name = english.get(name, name.replace("Bärenfalle", "Bear Trap"))
        if "reset" in name.lower() and when.strftime("%H:%M") == "00:00":
            continue                            # already the first line
        if (when, name) in seen:
            continue
        seen.add((when, name))
        icon = "🐻" if "bear" in name.lower() else "⏰"
        timed.append((when, f"{icon} **{when.strftime('%H:%M')} UTC** – {name} (<t:{int(when.timestamp())}:t> your time)"))
    allday = []
    for de, en, nt, key in events_on(guild_id, day):
        icon = ICONS.get(key, "📅")
        times = slots(key, event_time(guild_id, key, day)) if key in TIMED else []
        for label, t in times:
            h, m = map(int, t.split(":"))
            when = datetime(day.year, day.month, day.day, h, m, tzinfo=timezone.utc)
            name = f"{en} – {label}" if label else en
            timed.append((when, f"{icon} **{t} UTC** – {name} (<t:{int(when.timestamp())}:t> your time)"))
        if not times:
            extra = f" (day {nt[0]}/{nt[1]})" if nt else ""
            skipped = db.one("SELECT 1 FROM auto_event_dates WHERE guild_id = ? AND day = ? AND key = ? AND time = 'skip'",
                             guild_id, day.isoformat(), key)
            if key in TIMED and not skipped:
                legions = " (Legion 1 + 2)" if key in LEGIONS else ""
                allday.append(f"{icon} **Time TBA** – {en}{legions}{extra} – leaders will post the time here")
            else:
                allday.append(f"{icon} **All day** – {en}{extra}")
    days = battle_days(guild_id)
    if days:
        prep = days[0] - timedelta(days=5)
        d = (day - prep).days + 1
        if 1 <= d <= 5:
            text = day_text_of(guild_id, d)
            name = text.splitlines()[0].strip() if text else f"Day {d}"
            allday.append(f"⚔️ **SvS prep day {d}/5** – {name} (see #📣-next-svs)")
        elif day == days[0]:
            allday.append("🔥 **SvS BATTLE DAY** – everybody online!")
    lines += [t for _, t in sorted(timed)] + allday
    if len(lines) == 3:
        lines.append("✅ No special events today – just the dailies.")
    lines += ["", "You get a reminder 10 minutes before every timed event."]
    return "\n".join(lines)


class DayTextModal(discord.ui.Modal):
    def __init__(self, guild_id: int, day: int):
        super().__init__(title=T(f"SvS Tag {day} – Text", f"SvS day {day} – text"))
        self.guild_id, self.day = guild_id, day
        self.text = discord.ui.TextInput(label=T("Erste Zeile = Überschrift, z. B. DAY 1 – CITY CONSTRUCTION",
                                                 "First line = title, e.g. DAY 1 – CITY CONSTRUCTION")[:45],
                                         style=discord.TextStyle.paragraph, max_length=3900,
                                         default=day_text_of(guild_id, day) or None, required=True)
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        db.run("INSERT OR REPLACE INTO svs_daytext (guild_id, day, text) VALUES (?, ?, ?)", self.guild_id, self.day, self.text.value)
        use_user(interaction)
        await interaction.response.send_message(T(f"✅ Text für Tag {self.day} gespeichert. Vorschau:", f"✅ Text for day {self.day} saved. Preview:"),
                                                embed=day_embed(self.guild_id, self.day, utc_today()), ephemeral=True)


class PickOursView(discord.ui.View):
    """OCR found two big numbers – which one is ours?"""

    def __init__(self, cog, data: dict, a: int, b: int):
        super().__init__(timeout=900)
        self.cog, self.data = cog, data
        for label, ours, theirs in ((f"{fmt_num(a)} = {T('wir', 'us')}", a, b), (f"{fmt_num(b)} = {T('wir', 'us')}", b, a)):
            button = discord.ui.Button(label=label[:80], style=discord.ButtonStyle.primary)
            button.callback = self._make(ours, theirs)
            self.add_item(button)
        none = discord.ui.Button(label=T("Ohne Punkte speichern", "Save without points"), style=discord.ButtonStyle.secondary)
        none.callback = self._make(None, None)
        self.add_item(none)

    def _make(self, ours, theirs):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id != self.data["user_id"]:
                await interaction.response.send_message(T("Nur wer das Ergebnis eingibt.", "Only the person entering the result."), ephemeral=True)
                return
            self.stop()
            self.data["ours"], self.data["theirs"] = ours, theirs
            await interaction.response.edit_message(content=T("💾 Speichere …", "💾 Saving …"), view=None)
            await self.cog.save(interaction, self.data)
        return callback


async def today_changed(interaction: discord.Interaction, key: str) -> None:
    """A fixed time was set: if the event is today, update the daily message and post a short note."""
    today = utc_today()
    if key not in [k for *_, k in events_on(interaction.guild.id, today)]:
        return
    if db.one("SELECT 1 FROM auto_event_dates WHERE guild_id = ? AND day = ? AND key = ?", interaction.guild.id, today.isoformat(), key):
        db.run("DELETE FROM auto_event_dates WHERE guild_id = ? AND day = ? AND key = ?", interaction.guild.id, today.isoformat(), key)
    cog = interaction.client.get_cog("Svs")
    if cog is not None:
        await cog.apply_time(interaction.guild, key, today, event_time(interaction.guild.id, key), False, store=False)


class TimeModal(discord.ui.Modal):
    def __init__(self, key: str, day: str, always: bool, guild_id: int = 0):
        super().__init__(title=f"{TIMED.get(key, key)} – UTC"[:45])
        self.key, self.day, self.always = key, day, always
        fixed = day == "fixed"
        current = slots(key, event_time(guild_id, key)) if fixed and guild_id else []
        cur = {label or "x": t for label, t in current}
        if key in LEGIONS:
            self.t1 = discord.ui.TextInput(label="Legion 1 – UTC",
                                           max_length=8, placeholder="14 / 14:00 / 14.00", default=cur.get("Legion 1"), required=False)
            self.t2 = discord.ui.TextInput(label="Legion 2 – UTC",
                                           max_length=8, placeholder=T("19:00 – leer = keine Legion 2", "19:00 – empty = no Legion 2")[:100], default=cur.get("Legion 2"), required=False)
            self.add_item(self.t1)
            self.add_item(self.t2)
        else:
            self.t1 = discord.ui.TextInput(label=T("Uhrzeit (UTC)", "Time (UTC)")[:45],
                                           max_length=8, placeholder="14 / 14:00 / 14.00", default=cur.get("x"), required=not fixed)
            self.t2 = None
            self.add_item(self.t1)
        self.anchor = None
        if fixed and key == "foundry":
            a = foundry_anchor(guild_id) if guild_id else None
            self.anchor = discord.ui.TextInput(label=T("Nächster Foundry-Tag", "Next Foundry day")[:45],
                                               max_length=10, placeholder="03.01.", default=a.strftime("%d.%m.%Y") if a else None,
                                               required=a is None)
            self.add_item(self.anchor)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        gid = interaction.guild.id
        name = TIMED[self.key]
        raw = [self.t1.value.strip()] + ([self.t2.value.strip()] if self.t2 else [])
        if self.anchor is not None and self.anchor.value.strip():
            d = parse_event_day(self.anchor.value)
            if d is None:
                await interaction.response.send_message(T("Datum nicht erkannt – z. B. 03.01.", "Date not recognised – e.g. 03.01."), ephemeral=True)
                return
            db.run("INSERT OR REPLACE INTO auto_event_times (guild_id, key, time) VALUES (?, 'foundry_day', ?)", gid, d.isoformat())
        if self.day == "fixed" and all(v in ("", "-", "0", "x", "weg", "none") for v in raw):
            db.run("DELETE FROM auto_event_times WHERE guild_id = ? AND key = ?", gid, self.key)
            await interaction.response.send_message(T(f"🗑️ Keine feste Zeit mehr für {name} – der Bot fragt einen Tag vorher nach.",
                                                      f"🗑️ No fixed time for {name} any more – the bot asks one day before."), ephemeral=True)
            return
        parsed = []
        for v in raw:
            if v in ("", "-"):
                parsed.append("")
                continue
            t = parse_time(v)
            if t is None:
                await interaction.response.send_message(T(f"„{v}“ nicht erkannt – z. B. 14, 14:00 oder 14.00.",
                                                          f"\"{v}\" not recognised – e.g. 14, 14:00 or 14.00."), ephemeral=True)
                return
            parsed.append(t)
        if not any(parsed):
            await interaction.response.send_message(T("Bitte mindestens eine Uhrzeit eintragen.", "Please enter at least one time."), ephemeral=True)
            return
        stored = "|".join(parsed) if self.key in LEGIONS else parsed[0]
        shown = ", ".join(f"{label + ' ' if label else ''}**{t} UTC**" for label, t in slots(self.key, stored))
        if self.day == "fixed":
            db.run("INSERT OR REPLACE INTO auto_event_times (guild_id, key, time) VALUES (?, ?, ?)", gid, self.key, stored)
            extra = ""
            if self.key == "foundry":
                a = foundry_anchor(gid)
                extra = T(f"\nNächste Foundry: {day_text(a)} – danach alle 14 Tage.", f"\nNext Foundry: {day_text(a)} – then every 14 days.") if a else ""
            await interaction.response.send_message(T(f"📌 {name} ab jetzt immer: {shown}", f"📌 {name} from now on always: {shown}") + extra,
                                                    ephemeral=True)
            await today_changed(interaction, self.key)
            return
        day = date.fromisoformat(self.day)
        await interaction.response.send_message(
            T(f"✅ {name} am {day_text(day)}: {shown}" + (" – und ab jetzt immer so." if self.always else ""),
              f"✅ {name} on {day_text(day)}: {shown}" + (" – and from now on always like this." if self.always else "")))
        await interaction.client.get_cog("Svs").apply_time(interaction.guild, self.key, day, stored, self.always)
        try:
            await interaction.message.edit(view=None)
        except Exception:
            pass


class TimeButton(discord.ui.DynamicItem[discord.ui.Button], template=r"aet:(?P<action>once|always|skip):(?P<key>[a-z]+):(?P<day>[0-9-]+|fixed)"):
    LABELS = {"once": ("🕒", "Uhrzeit eintragen", "Enter time", discord.ButtonStyle.success),
              "always": ("📌", "Immer diese Uhrzeit", "Always this time", discord.ButtonStyle.primary),
              "skip": ("➖", "Ohne feste Zeit", "No fixed time", discord.ButtonStyle.secondary)}

    def __init__(self, action: str, key: str, day: str):
        emoji, de, en, style = self.LABELS[action]
        super().__init__(discord.ui.Button(label=T(de, en), emoji=emoji, style=style, custom_id=f"aet:{action}:{key}:{day}"))
        self.action, self.key, self.day = action, key, day

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], match["key"], match["day"])

    async def callback(self, interaction: discord.Interaction):
        from core.util import is_admin
        use_user(interaction)
        if not is_admin(interaction.user, interaction.guild.id):
            await interaction.response.send_message(T("⛔ Nur für die Leitung.", "⛔ Leaders only."), ephemeral=True)
            return
        if self.action == "skip":
            await interaction.response.send_message(T(f"➖ {TIMED[self.key]} ohne feste Uhrzeit – steht als „All day“ in der Tagesnachricht.",
                                                      f"➖ {TIMED[self.key]} without a fixed time – shown as \"All day\" in the daily message."))
            await interaction.client.get_cog("Svs").apply_time(interaction.guild, self.key, date.fromisoformat(self.day), None, False)
            try:
                await interaction.message.edit(view=None)
            except Exception:
                pass
            return
        await interaction.response.send_modal(TimeModal(self.key, self.day, self.action == "always", interaction.guild.id))


class EventTimesView(discord.ui.View):
    """Leader panel: fixed times for Crazy Joe / Canyon Clash."""

    def __init__(self, guild_id: int):
        super().__init__(timeout=600)
        for key, name in TIMED.items():
            shown = " / ".join(f"{'L' + label[-1] + ' ' if label else ''}{t}" for label, t in slots(key, event_time(guild_id, key)))
            if key == "foundry" and foundry_anchor(guild_id) is None:
                shown = T("Datum fehlt", "date missing")
            button = discord.ui.Button(label=f"{name}: {shown + ' UTC' if shown and ':' in shown else shown or T('keine feste Zeit', 'no fixed time')}"[:80],
                                       emoji="🕒", style=discord.ButtonStyle.primary)
            button.callback = self._make(key)
            self.add_item(button)

    def _make(self, key):
        async def callback(interaction: discord.Interaction):
            await interaction.response.send_modal(TimeModal(key, "fixed", True, interaction.guild.id))
        return callback


class Svs(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        _table()

    async def cog_load(self):
        self.bot.add_dynamic_items(TimeButton)
        self.reminder.start()
        self.day_posts.start()
        self.event_posts.start()

    async def cog_unload(self):
        self.reminder.cancel()
        self.day_posts.cancel()
        self.event_posts.cancel()

    group = app_commands.Group(name="svs", description="SvS: nächster Termin und Ergebnisse mit Screenshot", guild_only=True)

    @group.command(name="naechstes", description="Wann ist das nächste SvS? Mit Countdown und unserer Bilanz")
    async def next_(self, interaction: discord.Interaction):
        gid = interaction.guild.id
        days = battle_days(gid)
        if days is None:
            await interaction.response.send_message(T("Der Staats-Zeitplan ist noch nicht eingerichtet: `/zeitplan einrichten`.",
                                                      "The state schedule is not set up yet: `/zeitplan einrichten`."), ephemeral=True)
            return
        nxt, last, estimated = days
        today = utc_today()
        prep = nxt - timedelta(days=5)
        n = (nxt - today).days
        e = embed(T("⚔️ Nächstes SvS", "⚔️ Next SvS"),
                  T(f"**Kampftag:** Samstag, {day_text(nxt)} – " + ("**heute!**" if n == 0 else f"in **{n} Tagen**"),
                    f"**Battle day:** Saturday, {day_text(nxt)} – " + ("**today!**" if n == 0 else f"in **{n} days**")), WARN)
        e.add_field(name=T("Vorbereitung", "Preparation"),
                    value=T(f"Montag {day_text(prep)} – Freitag {day_text(nxt - timedelta(days=1))}\n"
                            f"Mo Bau · Di Forschung · Do Truppen", f"Monday {day_text(prep)} – Friday {day_text(nxt - timedelta(days=1))}\n"
                            f"Mon construction · Tue research · Thu troops"), inline=False)
        e.add_field(name=T("Unsere Bilanz", "Our record"), value=record_text(gid), inline=False)
        last_row = db.one("SELECT * FROM svs_results WHERE guild_id = ? ORDER BY battle_day DESC, id DESC LIMIT 1", gid)
        if last_row:
            opp = T(f" gegen Staat {last_row['opponent_state']}", f" vs state {last_row['opponent_state']}") if last_row["opponent_state"] else ""
            e.add_field(name=T("Letztes SvS", "Last SvS"),
                        value=f"{result_label(last_row['result'])}{opp} · {day_text(date.fromisoformat(last_row['battle_day']))}", inline=False)
        if estimated:
            e.set_footer(text=T("Termin geschätzt – genauer mit /zeitplan einrichten svs_kampftag:…",
                                "Date estimated – set it exactly with /zeitplan einrichten svs_kampftag:…"))
        await interaction.response.send_message(embed=e)

    @group.command(name="ergebnis", description="SvS-Ergebnis speichern: Screenshot vom Punktestand, Sieg oder Niederlage (Leiter)")
    @app_commands.describe(screenshot="Screenshot vom Punktestand", gegner="Staatsnummer des Gegners, z. B. 1902",
                           unsere_punkte="Unsere Punkte (leer = aus dem Screenshot lesen)", gegner_punkte="Punkte des Gegners",
                           ergebnis="Leer = aus den Punkten berechnen", kampftag="Datum des Kampftags (leer = letzter Samstag)",
                           notiz="Kurze Notiz, z. B. Burg gehalten")
    @app_commands.choices(ergebnis=[app_commands.Choice(name="Sieg", value="win"), app_commands.Choice(name="Niederlage", value="lose"),
                                    app_commands.Choice(name="Unentschieden", value="draw")])
    async def result(self, interaction: discord.Interaction, screenshot: discord.Attachment = None,
                     gegner: app_commands.Range[int, 1, 99999] = None, unsere_punkte: str = "", gegner_punkte: str = "",
                     ergebnis: app_commands.Choice[str] = None, kampftag: str = "", notiz: str = ""):
        if not await require_admin(interaction):
            return
        gid = interaction.guild.id
        if kampftag:
            day = parse_day(kampftag)
        else:
            days = battle_days(gid)
            day = days[1] if days else utc_today() - timedelta(days=(utc_today().weekday() - 5) % 7)
        if screenshot is not None and not (screenshot.content_type or "").startswith("image"):
            await interaction.response.send_message(T("Bitte ein Bild anhängen.", "Please attach an image."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        image = await screenshot.read() if screenshot else None
        data = {"user_id": interaction.user.id, "user_name": interaction.user.display_name, "day": day.isoformat(),
                "opponent": gegner, "note": notiz[:300], "image": image,
                "filename": screenshot.filename if screenshot else None,
                "ours": parse_number(unsere_punkte) if unsere_punkte else None,
                "theirs": parse_number(gegner_punkte) if gegner_punkte else None,
                "result": ergebnis.value if ergebnis else None}
        if data["ours"] is None and data["theirs"] is None and image:
            numbers = await self._read_points(image)
            if len(numbers) >= 2:
                a, b = numbers[0], numbers[1]
                await interaction.followup.send(T(f"Im Screenshot erkannt: **{fmt_num(a)}** und **{fmt_num(b)}**. Welche Zahl sind wir?",
                                                  f"Found in the screenshot: **{fmt_num(a)}** and **{fmt_num(b)}**. Which number is us?"),
                                                view=PickOursView(self, data, a, b), ephemeral=True)
                return
        await self.save(interaction, data)

    async def _read_points(self, image: bytes) -> list:
        """The two biggest numbers in the picture (SvS scores are by far the biggest)."""
        from core import ocr
        if not ocr.available():
            return []
        try:
            text = await ocr.read_image(image)
        except Exception:
            return []
        values = []
        for m in ocr.NUMBER.finditer(text):
            v = parse_number(m.group(1))
            if v and v >= 1000 and v not in values:
                values.append(int(v))
        return sorted(values, reverse=True)[:2]

    async def save(self, interaction: discord.Interaction, data: dict) -> None:
        gid = interaction.guild.id
        ours, theirs, result = data["ours"], data["theirs"], data["result"]
        if result is None:
            if ours is not None and theirs is not None:
                result = "win" if ours > theirs else "lose" if ours < theirs else "draw"
            else:
                use_user(interaction)
                await interaction.followup.send(T("Ohne Punkte brauche ich das Ergebnis: nochmal mit `ergebnis:Sieg` oder `ergebnis:Niederlage`.",
                                                  "Without points I need the result: again with `ergebnis:` win or loss."), ephemeral=True)
                return
        new_id = db.run("INSERT INTO svs_results (guild_id, battle_day, opponent_state, our_points, their_points, result, note, created_by, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", gid, data["day"], data["opponent"],
                        int(ours) if ours is not None else None, int(theirs) if theirs is not None else None,
                        result, data["note"], data["user_name"], db.now_iso())
        row = db.one("SELECT * FROM svs_results WHERE id = ?", new_id)
        channel = results_channel(interaction.guild)
        link = ""
        if channel is not None:
            use_guild(gid)
            e = result_embed(row)
            e.add_field(name=T("Bilanz", "Record"), value=record_text(gid), inline=False)
            kwargs = {}
            if data["image"]:
                name = "svs_" + data["day"] + "." + (data["filename"] or "png").rsplit(".", 1)[-1].lower()
                kwargs["file"] = discord.File(io.BytesIO(data["image"]), filename=name)
                e.set_image(url=f"attachment://{name}")
            try:
                msg = await channel.send(embed=e, **kwargs)
                image_url = msg.embeds[0].image.url if msg.embeds and msg.embeds[0].image else ""
                db.run("UPDATE svs_results SET channel_id = ?, message_id = ?, image_url = ? WHERE id = ?",
                       channel.id, msg.id, image_url or "", new_id)
                link = msg.jump_url
            except discord.HTTPException:
                log_.warning("SvS-Ergebnis konnte nicht gepostet werden")
        use_user(interaction)
        await interaction.followup.send(T(f"✅ Gespeichert: {result_label(result)}" + (f" – {link}" if link else ""),
                                          f"✅ Saved: {result_label(result)}" + (f" – {link}" if link else "")), ephemeral=True)
        await log(self.bot, gid, f"⚔️ SvS-Ergebnis {data['day']} gespeichert von {data['user_name']}",
                  f"⚔️ SvS result {data['day']} saved by {data['user_name']}")

    @group.command(name="verlauf", description="Alle SvS-Ergebnisse mit Siegen und Niederlagen")
    async def history(self, interaction: discord.Interaction):
        gid = interaction.guild.id
        rows = db.q("SELECT * FROM svs_results WHERE guild_id = ? ORDER BY battle_day DESC, id DESC LIMIT 20", gid)
        if not rows:
            await interaction.response.send_message(T("Noch keine SvS-Ergebnisse. Leiter: `/svs ergebnis` mit Screenshot.",
                                                      "No SvS results yet. Leaders: `/svs ergebnis` with a screenshot."), ephemeral=True)
            return
        lines = []
        for r in rows:
            d = day_text(date.fromisoformat(r["battle_day"]))
            opp = f" · {T('Staat', 'state')} {r['opponent_state']}" if r["opponent_state"] else ""
            pts = f" · {fmt_num(r['our_points'])} : {fmt_num(r['their_points'])}" if r["our_points"] is not None and r["their_points"] is not None else ""
            pic = f" · [📸]({r['image_url']})" if r["image_url"] else (
                f" · [↗](https://discord.com/channels/{gid}/{r['channel_id']}/{r['message_id']})" if r["message_id"] else "")
            lines.append(f"`#{r['id']}` {result_label(r['result'])} · {d}{opp}{pts}{pic}")
        e = embed(T("⚔️ SvS-Verlauf", "⚔️ SvS history"), record_text(gid) + "\n\n" + "\n".join(lines))
        await interaction.response.send_message(embed=e)

    @group.command(name="loeschen", description="Ein SvS-Ergebnis löschen (Leiter)")
    @app_commands.describe(nummer="Die Nummer aus /svs verlauf, z. B. 3")
    async def delete(self, interaction: discord.Interaction, nummer: int):
        if not await require_admin(interaction):
            return
        row = db.one("SELECT * FROM svs_results WHERE id = ? AND guild_id = ?", nummer, interaction.guild.id)
        if row is None:
            await interaction.response.send_message(T("Nicht gefunden.", "Not found."), ephemeral=True)
            return
        db.run("DELETE FROM svs_results WHERE id = ?", nummer)
        if row["channel_id"] and row["message_id"]:
            try:
                msg = await self.bot.get_channel(row["channel_id"]).fetch_message(row["message_id"])
                await msg.delete()
            except Exception:
                pass
        await interaction.response.send_message(T(f"🗑️ Ergebnis #{nummer} gelöscht.", f"🗑️ Result #{nummer} deleted."), ephemeral=True)


    # ---------- #📣-next-svs: one post per preparation day ----------

    @group.command(name="tagtext", description="Text für einen SvS-Vorbereitungstag ändern (Leiter)")
    @app_commands.describe(tag="Tag 1–5 (Mo–Fr)")
    async def set_day_text(self, interaction: discord.Interaction, tag: app_commands.Range[int, 1, 5]):
        if not await require_admin(interaction):
            return
        await interaction.response.send_modal(DayTextModal(interaction.guild.id, tag))

    @group.command(name="tag", description="Text eines SvS-Vorbereitungstags anzeigen")
    @app_commands.describe(tag="Tag 1–5 (Mo–Fr), leer = heute")
    async def show_day(self, interaction: discord.Interaction, tag: app_commands.Range[int, 1, 5] = None):
        gid = interaction.guild.id
        days = battle_days(gid)
        prep = (days[0] - timedelta(days=5)) if days else utc_today()
        if tag is None:
            tag = (utc_today() - prep).days + 1
            if not 1 <= tag <= 5:
                tag = 1
        await interaction.response.send_message(embed=day_embed(gid, tag, prep + timedelta(days=tag - 1)), ephemeral=True)

    @group.command(name="vorbereitung", description="Alle 5 Vorbereitungstage jetzt in #📣-next-svs posten (Leiter)")
    async def post_all(self, interaction: discord.Interaction):
        if not await require_admin(interaction):
            return
        channel = next_svs_channel(interaction.guild)
        if channel is None:
            await interaction.response.send_message(T("Kein Kanal – `/setup server` legt #📣-next-svs an.",
                                                      "No channel – `/setup server` creates #📣-next-svs."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        gid = interaction.guild.id
        days = battle_days(gid)
        prep = (days[0] - timedelta(days=5)) if days else utc_today()
        use_guild(gid)
        await channel.send(embed=self.overview_embed(gid))
        for d in range(1, 6):
            await channel.send(embed=day_embed(gid, d, prep + timedelta(days=d - 1)))
        use_user(interaction)
        await interaction.followup.send(T(f"✅ Gepostet in {channel.mention}.", f"✅ Posted in {channel.mention}."), ephemeral=True)

    def overview_embed(self, gid: int) -> discord.Embed:
        days = battle_days(gid)
        if not days:
            return embed(T("⚔️ Nächstes SvS", "⚔️ Next SvS"), T("Termin noch nicht eingetragen.", "Date not set yet."))
        battle = days[0]
        prep = battle - timedelta(days=5)
        n_prep = (prep - utc_today()).days
        n_battle = (battle - utc_today()).days
        def tage(n, lang):
            if lang == "de":
                return f"{n} Tag" if n == 1 else f"{n} Tagen"
            return f"{n} day" if n == 1 else f"{n} days"
        # build each language on its own (no T() inside T() – otherwise "both" doubles everything)
        if n_prep > 0:
            head = T(f"⏳ Vorbereitung startet in **{tage(n_prep, 'de')}** · Kampftag in **{tage(n_battle, 'de')}**",
                     f"⏳ Preparation starts in **{tage(n_prep, 'en')}** · battle day in **{tage(n_battle, 'en')}**")
        elif n_battle > 0:
            head = T(f"🔥 **Vorbereitung läuft** · Kampftag in **{tage(n_battle, 'de')}**",
                     f"🔥 **Preparation running** · battle day in **{tage(n_battle, 'en')}**")
        else:
            head = T("⚔️ **Heute ist Kampftag!**", "⚔️ **Today is battle day!**")
        lines = [head + "\n"]
        for d in range(1, 6):
            text = day_text_of(gid, d)
            name = text.splitlines()[0].strip() if text else T(f"Tag {d}", f"Day {d}")
            lines.append(f"**{day_text(prep + timedelta(days=d - 1))}** · {name}")
        lines.append(f"**{day_text(battle)}** · 🔥 " + T("KAMPFTAG", "BATTLE DAY"))
        e = embed(T("⚔️ Nächstes SvS – Plan der Woche", "⚔️ Next SvS – plan of the week"), "\n".join(lines), WARN)
        e.add_field(name=T("Bilanz", "Record"), value=record_text(gid), inline=False)
        e.set_footer(text=T("Jeden Tag um 00:00 UTC kommt hier der Text für den Tag.", "Every day at 00:00 UTC the text for the day appears here."))
        return e


    @group.command(name="kanal", description="Kanal für das nächste SvS festlegen – postet und pinnt den Termin sofort (Leiter)")
    @app_commands.describe(kanal="Der Kanal, z. B. #📣-next-svs")
    async def set_channel(self, interaction: discord.Interaction, kanal: discord.TextChannel):
        if not await require_admin(interaction):
            return
        from core.server_blueprint import layout_set
        layout_set(interaction.guild.id, "ch:next_svs", kanal.id)
        await interaction.response.defer(ephemeral=True)
        ok = await self.pin_next(interaction.guild)
        use_user(interaction)
        await interaction.followup.send(T(f"✅ {kanal.mention} ist jetzt der SvS-Kanal." + (" Der nächste Termin ist gepinnt." if ok else
                                          " ⚠️ Pinnen ging nicht – fehlt dem Bot das Recht „Nachrichten verwalten“?"),
                                          f"✅ {kanal.mention} is now the SvS channel." + (" The next date is pinned." if ok else
                                          " ⚠️ Could not pin – does the bot lack \"Manage Messages\"?")), ephemeral=True)

    async def pin_next(self, guild: discord.Guild) -> bool:
        """Posts the plan of the next SvS, pins it and unpins the old one. Returns True if pinned."""
        channel = next_svs_channel(guild)
        if channel is None:
            return False
        use_guild(guild.id)
        old = db.one("SELECT * FROM svs_pin WHERE guild_id = ?", guild.id)
        if old:
            try:
                msg = await self.bot.get_channel(old["channel_id"]).fetch_message(old["message_id"])
                await msg.unpin()
            except Exception:
                pass
        try:
            msg = await channel.send(embed=self.overview_embed(guild.id))
        except discord.HTTPException:
            return False
        db.run("INSERT OR REPLACE INTO svs_pin (guild_id, channel_id, message_id, day) VALUES (?, ?, ?, ?)",
               guild.id, channel.id, msg.id, utc_today().isoformat())
        try:
            await msg.pin()
            return True
        except discord.HTTPException:
            return False

    async def refresh_pin(self, guild: discord.Guild) -> None:
        """Once a day: update the countdown in the pinned message."""
        row = db.one("SELECT * FROM svs_pin WHERE guild_id = ?", guild.id)
        if row is None or row["day"] == utc_today().isoformat():
            return
        db.run("UPDATE svs_pin SET day = ? WHERE guild_id = ?", utc_today().isoformat(), guild.id)
        use_guild(guild.id)
        try:
            msg = await self.bot.get_channel(row["channel_id"]).fetch_message(row["message_id"])
            await msg.edit(embed=self.overview_embed(guild.id))
        except Exception:
            pass

    @tasks.loop(minutes=10)
    async def day_posts(self):
        today = utc_today()
        for guild in self.bot.guilds:
            try:
                days = battle_days(guild.id)
            except Exception:
                continue
            if not days:
                continue
            battle = days[0]
            # Sunday after the battle (after the reset): pin the NEXT SvS
            if (today - days[1]).days == 1 and not db.one(
                    "SELECT 1 FROM svs_posted WHERE guild_id = ? AND battle_day = ? AND key = 'pinned'", guild.id, battle.isoformat()):
                db.run("INSERT OR IGNORE INTO svs_posted (guild_id, battle_day, key) VALUES (?, ?, 'pinned')", guild.id, battle.isoformat())
                await self.pin_next(guild)
            await self.refresh_pin(guild)
            prep = battle - timedelta(days=5)
            delta = (today - prep).days            # -1 = Sunday before, 0..4 = Mon..Fri, 5 = battle day
            if not -1 <= delta <= 5:
                continue
            key = {-1: "overview", 5: "battle"}.get(delta, f"day{delta + 1}")
            if db.one("SELECT 1 FROM svs_posted WHERE guild_id = ? AND battle_day = ? AND key = ?", guild.id, battle.isoformat(), key):
                continue
            channel = next_svs_channel(guild)
            if channel is None:
                continue
            db.run("INSERT OR IGNORE INTO svs_posted (guild_id, battle_day, key) VALUES (?, ?, ?)", guild.id, battle.isoformat(), key)
            use_guild(guild.id)
            role = db.settings(guild.id)["event_role_id"]
            ping = f"<@&{role}> " if role else ""
            try:
                if key == "overview":
                    await channel.send(content=ping + T("⚔️ **Morgen startet die SvS-Vorbereitung!**", "⚔️ **SvS preparation starts tomorrow!**"),
                                       embed=self.overview_embed(guild.id), allowed_mentions=discord.AllowedMentions(roles=True))
                elif key == "battle":
                    await channel.send(content=ping + T("🔥 **Heute ist SvS-Kampftag!** Alle online – viel Erfolg!",
                                                        "🔥 **Today is SvS battle day!** Everybody online – good luck!"),
                                       allowed_mentions=discord.AllowedMentions(roles=True))
                else:
                    d = delta + 1
                    text = day_text_of(guild.id, d)
                    name = text.splitlines()[0].strip() if text else T(f"Tag {d}", f"Day {d}")
                    await channel.send(content=ping + T(f"⚔️ SvS Tag {d}: **{name}**", f"⚔️ SvS day {d}: **{name}**"),
                                       embed=day_embed(guild.id, d, today), allowed_mentions=discord.AllowedMentions(roles=True))
            except discord.HTTPException:
                log_.warning("next-svs Post fehlgeschlagen in %s", guild.id)

    @day_posts.before_loop
    async def _wait_days(self):
        await self.bot.wait_until_ready()


    # ---------- daily "what runs today" post from the rotation ----------

    eventplan = app_commands.Group(name="eventplan", description="Automatischer Event-Plan: jeden Tag posten, was gerade läuft", guild_only=True)

    @eventplan.command(name="an", description="Täglichen Event-Post einschalten (Leiter)")
    @app_commands.describe(kanal="Wohin (Standard: Erinnerungs-Kanal)")
    async def plan_on(self, interaction: discord.Interaction, kanal: discord.TextChannel = None):
        if not await require_admin(interaction):
            return
        gid = interaction.guild.id
        old = db.one("SELECT * FROM auto_events WHERE guild_id = ?", gid)
        cid = kanal.id if kanal else (old["channel_id"] if old and old["channel_id"] else None)
        if cid is None or cid == db.settings(gid)["reminder_channel_id"]:
            ch = await self.ensure_daily_channel(interaction.guild, old)
            cid = ch.id if ch else None
        db.run("INSERT OR REPLACE INTO auto_events (guild_id, active, channel_id, last_day) VALUES (?, 1, ?, ?)",
               gid, cid, old["last_day"] if old else None)
        await interaction.response.send_message(
            T(f"✅ Ab jetzt postet der Bot jeden Tag um 00:00 UTC in <#{cid}>, welche Events laufen.",
              f"✅ From now on the bot posts every day at 00:00 UTC in <#{cid}> which events are running.")
            + "\n\n" + self.week_text(gid), ephemeral=True)

    @eventplan.command(name="zeit", description="Uhrzeit für Crazy Joe, Canyon Clash oder Foundry festlegen (Leiter)")
    @app_commands.describe(event="Welches Event", zeit="Spielzeit UTC (Legion 1), z. B. 14:00 – leer = keine feste Zeit",
                           zeit2="Legion 2, z. B. 19:00 (nur Canyon/Foundry)", datum="Nächster Foundry-Tag, z. B. 03.01.")
    @app_commands.choices(event=[app_commands.Choice(name=v, value=k) for k, v in TIMED.items()])
    async def plan_time(self, interaction: discord.Interaction, event: app_commands.Choice[str], zeit: str = "",
                        zeit2: str = "", datum: str = ""):
        if not await require_admin(interaction):
            return
        gid = interaction.guild.id
        if datum:
            d = parse_event_day(datum)
            if d is None:
                await interaction.response.send_message(T("Datum nicht erkannt – z. B. 03.01.", "Date not recognised – e.g. 03.01."), ephemeral=True)
                return
            db.run("INSERT OR REPLACE INTO auto_event_times (guild_id, key, time) VALUES (?, 'foundry_day', ?)", gid, d.isoformat())
        if not zeit and not zeit2:
            if not datum:
                db.run("DELETE FROM auto_event_times WHERE guild_id = ? AND key = ?", gid, event.value)
            await interaction.response.send_message(T(f"{event.name}: keine feste Uhrzeit – der Bot fragt einen Tag vorher nach.",
                                                      f"{event.name}: no fixed time – the bot asks one day before."), ephemeral=True)
            return
        parsed = [parse_time(v) if v else "" for v in (zeit, zeit2)]
        if None in parsed:
            await interaction.response.send_message(T("Zeit nicht erkannt, Beispiel: 14 oder 14:00", "Time not recognised, example: 14 or 14:00"), ephemeral=True)
            return
        stored = "|".join(parsed) if event.value in LEGIONS else parsed[0] or parsed[1]
        db.run("INSERT OR REPLACE INTO auto_event_times (guild_id, key, time) VALUES (?, ?, ?)", gid, event.value, stored)
        shown = ", ".join(f"{label + ' ' if label else ''}**{t} UTC**" for label, t in slots(event.value, stored))
        await interaction.response.send_message(T(f"✅ {event.name} jetzt immer: {shown} – mit Erinnerung 10 Min. vorher.",
                                                  f"✅ {event.name} now always: {shown} – with a reminder 10 min before."), ephemeral=True)
        await today_changed(interaction, event.value)

    @eventplan.command(name="jetzt", description="Die heutige Tagesnachricht sofort posten (Leiter)")
    async def plan_now(self, interaction: discord.Interaction):
        if not await require_admin(interaction):
            return
        row = db.one("SELECT * FROM auto_events WHERE guild_id = ?", interaction.guild.id)
        channel = await self.ensure_daily_channel(interaction.guild, row)
        if channel is None:
            await interaction.response.send_message(T("Kein Kanal – `/eventplan an kanal:#📋-daily-tasks`", "No channel – `/eventplan an kanal:#📋-daily-tasks`"),
                                                    ephemeral=True)
            return
        role = db.settings(interaction.guild.id)["event_role_id"]
        ping = f"<@&{role}> " if role else ""
        msg = await channel.send(content=(ping + daily_message(interaction.guild.id, utc_today()))[:2000],
                                 allowed_mentions=discord.AllowedMentions(roles=True))
        remember_daily(interaction.guild.id, utc_today(), msg, ping)
        db.run("UPDATE auto_events SET last_day = ? WHERE guild_id = ?", utc_today().isoformat(), interaction.guild.id)
        await interaction.response.send_message(T(f"✅ Gepostet in {channel.mention}.", f"✅ Posted in {channel.mention}."), ephemeral=True)

    @eventplan.command(name="aus", description="Täglichen Event-Post ausschalten (Leiter)")
    async def plan_off(self, interaction: discord.Interaction):
        if not await require_admin(interaction):
            return
        db.run("INSERT OR REPLACE INTO auto_events (guild_id, active, channel_id) VALUES (?, 0, "
               "(SELECT channel_id FROM auto_events WHERE guild_id = ?))", interaction.guild.id, interaction.guild.id)
        await interaction.response.send_message(T("Täglicher Event-Post ist aus.", "Daily event post is off."), ephemeral=True)

    @eventplan.command(name="woche", description="Welche Events in den nächsten 14 Tagen laufen")
    async def plan_week(self, interaction: discord.Interaction):
        await interaction.response.send_message(embed=embed(T("📅 Event-Plan", "📅 Event plan"), self.week_text(interaction.guild.id)),
                                                ephemeral=True)

    def week_text(self, gid: int) -> str:
        if not battle_days(gid):
            return T("Zuerst den SvS-Termin eintragen: `/zeitplan einrichten svs_kampftag:…`",
                     "Set the SvS date first: `/zeitplan einrichten svs_kampftag:…`")
        lines = []
        for i in range(14):
            d = utc_today() + timedelta(days=i)
            line = events_line(gid, d)
            if line:
                lines.append(f"`{day_text(d)}` {line}")
        return ("\n".join(lines) or T("Keine Events in den nächsten 14 Tagen.", "No events in the next 14 days.")) + T(
            "\n\n*Nach dem festen 4-Wochen-Rhythmus berechnet (SvS ist der Anker). SvS selbst steht in #📣-next-svs.*",
            "\n\n*Worked out from the fixed 4-week rotation (SvS is the anchor). SvS itself is in #📣-next-svs.*")

    def control_channel(self, guild: discord.Guild):
        from core.server_blueprint import layout_get
        return guild.get_channel(layout_get(guild.id, "ch:control") or 0) or guild.get_channel(db.settings(guild.id)["log_channel_id"] or 0)

    async def ask_time(self, guild: discord.Guild, key: str, day: date) -> None:
        channel = self.control_channel(guild)
        if channel is None:
            return
        use_guild(guild.id)
        admin = db.settings(guild.id)["admin_role_id"]
        name = TIMED[key] + (" (Legion 1 + Legion 2)" if key in LEGIONS else "")
        text = T(f"🕒 **Morgen ({day_text(day)}) ist {name}.** Um wie viel Uhr spielen wir? Knopf drücken und die Zeit in UTC eintragen "
                 f"(z. B. 14, 14:00 oder 14.00). Die Zeit kommt dann in die Tagesnachricht und 10 Min. vorher gibt es eine Erinnerung.",
                 f"🕒 **Tomorrow ({day_text(day)}) is {name}.** What time do we play? Press the button and enter the time in UTC "
                 f"(e.g. 14, 14:00 or 14.00). It goes into the daily message and there is a reminder 10 min before.")
        view = discord.ui.View(timeout=None)
        for action in ("once", "always", "skip"):
            view.add_item(TimeButton(action, key, day.isoformat()))
        try:
            await channel.send(content=(f"<@&{admin}> " if admin else "") + text, view=view,
                               allowed_mentions=discord.AllowedMentions(roles=True))
        except discord.HTTPException:
            pass

    async def apply_time(self, guild: discord.Guild, key: str, day: date, time_text, always: bool, store: bool = True) -> None:
        if store:
            db.run("INSERT OR REPLACE INTO auto_event_dates (guild_id, day, key, time) VALUES (?, ?, ?, ?)",
                   guild.id, day.isoformat(), key, time_text or "skip")
        if day == utc_today():
            await refresh_daily(guild)
        if always and time_text:
            db.run("INSERT OR REPLACE INTO auto_event_times (guild_id, key, time) VALUES (?, ?, ?)", guild.id, key, time_text)
        # the daily message of that day is out already -> short update in the daily channel
        row = db.one("SELECT * FROM auto_events WHERE guild_id = ?", guild.id)
        if row and row["last_day"] == day.isoformat() and time_text:
            channel = await self.ensure_daily_channel(guild, row)
            if channel is not None:
                from datetime import datetime, timezone
                parts = []
                for label, t in slots(key, time_text):
                    h, m = map(int, t.split(":"))
                    start = datetime(day.year, day.month, day.day, h, m, tzinfo=timezone.utc)
                    parts.append(f"{label + ' ' if label else ''}**{t} UTC** (<t:{int(start.timestamp())}:t> your time)")
                role = db.settings(guild.id)["event_role_id"]
                try:
                    await channel.send(content=(f"<@&{role}> " if role else "") +
                                       f"🕒 **Update:** {TIMED[key]} today – " + " · ".join(parts),
                                       allowed_mentions=discord.AllowedMentions(roles=True))
                except discord.HTTPException:
                    pass

    def daily_channel(self, guild: discord.Guild, row):
        """#📋-daily-tasks – never the events channel."""
        from core.server_blueprint import layout_get
        reminder = db.settings(guild.id)["reminder_channel_id"]
        ch = guild.get_channel(layout_get(guild.id, "ch:daily") or 0)
        if ch is None:
            ch = next((c for c in guild.text_channels if "daily-tasks" in c.name), None)
        if ch is None and row and row["channel_id"] and row["channel_id"] != reminder:
            ch = guild.get_channel(row["channel_id"])
        return ch

    async def ensure_daily_channel(self, guild: discord.Guild, row):
        """Finds #📋-daily-tasks or creates it next to the events channel."""
        from core.server_blueprint import layout_set
        ch = self.daily_channel(guild, row)
        if ch is None:
            near = guild.get_channel(db.settings(guild.id)["reminder_channel_id"] or 0)
            try:
                ch = await guild.create_text_channel("📋-daily-tasks", category=near.category if near else None,
                                                     topic="Today's events and times – posted every day at 00:00 UTC.")
            except discord.HTTPException:
                return None
        layout_set(guild.id, "ch:daily", ch.id)
        if not row or row["channel_id"] != ch.id:
            db.run("UPDATE auto_events SET channel_id = ? WHERE guild_id = ?", ch.id, guild.id)
        return ch

    @tasks.loop(minutes=2)
    async def event_posts(self):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        today = now.date()
        for guild in self.bot.guilds:
            row = db.one("SELECT * FROM auto_events WHERE guild_id = ?", guild.id)
            if row is None:
                db.run("INSERT OR IGNORE INTO auto_events (guild_id, active) VALUES (?, 1)", guild.id)
                row = db.one("SELECT * FROM auto_events WHERE guild_id = ?", guild.id)
            if not row["active"]:
                continue
            channel = await self.ensure_daily_channel(guild, row)
            if channel is None:
                continue
            role = db.settings(guild.id)["event_role_id"]
            ping = f"<@&{role}> " if role else ""
            # 1) the daily post right after the reset
            if row["last_day"] != today.isoformat():
                db.run("UPDATE auto_events SET last_day = ? WHERE guild_id = ?", today.isoformat(), guild.id)
                try:
                    msg = await channel.send(content=(ping + daily_message(guild.id, today))[:2000],
                                             allowed_mentions=discord.AllowedMentions(roles=True))
                    remember_daily(guild.id, today, msg, ping)
                except Exception:
                    log_.warning("Daily-Post fehlgeschlagen in %s", guild.id)
            # 2) the day before: ask the leaders for the time (only events without a fixed time)
            tomorrow = today + timedelta(days=1)
            for de, en, nt, key in events_on(guild.id, tomorrow):
                if key not in TIMED or event_time(guild.id, key, tomorrow):
                    continue
                if db.one("SELECT 1 FROM auto_event_dates WHERE guild_id = ? AND day = ? AND key = ?", guild.id, tomorrow.isoformat(), key):
                    continue
                if db.one("SELECT 1 FROM auto_event_sent WHERE guild_id = ? AND day = ? AND key = ?", guild.id, tomorrow.isoformat(), "ask:" + key):
                    continue
                db.run("INSERT OR IGNORE INTO auto_event_sent (guild_id, day, key) VALUES (?, ?, ?)", guild.id, tomorrow.isoformat(), "ask:" + key)
                await self.ask_time(guild, key, tomorrow)
            # 3) reminder 10 minutes before rotation events that have a time (Crazy Joe, Canyon Clash)
            for de, en, nt, key in events_on(guild.id, today):
              for i, (label, t) in enumerate(slots(key, event_time(guild.id, key, today)) if key in TIMED else []):
                h, m = map(int, t.split(":"))
                start = datetime(today.year, today.month, today.day, h, m, tzinfo=timezone.utc)
                if not timedelta(0) < start - now <= timedelta(minutes=10):
                    continue
                sent = f"{key}:{i}"
                if db.one("SELECT 1 FROM auto_event_sent WHERE guild_id = ? AND day = ? AND key = ?", guild.id, today.isoformat(), sent):
                    continue
                db.run("INSERT OR IGNORE INTO auto_event_sent (guild_id, day, key) VALUES (?, ?, ?)", guild.id, today.isoformat(), sent)
                name = f"{en} – {label}" if label else en
                try:
                    await channel.send(content=f"{ping}⏰ **{name}** starts in 10 minutes ({t} UTC – <t:{int(start.timestamp())}:t> your time)!",
                                       allowed_mentions=discord.AllowedMentions(roles=True))
                except discord.HTTPException:
                    pass

    @event_posts.before_loop
    async def _wait_events(self):
        await self.bot.wait_until_ready()

    # ---------- reminder the day after a battle day ----------

    @tasks.loop(hours=1)
    async def reminder(self):
        today = utc_today()
        for guild in self.bot.guilds:
            try:
                days = battle_days(guild.id)
            except Exception:
                continue
            if not days:
                continue
            last = days[1]
            if (today - last).days != 1:
                continue
            if db.one("SELECT 1 FROM svs_results WHERE guild_id = ? AND battle_day = ?", guild.id, last.isoformat()):
                continue
            if db.one("SELECT 1 FROM svs_reminded WHERE guild_id = ? AND battle_day = ?", guild.id, last.isoformat()):
                continue
            db.run("INSERT OR IGNORE INTO svs_reminded (guild_id, battle_day) VALUES (?, ?)", guild.id, last.isoformat())
            from core.server_blueprint import layout_get
            channel = guild.get_channel(layout_get(guild.id, "ch:control") or 0) or guild.get_channel(db.settings(guild.id)["log_channel_id"] or 0)
            if channel is None:
                continue
            use_guild(guild.id)
            try:
                await channel.send(embed=embed(T("⚔️ SvS-Ergebnis eintragen", "⚔️ Enter the SvS result"),
                                               T(f"Gestern war SvS ({day_text(last)}). Screenshot vom Punktestand mit `/svs ergebnis` speichern – "
                                                 f"dann steht Sieg oder Niederlage für immer im Archiv.",
                                                 f"Yesterday was SvS ({day_text(last)}). Save the score screenshot with `/svs ergebnis` – "
                                                 f"then the win or loss stays in the archive for good."), WARN))
            except discord.HTTPException:
                pass

    @reminder.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Svs(bot))

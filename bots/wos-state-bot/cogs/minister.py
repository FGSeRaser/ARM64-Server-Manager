"""
SvS ministers: applications with a button, automatic time planning, live plan, reminders and Google-Sheet sync.

- #🏛️-svs-minister: one message with the live plan and the buttons (apply, my slots, plan)
- Applying: pick position + day, enter name/ID/alliance, wish time and speed-ups -> goes to #🗳️-minister-review
- Leaders: assign automatically (best free slot in the wish time), pick a time, decline – or plan a whole day at once
  (/minister autoplan: most speed-ups first)
- 5 minutes before a slot the player is pinged in the minister channel
- Optional: every change is written into a Google Sheet (/minister sheet, see docs/minister_sheet.gs)
Times are game time (UTC). by FGSeRaser – https://github.com/FGSeRaser
"""
import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from core import db
from core.i18n import T, UserError, use_user, use_guild
from core.util import embed, require_admin, is_admin, parse_day, day_text, table, log, GOOD, WARN, BAD

log_ = logging.getLogger("minister")

STATUS_OPEN, STATUS_DONE, STATUS_NO, STATUS_BACK = "offen", "zugeteilt", "abgelehnt", "zurueckgezogen"


def _tables() -> None:
    conn = db.db()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS minister_apps (
        id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, day TEXT, position TEXT, discord_id INTEGER,
        fid TEXT DEFAULT '', name TEXT, alliance TEXT DEFAULT '', wish TEXT DEFAULT '', wish_from INTEGER, wish_to INTEGER,
        speedups REAL DEFAULT 0, status TEXT DEFAULT 'offen', slot TEXT, review_msg INTEGER, review_channel_id INTEGER,
        created_at TEXT, decided_by INTEGER
    );
    CREATE TABLE IF NOT EXISTS minister_board (guild_id INTEGER PRIMARY KEY, channel_id INTEGER, message_id INTEGER);
    CREATE TABLE IF NOT EXISTS minister_sent (guild_id INTEGER, day TEXT, position TEXT, slot TEXT,
        PRIMARY KEY (guild_id, day, position, slot));
    CREATE TABLE IF NOT EXISTS minister_sheet (guild_id INTEGER PRIMARY KEY, url TEXT);
    """)
    conn.commit()


# ---------- Slots ----------

def positions(guild_id: int):
    return [p.strip() for p in (db.settings(guild_id)["minister_positions"] or "").split(",") if p.strip()]


def slot_minutes(guild_id: int) -> int:
    return db.settings(guild_id)["minister_slot_minutes"] or 30


def to_min(slot: str) -> int:
    h, m = map(int, slot.split(":"))
    return h * 60 + m


def to_slot(total: int) -> str:
    total %= 24 * 60
    return f"{total // 60:02d}:{total % 60:02d}"


def slot_of(text: str, minutes: int) -> str:
    m = re.fullmatch(r"\s*(\d{1,2})[:.]?(\d{2})?\s*(?:utc)?\s*", (text or "").lower())
    if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
        raise UserError("Zeit nicht erkannt. Beispiel: 14:30 (Spielzeit UTC)", "Time not recognised. Example: 14:30 (game time UTC)")
    return to_slot((int(m.group(1)) * 60 + int(m.group(2) or 0)) // minutes * minutes)


def slot_end(slot: str, minutes: int) -> str:
    return to_slot(to_min(slot) + minutes)


def all_slots(minutes: int):
    return [to_slot(t) for t in range(0, 24 * 60, minutes)]


def parse_wish(text: str, minutes: int):
    """'14-18' · '14:00 - 18:30' · '14:00' · 'egal' -> (from, to) in minutes or (None, None) = any time."""
    t = (text or "").strip().lower().replace("utc", "").replace("uhr", "").replace("–", "-").replace(" bis ", "-")
    if t in ("", "-", "egal", "any", "anytime", "beliebig", "immer", "ganztags", "all day"):
        return None, None
    times = re.findall(r"(\d{1,2})(?:[:.](\d{2}))?", t)
    vals = [int(h) * 60 + int(m or 0) for h, m in times if int(h) <= 24 and int(m or 0) <= 59]
    if not vals:
        raise UserError("Wunschzeit nicht erkannt. Beispiele: 14-18 · 14:00-18:30 · 20:00 · egal",
                        "Wish time not recognised. Examples: 14-18 · 14:00-18:30 · 20:00 · any")
    start = vals[0] % (24 * 60)
    end = (vals[1] % (24 * 60)) if len(vals) > 1 else (start + minutes) % (24 * 60)
    if end == start:
        return None, None
    return start, end


def wish_text(app) -> str:
    if app["wish_from"] is None:
        return T("egal", "any time")
    return f"{to_slot(app['wish_from'])}–{to_slot(app['wish_to'])}"


def in_window(start: int, minutes: int, lo: int, hi: int) -> bool:
    end = start + minutes
    if lo < hi:
        return lo <= start and end <= hi
    return start >= lo or end <= hi          # window over midnight, e.g. 22-02


def booked(guild_id: int, day: str, position: str) -> dict:
    return {r["slot"]: r for r in db.q("SELECT * FROM minister_slots WHERE guild_id = ? AND day = ? AND position = ?",
                                       guild_id, day, position)}


def free_slots(guild_id: int, day: str, position: str):
    taken = booked(guild_id, day, position)
    return [s for s in all_slots(slot_minutes(guild_id)) if s not in taken]


def best_slot(guild_id: int, day: str, position: str, lo, hi):
    """Earliest free slot inside the wish time, otherwise the free slot closest to it."""
    free = free_slots(guild_id, day, position)
    if not free:
        return None
    if lo is None:
        return free[0]
    minutes = slot_minutes(guild_id)
    inside = [s for s in free if in_window(to_min(s), minutes, lo, hi)]
    if inside:
        return sorted(inside, key=lambda s: (to_min(s) - lo) % (24 * 60))[0]
    return min(free, key=lambda s: min((to_min(s) - lo) % 1440, (lo - to_min(s)) % 1440))


def next_days(n: int = 7):
    today = datetime.now(timezone.utc).date()
    return [today + timedelta(days=i) for i in range(n)]


# SvS preparation: construction on Monday, research on Tuesday, troops on Thursday (game time UTC)
WEEKDAY_HINTS = ((("construct", "bau", "build", "vice"), 0), (("research", "forsch", "science", "tech"), 1),
                 (("troop", "train", "truppe", "soldier"), 3))
WEEKDAY_NAMES = (("Montag", "Monday"), ("Dienstag", "Tuesday"), ("Mittwoch", "Wednesday"), ("Donnerstag", "Thursday"),
                 ("Freitag", "Friday"), ("Samstag", "Saturday"), ("Sonntag", "Sunday"))


def weekday_of(position: str):
    low = (position or "").lower()
    for words, wd in WEEKDAY_HINTS:
        if any(w in low for w in words):
            return wd
    return None


def days_for(position: str):
    """Days you can apply for: the next two matching weekdays, otherwise the next 7 days."""
    wd = weekday_of(position)
    if wd is None:
        return next_days()
    return [d for d in next_days(15) if d.weekday() == wd][:2]


def day_label(d) -> str:
    de, en = WEEKDAY_NAMES[d.weekday()]
    return f"{T(de, en)}, {day_text(d)}"


def own_tag(guild_id: int) -> str:
    return db.settings(guild_id)["alliance_tag"] or ""


def guess_alliance(member, guild_id: int) -> str:
    """Own alliance for registered members, otherwise the [TAG] role of a guest."""
    if db.one("SELECT 1 FROM members WHERE guild_id = ? AND discord_id = ? AND active = 1", guild_id, member.id):
        return own_tag(guild_id)
    for role in getattr(member, "roles", []):
        m = re.fullmatch(r"\[([A-Z0-9]{1,6})\]", role.name)
        if m:
            return m.group(1)
    return ""


def channel_for(guild: discord.Guild, key: str):
    from core.server_blueprint import layout_get
    ch = guild.get_channel(layout_get(guild.id, f"ch:{key}") or 0)
    if ch is None and key == "minister_review":
        ch = guild.get_channel(db.settings(guild.id)["log_channel_id"] or 0)
    return ch


# ---------- Embeds ----------

def board_embed(guild_id: int) -> discord.Embed:
    """Live plan for the next 7 days + how to apply."""
    minutes = slot_minutes(guild_id)
    e = embed(T("🏛️ SvS-Minister", "🏛️ SvS ministers"),
              T(f"**So geht's:** 🏛️ **Bewerben** → Posten + Tag wählen → Name, ID, Wunschzeit und Beschleuniger eintragen.\n"
                f"Die Leitung teilt dir einen Slot zu ({minutes} Min.), du wirst hier erwähnt und **5 Min. vorher erinnert**.\n"
                f"Alle Zeiten sind **Spielzeit (UTC)**.",
                f"**How it works:** 🏛️ **Apply** → pick position + day → enter name, ID, wish time and speed-ups.\n"
                f"The leaders assign you a slot ({minutes} min), you are mentioned here and **reminded 5 min before**.\n"
                f"All times are **game time (UTC)**."), WARN)
    shown = 0
    for day in next_days(15):
        d = day.isoformat()
        rows = db.q("SELECT * FROM minister_slots WHERE guild_id = ? AND day = ? ORDER BY position, slot", guild_id, d)
        pending = db.one("SELECT COUNT(*) AS n FROM minister_apps WHERE guild_id = ? AND day = ? AND status = ?",
                         guild_id, d, STATUS_OPEN)["n"]
        if not rows and not pending:
            continue
        lines = []
        for pos in positions(guild_id):
            mine = [r for r in rows if r["position"] == pos]
            if not mine:
                continue
            entries = " · ".join(f"`{r['slot']}` {r['name']}" for r in mine)
            lines.append(f"**{pos}** ({len(mine)}/{len(all_slots(minutes))}): {entries}")
        if pending:
            lines.append(T(f"⏳ {pending} Bewerbung(en) offen", f"⏳ {pending} application(s) pending"))
        value = "\n".join(lines)
        if len(value) > 1024:
            value = value[:1000].rsplit(" · ", 1)[0] + " · …"
        e.add_field(name=f"📅 {day_label(day)}", value=value or "—", inline=False)
        shown += 1
        if shown >= 7:
            break
    if not shown:
        e.add_field(name=T("📅 Plan", "📅 Plan"), value=T("*Noch keine Bewerbungen – sei der Erste!*", "*No applications yet – be the first!*"),
                    inline=False)
    s = db.settings(guild_id)
    if s["state"]:
        e.set_author(name=T(f"Staat {s['state']}", f"State {s['state']}") + (f" · [{s['alliance_tag']}]" if s["alliance_tag"] else ""))
    e.timestamp = datetime.now(timezone.utc)
    return e


def plan_embed(guild_id: int, day, only: str = "") -> discord.Embed:
    minutes = slot_minutes(guild_id)
    slots = all_slots(minutes)
    e = embed(T(f"🏛️ Minister-Plan · {day_text(day)}", f"🏛️ Minister plan · {day_text(day)}"),
              T(f"Spielzeit **UTC** · Slots à {minutes} Min.", f"Game time **UTC** · slots of {minutes} min"))
    for pos in positions(guild_id):
        if only and pos != only:
            continue
        taken = booked(guild_id, day.isoformat(), pos)
        lines = [(slot, taken[slot]["name"]) for slot in slots if slot in taken]
        value = table(lines, [5, 24]) if lines else T("*Noch nichts gebucht.*", "*Nothing booked yet.*")
        value += T(f"\nFrei: {len(slots) - len(taken)} von {len(slots)}", f"\nFree: {len(slots) - len(taken)} of {len(slots)}")
        e.add_field(name=f"📌 {pos}", value=value[:1024], inline=False)
    return e


def review_embed(app) -> discord.Embed:
    color = {STATUS_OPEN: WARN, STATUS_DONE: GOOD}.get(app["status"], BAD)
    e = embed(T(f"🏛️ Bewerbung #{app['id']} · {app['position']}", f"🏛️ Application #{app['id']} · {app['position']}"), "", color)
    day = datetime.fromisoformat(app["day"]).date()
    e.add_field(name=T("Spieler", "Player"), value=f"<@{app['discord_id']}>\n**{app['name']}**" + (f" · `{app['fid']}`" if app["fid"] else ""))
    e.add_field(name=T("Allianz", "Alliance"), value=f"[{app['alliance']}]" if app["alliance"] else "—")
    e.add_field(name=T("Tag", "Day"), value=day_text(day))
    e.add_field(name=T("Wunschzeit (UTC)", "Wish time (UTC)"), value=wish_text(app))
    e.add_field(name=T("Beschleuniger", "Speed-ups"), value=T(f"{app['speedups']:g} Tage", f"{app['speedups']:g} days"))
    status = {STATUS_OPEN: T("⏳ offen", "⏳ pending"),
              STATUS_DONE: T(f"✅ zugeteilt: **{app['slot']} UTC**", f"✅ assigned: **{app['slot']} UTC**"),
              STATUS_NO: T("❌ abgelehnt", "❌ declined"), STATUS_BACK: T("↩️ zurückgezogen", "↩️ withdrawn")}[app["status"]]
    e.add_field(name="Status", value=status + (f"\n{T('von', 'by')} <@{app['decided_by']}>" if app["decided_by"] else ""))
    return e


def review_view(app_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(ReviewButton("auto", app_id))
    view.add_item(ReviewButton("pick", app_id))
    view.add_item(ReviewButton("no", app_id))
    return view


def public_panel_embed(guild_id: int) -> discord.Embed:
    return board_embed(guild_id)


def public_panel_view() -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for action in ("apply", "mine", "plan"):
        view.add_item(PublicButton(action))
    return view


# ---------- Applying ----------

async def start_application(interaction: discord.Interaction) -> None:
    use_user(interaction)
    gid = interaction.guild.id
    if not positions(gid):
        await interaction.response.send_message(T("Die Leitung hat noch keine Posten festgelegt (`/minister posten`).",
                                                  "The leaders have not set any positions yet (`/minister positions`)."), ephemeral=True)
        return
    await interaction.response.send_message(T("**Für welchen Posten und Tag bewirbst du dich?**", "**Which position and day are you applying for?**"),
                                            view=ApplyChoiceView(gid), ephemeral=True)


class ApplyChoiceView(discord.ui.View):
    def __init__(self, guild_id: int, position: str = None):
        super().__init__(timeout=600)
        self.guild_id, self.position, self.day = guild_id, position, None
        pos = discord.ui.Select(placeholder=T("Posten wählen …", "Pick a position …"), row=0, options=[
            discord.SelectOption(label=p[:100], value=p, default=(p == position),
                                 description=(T(f"immer {WEEKDAY_NAMES[weekday_of(p)][0]}", f"always {WEEKDAY_NAMES[weekday_of(p)][1]}")
                                              if weekday_of(p) is not None else None))
            for p in positions(guild_id)[:25]])
        pos.callback = self._pos
        self.add_item(pos)
        if position:
            today = datetime.now(timezone.utc).date()
            days = discord.ui.Select(placeholder=T("Tag wählen …", "Pick a day …"), row=1, options=[
                discord.SelectOption(label=day_label(d) + (T(" (heute)", " (today)") if d == today else ""), value=d.isoformat())
                for d in days_for(position)])
            days.callback = self._day
            self.add_item(days)
        self.next = discord.ui.Button(label=T("Weiter", "Next"), emoji="➡️", style=discord.ButtonStyle.success, disabled=True, row=2)
        self.next.callback = self._next
        self.add_item(self.next)

    async def _pos(self, interaction: discord.Interaction):
        use_user(interaction)
        # new day list that fits the position (construction -> Mondays, research -> Tuesdays, troops -> Thursdays)
        await interaction.response.edit_message(view=ApplyChoiceView(self.guild_id, interaction.data["values"][0]))

    async def _day(self, interaction: discord.Interaction):
        self.day = interaction.data["values"][0]
        self.next.disabled = False
        for item in self.children:
            if isinstance(item, discord.ui.Select) and item.row == 1:
                for o in item.options:
                    o.default = o.value == self.day
        await interaction.response.edit_message(view=self)

    async def _next(self, interaction: discord.Interaction):
        use_user(interaction)
        await interaction.response.send_modal(ApplyModal(interaction, self.position, self.day))


class ApplyModal(discord.ui.Modal):
    def __init__(self, interaction: discord.Interaction, position: str, day: str):
        super().__init__(title=T(f"Bewerbung: {position}", f"Application: {position}")[:45])
        self.position, self.day = position, day
        gid = interaction.guild.id
        me = db.one("SELECT * FROM members WHERE guild_id = ? AND discord_id = ? AND active = 1 ORDER BY updated_at DESC",
                    gid, interaction.user.id)
        last = db.one("SELECT * FROM minister_apps WHERE guild_id = ? AND discord_id = ? ORDER BY id DESC LIMIT 1", gid, interaction.user.id)
        self.name = discord.ui.TextInput(label=T("Name im Spiel", "Name in game"), max_length=40,
                                         default=(me["name"] if me else (last["name"] if last else None)))
        self.fid = discord.ui.TextInput(label=T("Spieler-ID", "Player ID"), min_length=5, max_length=12,
                                        default=(me["fid"] if me else (last["fid"] if last else None)))
        self.alliance = discord.ui.TextInput(label=T("Allianz-Kürzel", "Alliance tag"), max_length=6, required=False,
                                             default=guess_alliance(interaction.user, gid) or (last["alliance"] if last else None))
        self.wish = discord.ui.TextInput(label=T("Wunschzeit in UTC (z. B. 14-18 oder egal)", "Wish time in UTC (e.g. 14-18 or any)"),
                                         max_length=30, placeholder="14:00-18:00")
        self.speedups = discord.ui.TextInput(label=T("Beschleuniger für diesen Tag (in Tagen)", "Speed-ups for this day (in days)"),
                                             max_length=8, placeholder="25")
        for item in (self.name, self.fid, self.alliance, self.wish, self.speedups):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        gid = interaction.guild.id
        try:
            from cogs.members import valid_fid
            fid = valid_fid(self.fid.value)
            lo, hi = parse_wish(self.wish.value, slot_minutes(gid))
            speed = float(self.speedups.value.replace(",", ".").strip() or 0)
            if speed < 0 or speed > 100000:
                raise ValueError
        except UserError as error:
            await interaction.response.send_message(f"⚠️ {error.text()}", ephemeral=True)
            return
        except ValueError:
            await interaction.response.send_message(T("⚠️ Beschleuniger bitte als Zahl in Tagen, z. B. 25 oder 12,5.",
                                                      "⚠️ Speed-ups as a number of days, e.g. 25 or 12.5."), ephemeral=True)
            return
        cog: "Minister" = interaction.client.get_cog("Minister")
        await cog.submit(interaction, self.position, self.day, self.name.value.strip(), fid,
                         "".join(c for c in self.alliance.value.upper() if c.isalnum())[:6], self.wish.value.strip(), lo, hi, speed)


# ---------- Buttons that survive restarts ----------

PUBLIC = {"apply": ("🏛️", "Bewerben", "Apply", discord.ButtonStyle.success),
          "mine": ("👤", "Meine Slots", "My slots", discord.ButtonStyle.secondary),
          "plan": ("📋", "Tagesplan", "Day plan", discord.ButtonStyle.secondary)}
REVIEW = {"auto": ("✅", "Automatisch zuteilen", "Assign automatically", discord.ButtonStyle.success),
          "pick": ("🕒", "Zeit wählen", "Pick time", discord.ButtonStyle.primary),
          "no": ("❌", "Ablehnen", "Decline", discord.ButtonStyle.danger)}


class PublicButton(discord.ui.DynamicItem[discord.ui.Button], template=r"min:(?P<action>apply|mine|plan)"):
    def __init__(self, action: str):
        emoji, de, en, style = PUBLIC[action]
        super().__init__(discord.ui.Button(label=T(de, en), emoji=emoji, style=style, custom_id=f"min:{action}"))
        self.action = action

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"])

    async def callback(self, interaction: discord.Interaction):
        use_user(interaction)
        if interaction.guild is None:
            return
        if self.action == "apply":
            await start_application(interaction)
        elif self.action == "mine":
            await interaction.client.get_cog("Minister").show_mine(interaction)
        else:
            await interaction.response.send_message(T("Welcher Tag?", "Which day?"), view=DayPlanView(interaction.guild.id), ephemeral=True)


class ReviewButton(discord.ui.DynamicItem[discord.ui.Button], template=r"minr:(?P<action>auto|pick|no):(?P<id>\d+)"):
    def __init__(self, action: str, app_id: int):
        emoji, de, en, style = REVIEW[action]
        super().__init__(discord.ui.Button(label=T(de, en), emoji=emoji, style=style, custom_id=f"minr:{action}:{app_id}"))
        self.action, self.app_id = action, app_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction):
        use_user(interaction)
        if not is_admin(interaction.user, interaction.guild.id):
            await interaction.response.send_message(T("⛔ Nur für die Leitung.", "⛔ Leaders only."), ephemeral=True)
            return
        cog: "Minister" = interaction.client.get_cog("Minister")
        app = db.one("SELECT * FROM minister_apps WHERE id = ? AND guild_id = ?", self.app_id, interaction.guild.id)
        if app is None or app["status"] != STATUS_OPEN:
            await interaction.response.send_message(T("Diese Bewerbung ist schon erledigt.", "This application is already done."), ephemeral=True)
            return
        if self.action == "auto":
            slot = best_slot(app["guild_id"], app["day"], app["position"], app["wish_from"], app["wish_to"])
            if slot is None:
                await interaction.response.send_message(T("Alle Slots an dem Tag sind belegt.", "All slots of that day are taken."), ephemeral=True)
                return
            await interaction.response.defer()
            await cog.assign(interaction.guild, app["id"], slot, interaction.user.id)
        elif self.action == "pick":
            await interaction.response.send_message(T(f"Freie Zeiten für **{app['position']}** (Wunsch: {wish_text(app)} UTC):",
                                                      f"Free times for **{app['position']}** (wish: {wish_text(app)} UTC):"),
                                                    view=PickSlotView(app), ephemeral=True)
        else:
            await interaction.response.defer()
            await cog.decide(interaction.guild, app["id"], STATUS_NO, interaction.user.id)


class PickSlotView(discord.ui.View):
    def __init__(self, app):
        super().__init__(timeout=600)
        self.app_id = app["id"]
        free = free_slots(app["guild_id"], app["day"], app["position"])
        minutes = slot_minutes(app["guild_id"])
        if app["wish_from"] is not None:      # wish time first
            free.sort(key=lambda s: (not in_window(to_min(s), minutes, app["wish_from"], app["wish_to"]), to_min(s)))
        for part in range(0, min(len(free), 50), 25):
            chunk = free[part:part + 25]
            select = discord.ui.Select(placeholder=f"{chunk[0]} …", options=[
                discord.SelectOption(label=f"{s}–{slot_end(s, minutes)} UTC", value=s,
                                     emoji="⭐" if app["wish_from"] is not None and in_window(to_min(s), minutes, app["wish_from"], app["wish_to"]) else None)
                for s in chunk])
            select.callback = self._pick
            self.add_item(select)

    async def _pick(self, interaction: discord.Interaction):
        slot = interaction.data["values"][0]
        app = db.one("SELECT * FROM minister_apps WHERE id = ?", self.app_id)
        if slot in booked(app["guild_id"], app["day"], app["position"]):
            await interaction.response.edit_message(content=T("Der Slot wurde gerade vergeben – bitte nochmal.", "That slot was just taken – try again."),
                                                    view=PickSlotView(app))
            return
        await interaction.response.edit_message(content=T(f"✅ {slot} UTC zugeteilt.", f"✅ {slot} UTC assigned."), view=None)
        await interaction.client.get_cog("Minister").assign(interaction.guild, self.app_id, slot, interaction.user.id)


class DayPlanView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        select = discord.ui.Select(options=[discord.SelectOption(label=day_text(d), value=d.isoformat()) for d in next_days()])
        select.callback = self._pick
        self.add_item(select)

    async def _pick(self, interaction: discord.Interaction):
        use_user(interaction)
        day = datetime.fromisoformat(interaction.data["values"][0]).date()
        await interaction.response.edit_message(content=None, embed=plan_embed(self.guild_id, day), view=None)


class WithdrawView(discord.ui.View):
    def __init__(self, rows):
        super().__init__(timeout=600)
        select = discord.ui.Select(placeholder=T("Bewerbung/Slot zurückziehen …", "Withdraw application/slot …"), options=[
            discord.SelectOption(label=f"{r['position']} · {r['day']}" + (f" · {r['slot']} UTC" if r["slot"] else ""), value=str(r["id"]))
            for r in rows[:25]])
        select.callback = self._pick
        self.add_item(select)

    async def _pick(self, interaction: discord.Interaction):
        use_user(interaction)
        app_id = int(interaction.data["values"][0])
        app = db.one("SELECT * FROM minister_apps WHERE id = ? AND discord_id = ?", app_id, interaction.user.id)
        if app is None:
            return
        await interaction.response.edit_message(content=T("↩️ Zurückgezogen.", "↩️ Withdrawn."), embed=None, view=None)
        await interaction.client.get_cog("Minister").decide(interaction.guild, app_id, STATUS_BACK, None)


# ---------- Cog ----------

async def position_autocomplete(interaction: discord.Interaction, current: str):
    return [app_commands.Choice(name=p, value=p) for p in positions(interaction.guild.id) if current.lower() in p.lower()][:25]


class Minister(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        _tables()

    async def cog_load(self):
        self.bot.add_dynamic_items(PublicButton, ReviewButton)
        self.reminders.start()

    async def cog_unload(self):
        self.bot.remove_dynamic_items(PublicButton, ReviewButton)
        self.reminders.cancel()

    # ----- core actions -----

    async def submit(self, interaction, position, day, name, fid, alliance, wish, lo, hi, speed) -> None:
        gid, uid = interaction.guild.id, interaction.user.id
        active = db.one("SELECT * FROM minister_apps WHERE guild_id = ? AND day = ? AND position = ? AND discord_id = ? "
                        "AND status IN (?, ?)", gid, day, position, uid, STATUS_OPEN, STATUS_DONE)
        if active and active["status"] == STATUS_DONE:
            await interaction.response.send_message(T(f"Du hast für **{position}** an dem Tag schon **{active['slot']} UTC**. "
                                                      f"Erst über 👤 **Meine Slots** zurückziehen.",
                                                      f"You already have **{active['slot']} UTC** for **{position}** that day. "
                                                      f"Withdraw it first via 👤 **My slots**."), ephemeral=True)
            return
        if active:
            db.run("UPDATE minister_apps SET name = ?, fid = ?, alliance = ?, wish = ?, wish_from = ?, wish_to = ?, speedups = ? WHERE id = ?",
                   name, fid, alliance, wish, lo, hi, speed, active["id"])
            app_id = active["id"]
        else:
            app_id = db.run("INSERT INTO minister_apps (guild_id, day, position, discord_id, fid, name, alliance, wish, wish_from, wish_to, "
                            "speedups, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            gid, day, position, uid, fid, name, alliance, wish, lo, hi, speed, STATUS_OPEN, db.now_iso())
        app = db.one("SELECT * FROM minister_apps WHERE id = ?", app_id)
        d = datetime.fromisoformat(day).date()
        await interaction.response.send_message(embed=embed(
            T("✅ Bewerbung abgeschickt", "✅ Application sent"),
            T(f"**{position}** · {day_text(d)} · Wunsch {wish_text(app)} UTC · {speed:g} Tage Beschleuniger\n\n"
              f"Die Leitung teilt dir einen Slot zu – du wirst im Minister-Kanal erwähnt und 5 Min. vorher erinnert."
              + ("\n*(Deine frühere Bewerbung wurde aktualisiert.)*" if active else ""),
              f"**{position}** · {day_text(d)} · wish {wish_text(app)} UTC · {speed:g} days of speed-ups\n\n"
              f"The leaders will assign you a slot – you are mentioned in the minister channel and reminded 5 min before."
              + ("\n*(Your earlier application was updated.)*" if active else "")), GOOD), ephemeral=True)
        await self.post_review(interaction.guild, app_id)
        await self.refresh_board(gid)
        await self.sync_sheet(gid, day)

    async def post_review(self, guild: discord.Guild, app_id: int) -> None:
        app = db.one("SELECT * FROM minister_apps WHERE id = ?", app_id)
        channel = channel_for(guild, "minister_review")
        if channel is None:
            return
        use_guild(guild.id)
        old = None
        if app["review_msg"] and app["review_channel_id"]:
            try:
                old = await self.bot.get_channel(app["review_channel_id"]).fetch_message(app["review_msg"])
            except Exception:
                old = None
        try:
            if old is not None:
                await old.edit(embed=review_embed(app), view=review_view(app_id))
            else:
                msg = await channel.send(embed=review_embed(app), view=review_view(app_id), allowed_mentions=discord.AllowedMentions.none())
                db.run("UPDATE minister_apps SET review_msg = ?, review_channel_id = ? WHERE id = ?", msg.id, channel.id, app_id)
        except discord.HTTPException:
            log_.exception("review message")

    async def _close_review(self, app_id: int) -> None:
        app = db.one("SELECT * FROM minister_apps WHERE id = ?", app_id)
        if not app["review_msg"]:
            return
        use_guild(app["guild_id"])
        try:
            msg = await self.bot.get_channel(app["review_channel_id"]).fetch_message(app["review_msg"])
            await msg.edit(embed=review_embed(app), view=None)
        except Exception:
            pass

    async def assign(self, guild: discord.Guild, app_id: int, slot: str, by: int, announce: bool = True, refresh: bool = True) -> None:
        app = db.one("SELECT * FROM minister_apps WHERE id = ?", app_id)
        gid = guild.id
        db.run("DELETE FROM minister_slots WHERE guild_id = ? AND day = ? AND position = ? AND discord_id = ?",
               gid, app["day"], app["position"], app["discord_id"])
        db.run("INSERT OR REPLACE INTO minister_slots (guild_id, day, position, slot, discord_id, name) VALUES (?, ?, ?, ?, ?, ?)",
               gid, app["day"], app["position"], slot, app["discord_id"], app["name"][:40])
        db.run("UPDATE minister_apps SET status = ?, slot = ?, decided_by = ? WHERE id = ?", STATUS_DONE, slot, by, app_id)
        await self._close_review(app_id)
        if announce:
            await self.announce(guild, app_id)
        if refresh:
            await self.refresh_board(gid)
            await self.sync_sheet(gid, app["day"])

    async def announce(self, guild: discord.Guild, app_id: int) -> None:
        app = db.one("SELECT * FROM minister_apps WHERE id = ?", app_id)
        channel = channel_for(guild, "minister")
        if channel is None:
            return
        use_guild(guild.id)
        minutes = slot_minutes(guild.id)
        day = datetime.fromisoformat(app["day"]).date()
        start = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) + timedelta(minutes=to_min(app["slot"]))
        try:
            await channel.send(T(f"✅ <@{app['discord_id']}> **{app['position']}** · {day_text(day)} · "
                                 f"**{app['slot']}–{slot_end(app['slot'], minutes)} UTC** (bei dir: <t:{int(start.timestamp())}:t>)",
                                 f"✅ <@{app['discord_id']}> **{app['position']}** · {day_text(day)} · "
                                 f"**{app['slot']}–{slot_end(app['slot'], minutes)} UTC** (your time: <t:{int(start.timestamp())}:t>)"),
                               allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False), delete_after=6 * 3600)
        except discord.HTTPException:
            pass

    async def decide(self, guild: discord.Guild, app_id: int, status: str, by) -> None:
        app = db.one("SELECT * FROM minister_apps WHERE id = ?", app_id)
        if app["slot"]:
            db.run("DELETE FROM minister_slots WHERE guild_id = ? AND day = ? AND position = ? AND slot = ? AND discord_id = ?",
                   app["guild_id"], app["day"], app["position"], app["slot"], app["discord_id"])
        db.run("UPDATE minister_apps SET status = ?, decided_by = ? WHERE id = ?", status, by, app_id)
        await self._close_review(app_id)
        await self.refresh_board(guild.id)
        await self.sync_sheet(guild.id, app["day"])

    async def autoplan(self, guild: discord.Guild, day: str, position: str, by: int):
        """Most speed-ups first, each gets the best free slot in their wish time."""
        rows = db.q("SELECT * FROM minister_apps WHERE guild_id = ? AND day = ? AND status = ?" + (" AND position = ?" if position else "")
                    + " ORDER BY speedups DESC, id", guild.id, day, STATUS_OPEN, *([position] if position else []))
        done, full = [], []
        for app in rows:
            slot = best_slot(guild.id, day, app["position"], app["wish_from"], app["wish_to"])
            if slot is None:
                full.append(app)
                continue
            await self.assign(guild, app["id"], slot, by, announce=False, refresh=False)
            done.append((app, slot))
        if done:
            await self.refresh_board(guild.id)
            await self.sync_sheet(guild.id, day)
        # one summary instead of many single messages
        channel = channel_for(guild, "minister")
        if channel is not None and done:
            use_guild(guild.id)
            d = datetime.fromisoformat(day).date()
            lines = [f"`{slot}` **{app['position']}** · <@{app['discord_id']}>" for app, slot in sorted(done, key=lambda x: (x[0]["position"], x[1]))]
            try:
                await channel.send(T(f"📋 **Minister-Plan {day_text(d)} steht** (Spielzeit UTC):\n", f"📋 **Minister plan {day_text(d)} is set** (game time UTC):\n")
                                   + "\n".join(lines)[:1800], allowed_mentions=discord.AllowedMentions(users=True))
            except discord.HTTPException:
                pass
        return done, full

    # ----- board, reminders, sheet -----

    async def post_board(self, guild_id: int, channel: discord.TextChannel) -> None:
        use_guild(guild_id)
        msg = await channel.send(embed=board_embed(guild_id), view=public_panel_view())
        db.run("INSERT OR REPLACE INTO minister_board (guild_id, channel_id, message_id) VALUES (?, ?, ?)", guild_id, channel.id, msg.id)

    async def refresh_board(self, guild_id: int) -> None:
        row = db.one("SELECT * FROM minister_board WHERE guild_id = ?", guild_id)
        if row is None:
            return
        channel = self.bot.get_channel(row["channel_id"])
        if channel is None:
            return
        use_guild(guild_id)
        try:
            msg = await channel.fetch_message(row["message_id"])
            await msg.edit(embed=board_embed(guild_id), view=public_panel_view())
        except discord.NotFound:
            await self.post_board(guild_id, channel)
        except discord.HTTPException:
            pass

    @tasks.loop(seconds=60)
    async def reminders(self):
        now = datetime.now(timezone.utc)
        for board in db.q("SELECT * FROM minister_board"):
            channel = self.bot.get_channel(board["channel_id"])
            if channel is None:
                continue
            gid = board["guild_id"]
            for day in (now.date(), now.date() + timedelta(days=1)):
                for r in db.q("SELECT * FROM minister_slots WHERE guild_id = ? AND day = ?", gid, day.isoformat()):
                    start = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc) + timedelta(minutes=to_min(r["slot"]))
                    if not timedelta(0) < start - now <= timedelta(minutes=5):
                        continue
                    if db.one("SELECT 1 FROM minister_sent WHERE guild_id = ? AND day = ? AND position = ? AND slot = ?",
                              gid, day.isoformat(), r["position"], r["slot"]):
                        continue
                    db.run("INSERT OR IGNORE INTO minister_sent (guild_id, day, position, slot) VALUES (?, ?, ?, ?)",
                           gid, day.isoformat(), r["position"], r["slot"])
                    use_guild(gid)
                    who = f"<@{r['discord_id']}>" if r["discord_id"] else f"**{r['name']}**"
                    try:
                        await channel.send(T(f"⏰ {who} dein Minister-Slot **{r['position']}** startet <t:{int(start.timestamp())}:R> "
                                             f"({r['slot']} UTC) – Beschleuniger bereitlegen!",
                                             f"⏰ {who} your minister slot **{r['position']}** starts <t:{int(start.timestamp())}:R> "
                                             f"({r['slot']} UTC) – get your speed-ups ready!"),
                                           allowed_mentions=discord.AllowedMentions(users=True), delete_after=3600)
                    except discord.HTTPException:
                        pass
        # once a day: board shows the next 7 days, old reminder marks can go
        if now.minute == 1 and now.hour == 0:
            db.run("DELETE FROM minister_sent WHERE day < ?", (now.date() - timedelta(days=2)).isoformat())
            for board in db.q("SELECT guild_id FROM minister_board"):
                await self.refresh_board(board["guild_id"])

    @reminders.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()

    async def sync_sheet(self, guild_id: int, day: str) -> None:
        row = db.one("SELECT url FROM minister_sheet WHERE guild_id = ?", guild_id)
        if row is None or not row["url"]:
            return
        minutes = slot_minutes(guild_id)
        s = db.settings(guild_id)
        slots = db.q("SELECT * FROM minister_slots WHERE guild_id = ? AND day = ? ORDER BY position, slot", guild_id, day)
        apps = db.q("SELECT * FROM minister_apps WHERE guild_id = ? AND day = ? AND status != ? ORDER BY position, speedups DESC",
                    guild_id, day, STATUS_BACK)
        by_user = {(a["position"], a["discord_id"]): a for a in apps}
        payload = {
            "source": "WOS State Bot by FGSeRaser", "state": s["state"], "alliance": s["alliance_tag"], "day": day,
            "weekday": datetime.fromisoformat(day).weekday(),
            "slot_minutes": minutes,
            "plan": [{"position": r["position"], "start": r["slot"], "end": slot_end(r["slot"], minutes), "name": r["name"],
                      "fid": (by_user.get((r["position"], r["discord_id"])) or {"fid": ""})["fid"],
                      "alliance": (by_user.get((r["position"], r["discord_id"])) or {"alliance": ""})["alliance"],
                      "speedups": (by_user.get((r["position"], r["discord_id"])) or {"speedups": 0})["speedups"]} for r in slots],
            "applications": [{"id": a["id"], "position": a["position"], "name": a["name"], "fid": a["fid"], "alliance": a["alliance"],
                              "wish": wish_text(a), "speedups": a["speedups"], "status": a["status"], "slot": a["slot"] or ""}
                             for a in apps],
        }

        async def send():
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                    async with session.post(row["url"], json=payload) as resp:
                        if resp.status >= 400:
                            log_.warning("Sheet-Sync: HTTP %s", resp.status)
            except Exception as error:
                log_.warning("Sheet-Sync fehlgeschlagen: %s", error)

        asyncio.create_task(send())

    async def show_mine(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild.id
        today = datetime.now(timezone.utc).date().isoformat()
        rows = db.q("SELECT * FROM minister_apps WHERE guild_id = ? AND discord_id = ? AND day >= ? AND status IN (?, ?) ORDER BY day, position",
                    gid, interaction.user.id, today, STATUS_OPEN, STATUS_DONE)
        if not rows:
            await interaction.response.send_message(T("Du hast gerade keine Bewerbungen oder Slots. Drück 🏛️ **Bewerben**.",
                                                      "You have no applications or slots right now. Press 🏛️ **Apply**."), ephemeral=True)
            return
        minutes = slot_minutes(gid)
        lines = []
        for r in rows:
            d = datetime.fromisoformat(r["day"]).date()
            if r["slot"]:
                start = datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc) + timedelta(minutes=to_min(r["slot"]))
                lines.append(f"✅ **{r['position']}** · {day_text(d)} · **{r['slot']}–{slot_end(r['slot'], minutes)} UTC** (<t:{int(start.timestamp())}:t>)")
            else:
                lines.append(T(f"⏳ **{r['position']}** · {day_text(d)} · Wunsch {wish_text(r)} – noch nicht zugeteilt",
                               f"⏳ **{r['position']}** · {day_text(d)} · wish {wish_text(r)} – not assigned yet"))
        await interaction.response.send_message(embed=embed(T("👤 Meine Minister-Slots", "👤 My minister slots"), "\n".join(lines)),
                                                view=WithdrawView(rows), ephemeral=True)

    # ----- slash commands -----

    group = app_commands.Group(name="minister", description="Minister-/Buff-Zeiten buchen (Spielzeit UTC)", guild_only=True)

    @group.command(name="buchen", description="Zeitslot für einen Minister-Posten buchen")
    @app_commands.autocomplete(posten=position_autocomplete)
    @app_commands.describe(tag="heute · morgen · 26.10.2026", posten="z. B. Bau, Forschung, Training",
                           zeit="Spielzeit UTC, z. B. 14:30", name="Name im Spiel (Standard: dein Mitgliedsname)",
                           fuer="Für jemand anderen buchen (nur Leiter)")
    async def book(self, interaction: discord.Interaction, tag: str, posten: str, zeit: str, name: str = "",
                   fuer: discord.Member = None):
        gid = interaction.guild.id
        if posten not in positions(gid):
            await interaction.response.send_message(T(f"Unbekannter Posten. Verfügbar: {', '.join(positions(gid))}",
                                                      f"Unknown position. Available: {', '.join(positions(gid))}"), ephemeral=True)
            return
        if fuer and fuer.id != interaction.user.id and not is_admin(interaction.user, gid):
            await interaction.response.send_message(T("⛔ Für andere buchen dürfen nur Leiter.", "⛔ Only leaders can book for others."),
                                                    ephemeral=True)
            return
        user = fuer or interaction.user
        day = parse_day(tag, timezone.utc)
        minutes = slot_minutes(gid)
        slot = slot_of(zeit, minutes)
        if not name:
            m = db.one("SELECT name FROM members WHERE guild_id = ? AND discord_id = ? AND active = 1", gid, user.id)
            name = m["name"] if m else user.display_name
        taken = db.one("SELECT * FROM minister_slots WHERE guild_id = ? AND day = ? AND position = ? AND slot = ?",
                       gid, day.isoformat(), posten, slot)
        if taken and taken["discord_id"] != user.id:
            await interaction.response.send_message(T(f"❌ {slot} UTC ist schon von **{taken['name']}** belegt.",
                                                      f"❌ {slot} UTC is already taken by **{taken['name']}**."), ephemeral=True)
            return
        mine = db.one("SELECT slot FROM minister_slots WHERE guild_id = ? AND day = ? AND position = ? AND discord_id = ?",
                      gid, day.isoformat(), posten, user.id)
        if mine and mine["slot"] != slot and not is_admin(interaction.user, gid):
            await interaction.response.send_message(T(f"Du hast für {posten} schon {mine['slot']} UTC. Erst `/minister freigeben`.",
                                                      f"You already have {mine['slot']} UTC for {posten}. Use `/minister release` first."),
                                                    ephemeral=True)
            return
        db.run("INSERT OR REPLACE INTO minister_slots (guild_id, day, position, slot, discord_id, name) VALUES (?, ?, ?, ?, ?, ?)",
               gid, day.isoformat(), posten, slot, user.id, name[:40])
        await interaction.response.send_message(embed=embed(
            T("✅ Gebucht", "✅ Booked"),
            f"**{posten}** · {day_text(day)} · **{slot}–{slot_end(slot, minutes)} UTC**\n{T('für', 'for')} {name}", GOOD))
        await self.refresh_board(gid)
        await self.sync_sheet(gid, day.isoformat())

    @group.command(name="plan", description="Alle Buchungen eines Tages")
    @app_commands.describe(tag="heute · morgen · 26.10.2026", posten="Nur ein Posten")
    @app_commands.autocomplete(posten=position_autocomplete)
    async def plan(self, interaction: discord.Interaction, tag: str = "", posten: str = ""):
        await interaction.response.send_message(embed=plan_embed(interaction.guild.id, parse_day(tag, timezone.utc), posten))

    @group.command(name="freigeben", description="Gebuchten Slot wieder freigeben")
    @app_commands.describe(tag="heute · morgen · 26.10.2026", posten="Der Posten", zeit="Spielzeit UTC, z. B. 14:30")
    @app_commands.autocomplete(posten=position_autocomplete)
    async def release(self, interaction: discord.Interaction, tag: str, posten: str, zeit: str):
        gid = interaction.guild.id
        day = parse_day(tag, timezone.utc)
        slot = slot_of(zeit, slot_minutes(gid))
        row = db.one("SELECT * FROM minister_slots WHERE guild_id = ? AND day = ? AND position = ? AND slot = ?",
                     gid, day.isoformat(), posten, slot)
        if not row:
            await interaction.response.send_message(T("Dieser Slot ist nicht gebucht.", "This slot is not booked."), ephemeral=True)
            return
        if row["discord_id"] != interaction.user.id and not is_admin(interaction.user, gid):
            await interaction.response.send_message(T("⛔ Nur eigene Buchungen (oder Leiter).", "⛔ Only your own bookings (or leaders)."),
                                                    ephemeral=True)
            return
        db.run("DELETE FROM minister_slots WHERE guild_id = ? AND day = ? AND position = ? AND slot = ?",
               gid, day.isoformat(), posten, slot)
        db.run("UPDATE minister_apps SET status = ? WHERE guild_id = ? AND day = ? AND position = ? AND slot = ? AND status = ?",
               STATUS_BACK, gid, day.isoformat(), posten, slot, STATUS_DONE)
        await interaction.response.send_message(T(f"🔓 {posten} · {day_text(day)} · {slot} UTC ist wieder frei.",
                                                  f"🔓 {posten} · {day_text(day)} · {slot} UTC is free again."), ephemeral=True)
        await self.refresh_board(gid)
        await self.sync_sheet(gid, day.isoformat())

    @group.command(name="leeren", description="Alle Buchungen eines Tages löschen (Leiter)")
    @app_commands.describe(tag="heute · morgen · 26.10.2026")
    async def clear(self, interaction: discord.Interaction, tag: str):
        if not await require_admin(interaction):
            return
        gid = interaction.guild.id
        day = parse_day(tag, timezone.utc)
        db.run("DELETE FROM minister_slots WHERE guild_id = ? AND day = ?", gid, day.isoformat())
        db.run("UPDATE minister_apps SET status = ?, slot = NULL WHERE guild_id = ? AND day = ? AND status = ?",
               STATUS_OPEN, gid, day.isoformat(), STATUS_DONE)
        await interaction.response.send_message(T(f"🗑️ Alle Buchungen vom {day_text(day)} gelöscht. Bewerbungen sind wieder offen.",
                                                  f"🗑️ All bookings of {day_text(day)} deleted. Applications are open again."), ephemeral=True)
        await self.refresh_board(gid)
        await self.sync_sheet(gid, day.isoformat())

    @group.command(name="posten", description="Posten und Slot-Länge festlegen (Leiter)")
    @app_commands.describe(liste="Mit Komma getrennt, z. B. Bau,Forschung,Training,Vizepräsident", minuten="Länge eines Slots")
    @app_commands.choices(minuten=[app_commands.Choice(name=f"{m} Minuten", value=m) for m in (15, 20, 30, 60)])
    async def configure(self, interaction: discord.Interaction, liste: str, minuten: app_commands.Choice[int] = None):
        if not await require_admin(interaction):
            return
        items = [p.strip()[:25] for p in liste.split(",") if p.strip()][:10]
        if not items:
            await interaction.response.send_message(T("Mindestens einen Posten angeben.", "Give at least one position."), ephemeral=True)
            return
        gid = interaction.guild.id
        db.set_setting(gid, "minister_positions", ",".join(items))
        if minuten:
            db.set_setting(gid, "minister_slot_minutes", minuten.value)
        mins = slot_minutes(gid)
        await interaction.response.send_message(embed=embed(T("🏛️ Posten gespeichert", "🏛️ Positions saved"),
                                                            f"{', '.join(items)}\n" + T(f"Slots à {mins} Min.", f"Slots of {mins} min"),
                                                            WARN if minuten else GOOD), ephemeral=True)
        await self.refresh_board(gid)

    @group.command(name="autoplan", description="Alle offenen Bewerbungen eines Tages automatisch einteilen (Leiter)")
    @app_commands.describe(tag="heute · morgen · 26.10.2026", posten="Nur ein Posten (Standard: alle)")
    @app_commands.autocomplete(posten=position_autocomplete)
    async def auto(self, interaction: discord.Interaction, tag: str, posten: str = ""):
        if not await require_admin(interaction):
            return
        day = parse_day(tag, timezone.utc)
        await interaction.response.defer(ephemeral=True, thinking=True)
        done, full = await self.autoplan(interaction.guild, day.isoformat(), posten, interaction.user.id)
        use_user(interaction)
        text = T(f"**{len(done)}** eingeteilt (meiste Beschleuniger zuerst, Wunschzeit wenn frei).",
                 f"**{len(done)}** assigned (most speed-ups first, wish time when free).")
        if full:
            text += T(f"\n⚠️ Kein Platz mehr für: ", f"\n⚠️ No room left for: ") + ", ".join(f"{a['name']} ({a['position']})" for a in full)
        if not done and not full:
            text = T("Keine offenen Bewerbungen für den Tag.", "No pending applications for that day.")
        await interaction.followup.send(embed=embed(T(f"📋 Autoplan {day_text(day)}", f"📋 Autoplan {day_text(day)}"), text, GOOD),
                                        ephemeral=True)

    @group.command(name="bewerbungen", description="Alle Bewerbungen eines Tages als Liste (Leiter)")
    @app_commands.describe(tag="heute · morgen · 26.10.2026")
    async def applications(self, interaction: discord.Interaction, tag: str = ""):
        if not await require_admin(interaction):
            return
        day = parse_day(tag, timezone.utc)
        rows = db.q("SELECT * FROM minister_apps WHERE guild_id = ? AND day = ? AND status != ? ORDER BY position, speedups DESC",
                    interaction.guild.id, day.isoformat(), STATUS_BACK)
        if not rows:
            await interaction.response.send_message(T("Keine Bewerbungen für den Tag.", "No applications for that day."), ephemeral=True)
            return
        icon = {STATUS_OPEN: "⏳", STATUS_DONE: "✅", STATUS_NO: "❌"}
        data = [(icon.get(r["status"], "?"), r["position"][:10], (r["alliance"] or "")[:4], r["name"], f"{r['speedups']:g}d",
                 r["slot"] or wish_text(r)) for r in rows]
        await interaction.response.send_message(embed=embed(T(f"🏛️ Bewerbungen {day_text(day)}", f"🏛️ Applications {day_text(day)}"),
                                                            table(data, [2, 10, 4, 16, 6, 11])[:4000]), ephemeral=True)

    @group.command(name="panel", description="Minister-Plan mit Bewerben-Knopf hier posten (Leiter)")
    async def panel(self, interaction: discord.Interaction):
        if not await require_admin(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        old = db.one("SELECT * FROM minister_board WHERE guild_id = ?", interaction.guild.id)
        await self.post_board(interaction.guild.id, interaction.channel)
        if old:
            try:
                msg = await self.bot.get_channel(old["channel_id"]).fetch_message(old["message_id"])
                await msg.delete()
            except Exception:
                pass
        use_user(interaction)
        await interaction.followup.send(T("✅ Minister-Plan gepostet – er aktualisiert sich ab jetzt von selbst.",
                                          "✅ Minister plan posted – it updates by itself from now on."), ephemeral=True)

    @group.command(name="sheet", description="Google Sheet verbinden: jede Änderung wird automatisch eingetragen (Leiter)")
    @app_commands.describe(url="Web-App-Adresse aus Google Apps Script (leer lassen = aus)")
    async def sheet(self, interaction: discord.Interaction, url: str = ""):
        if not await require_admin(interaction):
            return
        url = url.strip()
        if url and not re.match(r"^https://script\.google(usercontent)?\.com/", url):
            await interaction.response.send_message(T("Das muss die Web-App-Adresse aus Apps Script sein (https://script.google.com/macros/s/…/exec).",
                                                      "This has to be the web app URL from Apps Script (https://script.google.com/macros/s/…/exec)."),
                                                    ephemeral=True)
            return
        db.run("INSERT OR REPLACE INTO minister_sheet (guild_id, url) VALUES (?, ?)", interaction.guild.id, url)
        if url:
            for d in next_days(15):
                await self.sync_sheet(interaction.guild.id, d.isoformat())
        await interaction.response.send_message(
            T("✅ Sheet verbunden – die nächsten 2 Wochen werden jetzt eingetragen, danach jede Änderung sofort." if url else "Sheet-Sync ist aus.",
              "✅ Sheet connected – the next 2 weeks are being written now, then every change right away." if url else "Sheet sync is off."),
            ephemeral=True)
        await log(self.bot, interaction.guild.id, f"🏛️ Minister-Sheet {'verbunden' if url else 'getrennt'} von {interaction.user.mention}",
                  f"🏛️ Minister sheet {'connected' if url else 'disconnected'} by {interaction.user.mention}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Minister(bot))

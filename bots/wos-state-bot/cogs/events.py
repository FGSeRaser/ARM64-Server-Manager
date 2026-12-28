"""
Events that run by themselves: reminder with poll → start ping → "over" message → (bear trap) screenshot is read automatically.
All times are game time (UTC); Discord shows them to everybody in their own time zone.
"""
import logging
import math
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

from core import db
from core.i18n import T, use_guild, pick, guild_lang
from core.util import (embed, require_admin, parse_local_datetime, parse_duration, duration_text, utcnow, to_iso, from_iso, ts,
                       when_text, GOOD, WARN, COLOR)
from cogs.attendance import create_session, poll_embed, poll_view, poll_counts, with_poll

# key -> (hours, German, English)
REPEATS = {
    "einmalig": (0, "einmalig", "once"),
    "täglich": (24, "täglich", "daily"),
    "alle 2 Tage": (48, "alle 2 Tage", "every 2 days"),
    "wöchentlich": (168, "wöchentlich", "weekly"),
    "alle 2 Wochen": (336, "alle 2 Wochen", "every 2 weeks"),
    "alle 4 Wochen": (672, "alle 4 Wochen", "every 4 weeks"),
}

# key -> settings of the preset
PRESETS = {
    "Bärenfalle 1": dict(repeat="alle 2 Tage", de="Bärenfalle 1", en="Bear Trap 1", duration=30, poll=True, trap=1,
                         note_de="🐻 Truppen heilen, Helden prüfen, alle Rallys füllen!", note_en="🐻 Heal troops, check heroes, fill every rally!"),
    "Bärenfalle 2": dict(repeat="alle 2 Tage", de="Bärenfalle 2", en="Bear Trap 2", duration=30, poll=True, trap=2,
                         note_de="🐻 Zweite Falle – alle Rallys füllen!", note_en="🐻 Second trap – fill every rally!"),
    "Foundry Battle": dict(repeat="wöchentlich", de="Foundry Battle", en="Foundry Battle", duration=0, poll=True, trap=0,
                           note_de="🏭 Anmeldung und Aufstellung prüfen.", note_en="🏭 Check sign-up and line-up."),
    "Canyon Clash": dict(repeat="wöchentlich", de="Canyon Clash", en="Canyon Clash", duration=0, poll=True, trap=0,
                         note_de="🏜️ Teams einteilen, Fuel bereithalten.", note_en="🏜️ Assign teams, keep fuel ready."),
    "Crazy Joe": dict(repeat="einmalig", de="Crazy Joe", en="Crazy Joe", duration=0, poll=True, trap=0,
                      note_de="🧟 Verstärkt euch gegenseitig, alle online sein!", note_en="🧟 Reinforce each other, everyone be online!"),
    "SvS (State vs State)": dict(repeat="einmalig", de="SvS", en="SvS", duration=0, poll=True, trap=0,
                                 note_de="⚔️ Schilde an, Ressourcen sichern, Teleport bereit.", note_en="⚔️ Shields up, protect resources, teleport ready."),
    "Allianz-Mobilisierung": dict(repeat="einmalig", de="Allianz-Mobilisierung", en="Alliance Mobilization", duration=0, poll=False, trap=0,
                                  note_de="📋 Aufgaben abholen und erledigen.", note_en="📋 Pick up and finish your tasks."),
    "Tagesreset (00:00 UTC)": dict(repeat="täglich", de="Tagesreset", en="Daily reset", duration=0, poll=False, trap=0,
                                   note_de="🔄 Täglicher Reset: Truhen, Missionen, Arena.", note_en="🔄 Daily reset: chests, missions, arena."),
}
TRAPS = [app_commands.Choice(name="Keine", value=0), app_commands.Choice(name="Falle 1", value=1), app_commands.Choice(name="Falle 2", value=2)]
POLL_MINUTES_WITHOUT_END = 60      # a poll without a set duration closes 60 min after the start
BEAR_SCREENSHOT_HOURS = 6          # how long after the end a posted screenshot is read automatically

log_ = logging.getLogger("events")


def repeat_text(hours: int) -> str:
    for h, de, en in REPEATS.values():
        if h == hours:
            return T(de, en)
    return T(f"alle {hours} h", f"every {hours} h")


def alert_list(text: str):
    return [int(x) for x in (text or "0").split(",") if x.strip().isdigit()]


def occurrences(row, now):
    """The occurrence that is coming up (or just started) and the one before."""
    first = from_iso(row["first_utc"])
    period = row["repeat_hours"]
    if not period:
        return [first]
    span = timedelta(hours=period)
    ahead = timedelta(minutes=max(alert_list(row["alert_minutes"]) + [0]))
    n = max(math.floor((now + ahead - first) / span), 0)
    return [first + span * k for k in (n - 1, n) if k >= 0]


def next_occurrence(row, now):
    first = from_iso(row["first_utc"])
    period = row["repeat_hours"]
    if not period:
        return first if first >= now else None
    span = timedelta(hours=period)
    if first >= now:
        return first
    return first + span * math.ceil((now - first) / span)


def extras_text(row) -> str:
    parts = []
    if row["duration_minutes"]:
        parts.append(f"⏱️ {duration_text(row['duration_minutes'])}")
    if row["auto_poll"]:
        parts.append(T("📋 Umfrage", "📋 poll"))
    if row["bear_trap"]:
        parts.append(T(f"📸 Bär-Auswertung (Falle {row['bear_trap']})", f"📸 bear results (trap {row['bear_trap']})"))
    return " · ".join(parts)


def calendar_entries(guild_id: int, now, days: int = 14):
    """Ongoing and upcoming occurrences (daily events separately)."""
    entries, daily = [], []
    horizon = now + timedelta(days=days)
    for row in db.q("SELECT * FROM events WHERE guild_id = ? AND active = 1", guild_id):
        dur = timedelta(minutes=row["duration_minutes"] or 0)
        if row["repeat_hours"] == 24:
            daily.append(row)
            continue
        first, period = from_iso(row["first_utc"]), row["repeat_hours"]
        if not period:
            starts = [first]
        else:
            span = timedelta(hours=period)
            k = max(0, math.floor((now - dur - first) / span))
            starts, s = [], first + span * k
            while s <= horizon and len(starts) < 8:
                starts.append(s)
                s += span
        for s in starts:
            end = s + dur if dur else None
            if (end or s) < now or s > horizon:
                continue
            entries.append((s, end, row))
    entries.sort(key=lambda x: x[0])
    return entries[:20], daily


def calendar_embed(guild_id: int) -> discord.Embed:
    """The event calendar in the active language (server language for the channel message)."""
    from core import guides
    now = utcnow()
    entries, daily = calendar_entries(guild_id, now)
    lines = []
    for start, end, row in entries:
        key = guides.for_event(row["name"])
        icon = guides.GUIDES[key][0] if key else "📌"
        if end and start <= now < end:
            lines.append(f"🟢 **{row['name']}** – " + T("läuft gerade", "running now") + " · " +
                         T("endet", "ends") + f" {ts(end, 'R')} ({when_text(end, 'f')})")
        else:
            extra = f" · ⏱️ {duration_text(row['duration_minutes'])}" if row["duration_minutes"] else ""
            lines.append(f"{icon} **{row['name']}** – {when_text(start, 'f')} · {ts(start, 'R')}{extra}")
    if daily:
        lines.append("")
        lines.append("🔄 " + T("Täglich: ", "Daily: ") + ", ".join(
            f"{r['name']} ({from_iso(r['first_utc']).strftime('%H:%M')} UTC)" for r in daily))
    text = "\n".join(lines) if lines else T("Noch keine Events eingetragen. Leiter: `/event vorlage` oder `/event neu`.",
                                             "No events yet. Leaders: `/event preset` or `/event new`.")
    e = embed(T("📅 Event-Kalender – nächste 14 Tage", "📅 Event calendar – next 14 days"), text[:4000], COLOR)
    e.add_field(name="\u200b", value=T(f"Aktualisiert {ts(now, 'R')} · Zeiten: Spielzeit (UTC) + deine Zeit",
                                         f"Updated {ts(now, 'R')} · times: game time (UTC) + your time"), inline=False)
    return e


async def event_autocomplete(interaction: discord.Interaction, current: str):
    rows = db.q("SELECT id, name, active FROM events WHERE guild_id = ? ORDER BY name", interaction.guild.id)
    return [app_commands.Choice(name=f"#{r['id']} {r['name']}" + ("" if r["active"] else T(" (pausiert)", " (paused)")), value=r["id"])
            for r in rows if current.lower() in r["name"].lower()][:25]


class Events(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.ticks = 0
        self.dirty = set()          # servers whose calendar must be refreshed now
        self.loop.start()

    async def cog_unload(self):
        self.loop.cancel()

    group = app_commands.Group(name="event", description="Event-Erinnerungen", guild_only=True)

    def _create(self, interaction, name, when, repeat_key, alerts, role, channel, note,
                duration: int = 0, poll: bool = False, trap: int = 0) -> discord.Embed:
        minutes = sorted({max(0, int(x)) for x in alerts.replace(";", ",").split(",") if x.strip().isdigit()}, reverse=True) or [0]
        settings = db.settings(interaction.guild.id)
        channel_id = channel.id if channel else (settings["reminder_channel_id"] or interaction.channel.id)
        role_id = role.id if role else settings["event_role_id"]
        self.dirty.add(interaction.guild.id)
        event_id = db.run("INSERT INTO events (guild_id, name, first_utc, repeat_hours, alert_minutes, role_id, channel_id, note, created_by, "
                          "duration_minutes, auto_poll, bear_trap) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          interaction.guild.id, name[:60], to_iso(when), REPEATS[repeat_key][0], ",".join(map(str, minutes)), role_id,
                          channel_id, (note or "")[:300], interaction.user.id, max(0, duration), 1 if poll else 0, trap)
        row = db.one("SELECT * FROM events WHERE id = ?", event_id)
        alerts_text = ", ".join(T(f"{m} Min. vorher", f"{m} min before") if m else T("beim Start", "at start") for m in minutes)
        text = (f"**{name}** · #{event_id}\n"
                + T("Nächster Start: ", "Next start: ") + when_text(when, "f") + f" ({ts(when, 'R')})\n"
                + T("Wiederholung: ", "Repeats: ") + repeat_text(REPEATS[repeat_key][0]) + "\n"
                + T("Erinnerung: ", "Reminder: ") + alerts_text + "\n"
                + T("Kanal: ", "Channel: ") + f"<#{channel_id}>" + (f" · {T('Rolle', 'Role')}: <@&{role_id}>" if role_id else ""))
        if extras_text(row):
            text += "\n" + extras_text(row)
        if poll:
            text += T("\n\nDie Umfrage kommt automatisch mit der ersten Erinnerung und schließt sich zum Ende.",
                      "\n\nThe poll comes automatically with the first reminder and closes at the end.")
        if trap:
            text += T("\nNach dem Ende einfach den Screenshot der Schadensrangliste in den Kanal posten – der Bot liest ihn selbst ein.",
                      "\nAfter the end just post the screenshot of the damage ranking in the channel – the bot reads it by itself.")
        return embed(T("⏰ Event angelegt", "⏰ Event created"), text, GOOD)

    @group.command(name="neu", description="Neues Event mit Erinnerung")
    @app_commands.describe(name="Name des Events", start="Start in Spielzeit (UTC): 20:30 · morgen 20:30 · 26.10.2026 20:30 · in 30",
                           wiederholung="Wie oft", vorwarnung="Minuten vorher, mit Komma: 30,10,0",
                           dauer="Wie lange es läuft: 30 · 2h · 3d – dann kommt eine Ende-Nachricht",
                           umfrage="Automatische Umfrage: wer ist dabei?", baerenfalle="Bär-Auswertung per Screenshot nach dem Ende",
                           rolle="Wer erwähnt wird", kanal="Wo erinnert wird", notiz="Text in der Erinnerung")
    @app_commands.choices(wiederholung=[app_commands.Choice(name=k, value=k) for k in REPEATS], baerenfalle=TRAPS)
    async def new(self, interaction: discord.Interaction, name: str, start: str,
                  wiederholung: app_commands.Choice[str] = None, vorwarnung: str = "30,10,0",
                  dauer: str = "", umfrage: bool = False, baerenfalle: app_commands.Choice[int] = None,
                  rolle: discord.Role = None, kanal: discord.TextChannel = None, notiz: str = ""):
        if not await require_admin(interaction):
            return
        when = parse_local_datetime(start)
        repeat = wiederholung.value if wiederholung else "einmalig"
        trap = baerenfalle.value if baerenfalle else 0
        await interaction.response.send_message(embed=self._create(interaction, name, when, repeat, vorwarnung, rolle, kanal, notiz,
                                                                   parse_duration(dauer) or (30 if trap else 0), umfrage or bool(trap), trap))

    @group.command(name="vorlage", description="Typisches Whiteout-Event schnell anlegen")
    @app_commands.describe(event="Welches Event", start="Nächster Start in Spielzeit (UTC). Beim Tagesreset leer lassen.",
                           wiederholung="Abweichende Wiederholung (sonst Vorschlag der Vorlage)",
                           vorwarnung="Minuten vorher, mit Komma: 30,10,0", dauer="Dauer: 30 · 2h · 3d (sonst Vorschlag der Vorlage)",
                           rolle="Wer erwähnt wird", kanal="Wo erinnert wird")
    @app_commands.choices(event=[app_commands.Choice(name=k, value=k) for k in PRESETS],
                          wiederholung=[app_commands.Choice(name=k, value=k) for k in REPEATS])
    async def preset(self, interaction: discord.Interaction, event: app_commands.Choice[str], start: str = "",
                     wiederholung: app_commands.Choice[str] = None, vorwarnung: str = "30,10,0",
                     dauer: str = "", rolle: discord.Role = None, kanal: discord.TextChannel = None):
        if not await require_admin(interaction):
            return
        p = PRESETS[event.value]
        repeat = wiederholung.value if wiederholung else p["repeat"]
        if event.value.startswith("Tagesreset") and not start:
            when = utcnow().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        elif start:
            when = parse_local_datetime(start)
        else:
            await interaction.response.send_message(T("Bitte `start` in Spielzeit angeben, z. B. `20:30` oder `morgen 20:30`.",
                                                      "Please give a `start` in game time, e.g. `20:30` or `tomorrow 20:30`."), ephemeral=True)
            return
        # Name and note are saved in the server language (they appear in the public reminders)
        lang = guild_lang(interaction.guild.id)
        duration = parse_duration(dauer) if str(dauer or "").strip() else p["duration"]
        await interaction.response.send_message(embed=self._create(
            interaction, pick(lang, p["de"], p["en"]), when, repeat, vorwarnung, rolle, kanal, pick(lang, p["note_de"], p["note_en"]),
            duration, p["poll"], p["trap"]))

    @group.command(name="liste", description="Alle Events mit nächstem Termin")
    async def list_(self, interaction: discord.Interaction):
        now = utcnow()
        items = [(next_occurrence(r, now), r) for r in db.q("SELECT * FROM events WHERE guild_id = ?", interaction.guild.id)]
        items.sort(key=lambda x: (x[0] is None, x[0] or now))
        if not items:
            await interaction.response.send_message(T("Keine Events. `/event vorlage` oder `/event neu`.",
                                                      "No events. `/event preset` or `/event new`."), ephemeral=True)
            return
        lines = []
        for nxt, r in items:
            status = "" if r["active"] else " ⏸️"
            when = f"{when_text(nxt, 'f')} · {ts(nxt, 'R')}" if nxt else T("vorbei", "over")
            extra = extras_text(r)
            lines.append(f"**#{r['id']} {r['name']}**{status}\n{when} · {repeat_text(r['repeat_hours'])}" + (f"\n{extra}" if extra else ""))
        await interaction.response.send_message(embed=embed("⏰ Events", "\n\n".join(lines)[:4000]))

    @group.command(name="loeschen", description="Event löschen")
    @app_commands.describe(event="Das Event")
    @app_commands.autocomplete(event=event_autocomplete)
    async def delete(self, interaction: discord.Interaction, event: int):
        if not await require_admin(interaction):
            return
        db.run("DELETE FROM events WHERE id = ? AND guild_id = ?", event, interaction.guild.id)
        self.dirty.add(interaction.guild.id)
        await interaction.response.send_message(T(f"🗑️ Event #{event} gelöscht.", f"🗑️ Event #{event} deleted."), ephemeral=True)

    @group.command(name="pause", description="Event pausieren oder fortsetzen")
    @app_commands.describe(event="Das Event", aktiv="An = Erinnerungen laufen, aus = pausiert")
    @app_commands.autocomplete(event=event_autocomplete)
    async def pause(self, interaction: discord.Interaction, event: int, aktiv: bool):
        if not await require_admin(interaction):
            return
        db.run("UPDATE events SET active = ? WHERE id = ? AND guild_id = ?", 1 if aktiv else 0, event, interaction.guild.id)
        self.dirty.add(interaction.guild.id)
        await interaction.response.send_message(
            T(f"Event #{event} ist jetzt aktiv.", f"Event #{event} is active now.") if aktiv else
            T(f"Event #{event} ist jetzt pausiert.", f"Event #{event} is paused now."), ephemeral=True)

    @group.command(name="verschieben", description="Nächsten Start ändern (Wiederholung läuft ab da weiter)")
    @app_commands.describe(event="Das Event", start="Neuer Start in Spielzeit (UTC)")
    @app_commands.autocomplete(event=event_autocomplete)
    async def move(self, interaction: discord.Interaction, event: int, start: str):
        if not await require_admin(interaction):
            return
        when = parse_local_datetime(start)
        db.run("UPDATE events SET first_utc = ? WHERE id = ? AND guild_id = ?", to_iso(when), event, interaction.guild.id)
        self.dirty.add(interaction.guild.id)
        await interaction.response.send_message(T(f"⏰ Event #{event}: nächster Start ", f"⏰ Event #{event}: next start ")
                                                + when_text(when, "f"), ephemeral=True)

    @app_commands.command(name="spielzeit", description="Aktuelle Spielzeit (UTC) und nächster Tagesreset")
    async def game_time(self, interaction: discord.Interaction):
        now = utcnow()
        reset = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        await interaction.response.send_message(embed=embed(
            T("🕒 Spielzeit", "🕒 Game time"),
            T(f"**Jetzt:** {when_text(now)}\n**Tagesreset:** {ts(reset, 'R')} ({when_text(reset)})\n\n"
              "Alle Zeiten gibst du beim Bot in Spielzeit (UTC) ein. Discord zeigt sie jedem automatisch in seiner eigenen Zeit an.",
              f"**Now:** {when_text(now)}\n**Daily reset:** {ts(reset, 'R')} ({when_text(reset)})\n\n"
              "You always type times in game time (UTC). Discord shows them to everyone in their own time automatically.")),
            ephemeral=True)

    # ---------- The automatic run of an event ----------

    def get_run(self, row, occ):
        return db.one("SELECT * FROM event_runs WHERE event_id = ? AND occurrence = ?", row["id"], to_iso(occ))

    def ensure_run(self, row, occ):
        db.run("INSERT OR IGNORE INTO event_runs (event_id, guild_id, occurrence, channel_id, bear_trap) VALUES (?, ?, ?, ?, ?)",
               row["id"], row["guild_id"], to_iso(occ), row["channel_id"], row["bear_trap"] or 0)
        return self.get_run(row, occ)

    @tasks.loop(seconds=30)
    async def loop(self):
        now = utcnow()
        for row in db.q("SELECT * FROM events WHERE active = 1"):
            try:
                await self.check_event(row, now)
            except Exception:
                log_.exception("Event %s", row["id"])
        db.run("DELETE FROM event_alerts WHERE occurrence < ?", to_iso(now - timedelta(days=3)))
        # Calendar message: every 10 minutes, or right away after a change
        self.ticks += 1
        due = self.ticks % 20 == 1
        for row in db.q("SELECT guild_id FROM guild_settings WHERE calendar_channel_id IS NOT NULL"):
            if due or row["guild_id"] in self.dirty:
                try:
                    await self.update_calendar(row["guild_id"])
                except Exception:
                    log_.exception("Kalender %s", row["guild_id"])
        self.dirty.clear()

    async def update_calendar(self, guild_id: int) -> None:
        s = db.settings(guild_id)
        channel = self.bot.get_channel(s["calendar_channel_id"]) if s["calendar_channel_id"] else None
        if channel is None:
            return
        use_guild(guild_id)
        e = calendar_embed(guild_id)
        if s["calendar_message_id"]:
            try:
                await channel.get_partial_message(s["calendar_message_id"]).edit(embed=e)
                return
            except discord.NotFound:
                pass
            except discord.HTTPException:
                return
        msg = await channel.send(embed=e)
        db.set_setting(guild_id, "calendar_message_id", msg.id)

    @group.command(name="kalender", description="Was wann startet – die nächsten 14 Tage")
    async def calendar(self, interaction: discord.Interaction):
        await interaction.response.send_message(embed=calendar_embed(interaction.guild.id), ephemeral=True)

    async def check_event(self, row, now) -> None:
        for occ in occurrences(row, now):
            for minutes in alert_list(row["alert_minutes"]):
                due = occ - timedelta(minutes=minutes)
                if not (due <= now < due + timedelta(minutes=10)):
                    continue
                key = to_iso(occ)
                if db.one("SELECT 1 FROM event_alerts WHERE event_id = ? AND occurrence = ? AND minutes = ?", row["id"], key, minutes):
                    continue
                db.run("INSERT OR IGNORE INTO event_alerts (event_id, occurrence, minutes) VALUES (?, ?, ?)", row["id"], key, minutes)
                await self.send_alert(row, occ, minutes)
            run = self.get_run(row, occ)
            if run and not run["ended"]:
                end = occ + timedelta(minutes=row["duration_minutes"] or POLL_MINUTES_WITHOUT_END)
                if now >= end:
                    await self.finish(row, run, occ, late=now > end + timedelta(hours=3))

    async def send_alert(self, row, occ, minutes: int) -> None:
        channel = self.bot.get_channel(row["channel_id"]) if row["channel_id"] else None
        if channel is None:
            return
        use_guild(row["guild_id"])
        run = self.ensure_run(row, occ)
        ping = f"<@&{row['role_id']}>" if row["role_id"] else None
        if minutes > 0:
            title = f"⏰ {row['name']} – " + T(f"noch {minutes} Min.", f"{minutes} min to go")
        else:
            title = f"🚀 {row['name']} – " + T("JETZT!", "NOW!")
        text = "Start: " + when_text(occ) + (f" ({ts(occ, 'R')})" if minutes else "")
        if row["duration_minutes"]:
            end = occ + timedelta(minutes=row["duration_minutes"])
            text += f"\n{T('Ende', 'End')}: " + when_text(end)
        if row["note"]:
            text += f"\n\n{row['note']}"
        from core import guides
        guide_key = guides.for_event(row["name"])
        guide_channel = guides.channel_of(row["guild_id"], guide_key) if guide_key else None
        if guide_channel:
            text += f"\n📘 Guide: <#{guide_channel}>"
        embeds, view = [embed(title, text)], None
        if row["auto_poll"] and not run["poll_session_id"]:
            sid = create_session(row["guild_id"], row["name"], occ.date(), row["channel_id"])
            embeds.append(poll_embed(db.one("SELECT * FROM attendance_sessions WHERE id = ?", sid)))
            view = poll_view(sid)
            db.run("UPDATE event_runs SET poll_session_id = ? WHERE id = ?", sid, run["id"])
        elif run["poll_message_id"]:
            link = f"https://discord.com/channels/{row['guild_id']}/{row['channel_id']}/{run['poll_message_id']}"
            embeds[0].description += "\n\n📋 [" + T("Zur Umfrage – noch nicht abgestimmt?", "To the poll – not voted yet?") + f"]({link})"
        try:
            kwargs = {"view": view} if view else {}
            # The push notification only shows the message text, not the embed -> name the event in the text
            start_utc = occ.strftime("%H:%M") + " UTC"
            headline = (T(f"⏰ **{row['name']}** in {minutes} Min. ({start_utc})", f"⏰ **{row['name']}** in {minutes} min ({start_utc})")
                        if minutes > 0 else T(f"🚀 **{row['name']}** startet JETZT!", f"🚀 **{row['name']}** starts NOW!"))
            content = f"{ping} {headline}" if ping else headline
            msg = await channel.send(content=content[:2000], embeds=embeds,
                                     allowed_mentions=discord.AllowedMentions(roles=True, everyone=False, users=False), **kwargs)
            if view:
                db.run("UPDATE event_runs SET poll_message_id = ? WHERE id = ?", msg.id, run["id"])
        except discord.HTTPException:
            log_.warning("Erinnerung für Event %s konnte nicht gesendet werden", row["id"])

    async def finish(self, row, run, occ, late: bool) -> None:
        """End of the event: close the poll, say it is over, open the bear screenshot window."""
        use_guild(row["guild_id"])
        db.run("UPDATE event_runs SET ended = 1 WHERE id = ?", run["id"])
        channel = self.bot.get_channel(run["channel_id"]) if run["channel_id"] else None
        counts = None
        if run["poll_session_id"]:
            db.run("UPDATE attendance_sessions SET closed = 1 WHERE id = ?", run["poll_session_id"])
            session = db.one("SELECT * FROM attendance_sessions WHERE id = ?", run["poll_session_id"])
            counts = poll_counts(run["poll_session_id"])
            if channel is not None and run["poll_message_id"]:
                try:
                    msg = await channel.fetch_message(run["poll_message_id"])
                    await msg.edit(embeds=with_poll(msg, session), view=None)
                except discord.HTTPException:
                    pass
        if run["bear_trap"]:
            until = occ + timedelta(minutes=row["duration_minutes"] or 30) + timedelta(hours=BEAR_SCREENSHOT_HOURS)
            db.run("UPDATE event_runs SET bear_until = ? WHERE id = ?", to_iso(until), run["id"])
        if late or channel is None or not (row["duration_minutes"] or counts):
            return
        lines = []
        if counts:
            lines.append(T(f"📋 Umfrage geschlossen: ✅ {counts['dabei']} dabei · ❌ {counts['nein']} · ❔ {counts['vielleicht']}",
                           f"📋 Poll closed: ✅ {counts['dabei']} going · ❌ {counts['nein']} · ❔ {counts['vielleicht']}"))
        if run["bear_trap"]:
            lines.append(T(f"📸 **Leiter:** Screenshot der Schadensrangliste (Falle {run['bear_trap']}) einfach hier posten. "
                           f"Der Bot liest ihn automatisch ein und zeigt eine Vorschau zum Speichern. Mehrere Bilder gehen auch.",
                           f"📸 **Leaders:** just post the screenshot of the damage ranking (trap {run['bear_trap']}) here. "
                           f"The bot reads it automatically and shows a preview to save. Several images work too."))
        title = f"🏁 {row['name']} – " + T("vorbei", "over") if row["duration_minutes"] else \
            f"📋 {row['name']} – " + T("Umfrage geschlossen", "poll closed")
        try:
            await channel.send(embed=embed(title, "\n\n".join(lines) or "👍", WARN if run["bear_trap"] else GOOD))
        except discord.HTTPException:
            log_.warning("Ende-Nachricht für Event %s konnte nicht gesendet werden", row["id"])

    @loop.before_loop
    async def before(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(Events(bot))

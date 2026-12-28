"""Attendance: polls with buttons (survive restarts), import of participant screenshots, reports."""
from datetime import date, timedelta

import discord
from discord import app_commands
from discord.ext import commands

from core import db, ocr
from core.db import now_iso
from core.i18n import T, use_guild, use_user
from core.util import (embed, require_admin, is_admin, parse_day, day_text, table, match_member, guild_members,
                       GOOD, WARN, BAD)

# status key -> (emoji, German, English)
STATUS = {"dabei": ("✅", "Dabei", "Going"), "nein": ("❌", "Nicht dabei", "Not going"), "vielleicht": ("❔", "Vielleicht", "Maybe")}


def voter_key(guild_id: int, user: discord.abc.User):
    """Linked members vote with their player ID, everyone else with their Discord ID."""
    m = db.one("SELECT fid, name FROM members WHERE guild_id = ? AND discord_id = ? AND active = 1", guild_id, user.id)
    if m:
        return m["fid"], m["name"]
    return f"d{user.id}", user.display_name


def poll_embed(session) -> discord.Embed:
    """Public poll message – always in the server language."""
    use_guild(session["guild_id"])
    votes = db.q("SELECT * FROM attendance WHERE session_id = ? ORDER BY name COLLATE NOCASE", session["id"])
    open_text = T("Bitte abstimmen – du kannst deine Antwort jederzeit ändern.", "Please vote – you can change your answer at any time.")
    e = embed(f"📋 {session['event_name']} · {day_text(date.fromisoformat(session['day']))}",
              open_text if not session["closed"] else T("*Umfrage geschlossen.*", "*Poll closed.*"),
              GOOD if not session["closed"] else WARN)
    for key, (emoji, de, en) in STATUS.items():
        names = [v["name"] for v in votes if v["status"] == key]
        e.add_field(name=f"{emoji} {T(de, en)} ({len(names)})", value=", ".join(names)[:1000] or "—", inline=False)
    voted = {v["fid"] for v in votes}
    missing = [m["name"] for m in guild_members(session["guild_id"]) if m["fid"] not in voted and m["discord_id"]]
    if missing and not session["closed"]:
        e.add_field(name=T(f"⏳ Noch keine Antwort ({len(missing)})", f"⏳ No answer yet ({len(missing)})"),
                    value=", ".join(missing)[:1000], inline=False)
    return e


class PollButton(discord.ui.DynamicItem[discord.ui.Button], template=r"att:(?P<sid>\d+):(?P<status>[a-z]+)"):
    def __init__(self, session_id: int, status: str):
        if status in STATUS:
            emoji, de, en = STATUS[status]
        else:
            emoji, de, en = "🔒", "Schließen", "Close"
        style = {"dabei": discord.ButtonStyle.success, "nein": discord.ButtonStyle.danger}.get(status, discord.ButtonStyle.secondary)
        super().__init__(discord.ui.Button(label=T(de, en), emoji=emoji, style=style, custom_id=f"att:{session_id}:{status}"))
        self.session_id, self.status = session_id, status

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["sid"]), match["status"])

    async def callback(self, interaction: discord.Interaction):
        use_user(interaction)
        session = db.one("SELECT * FROM attendance_sessions WHERE id = ?", self.session_id)
        if session is None:
            await interaction.response.send_message(T("Diese Umfrage gibt es nicht mehr.", "This poll no longer exists."), ephemeral=True)
            return
        if self.status == "zu":
            if not is_admin(interaction.user, interaction.guild.id):
                await interaction.response.send_message(T("⛔ Nur Leiter können schließen.", "⛔ Only leaders can close it."), ephemeral=True)
                return
            db.run("UPDATE attendance_sessions SET closed = 1 WHERE id = ?", self.session_id)
            session = db.one("SELECT * FROM attendance_sessions WHERE id = ?", self.session_id)
            await interaction.response.edit_message(embeds=with_poll(interaction.message, session), view=None)
            return
        if session["closed"]:
            await interaction.response.send_message(T("Die Umfrage ist geschlossen.", "The poll is closed."), ephemeral=True)
            return
        fid, name = voter_key(interaction.guild.id, interaction.user)
        db.run("INSERT OR REPLACE INTO attendance (session_id, fid, name, discord_id, status) VALUES (?, ?, ?, ?, ?)",
               self.session_id, fid, name, interaction.user.id, self.status)
        await interaction.response.edit_message(embeds=with_poll(interaction.message, session))


def with_poll(message, session) -> list:
    """The message's embeds with the poll (always the last one) refreshed – keeps a reminder embed above it."""
    old = list(getattr(message, "embeds", None) or [])
    return old[:-1] + [poll_embed(session)] if len(old) > 1 else [poll_embed(session)]


def create_session(guild_id: int, event_name: str, day, channel_id=None, user_id=None, source: str = "umfrage") -> int:
    return db.run("INSERT INTO attendance_sessions (guild_id, event_name, day, source, channel_id, created_by, created_at) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?)", guild_id, event_name[:60], day.isoformat(), source, channel_id, user_id, now_iso())


def poll_counts(session_id: int) -> dict:
    counts = {"dabei": 0, "nein": 0, "vielleicht": 0}
    for r in db.q("SELECT status, COUNT(*) AS n FROM attendance WHERE session_id = ? GROUP BY status", session_id):
        counts[r["status"]] = r["n"]
    return counts


def poll_view(session_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for status in ("dabei", "nein", "vielleicht", "zu"):
        view.add_item(PollButton(session_id, status))
    return view


class NamesModal(discord.ui.Modal):
    def __init__(self, review: "NamesReview"):
        super().__init__(title=T("Teilnehmer korrigieren", "Correct participants"))
        self.review = review
        self.box = discord.ui.TextInput(label=T("Ein Name pro Zeile", "One name per line"), style=discord.TextStyle.paragraph,
                                        default="\n".join(review.names)[:3900], max_length=4000, required=False)
        self.add_item(self.box)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        self.review.names = [n.strip() for n in self.box.value.splitlines() if n.strip()]
        await interaction.response.edit_message(embed=self.review.render(), view=self.review)


class NamesReview(discord.ui.View):
    def __init__(self, author_id: int, guild_id: int, event_name: str, day, names):
        super().__init__(timeout=1800)
        self.author_id, self.guild_id, self.event_name, self.day, self.names = author_id, guild_id, event_name, day, names
        self.save.label = T("Speichern", "Save")
        self.correct.label = T("Korrigieren", "Correct")
        self.discard.label = T("Verwerfen", "Discard")

    def split(self):
        members = guild_members(self.guild_id)
        present, unknown = {}, []
        for n in self.names:
            m = match_member(n, members)
            if m:
                present[m["fid"]] = m
            else:
                unknown.append(n)
        absent = [m for m in members if m["fid"] not in present]
        return present, absent, unknown

    def render(self) -> discord.Embed:
        present, absent, unknown = self.split()
        e = embed(T(f"✅ Teilnahme {self.event_name} · {day_text(self.day)} – Vorschau",
                    f"✅ Attendance {self.event_name} · {day_text(self.day)} – preview"),
                  T("**Bitte prüfen!** Fehlende Namen mit ✏️ ergänzen.", "**Please check!** Add missing names with ✏️."), WARN)
        e.add_field(name=T(f"✅ Dabei ({len(present)})", f"✅ Present ({len(present)})"),
                    value=", ".join(m["name"] for m in present.values())[:1000] or "—", inline=False)
        e.add_field(name=T(f"❌ Nicht dabei ({len(absent)})", f"❌ Absent ({len(absent)})"),
                    value=", ".join(m["name"] for m in absent)[:1000] or "—", inline=False)
        if unknown:
            e.add_field(name=T(f"? Nicht zugeordnet ({len(unknown)})", f"? Not matched ({len(unknown)})"),
                        value=", ".join(unknown)[:1000], inline=False)
        return e

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        use_user(interaction)
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(T("Nur wer den Import gestartet hat.", "Only the person who started the import."),
                                                    ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Speichern", emoji="✅", style=discord.ButtonStyle.success)
    async def save(self, interaction: discord.Interaction, _):
        present, absent, _unknown = self.split()
        sid = db.run("INSERT INTO attendance_sessions (guild_id, event_name, day, source, created_by, created_at, closed) "
                     "VALUES (?, ?, ?, 'import', ?, ?, 1)", self.guild_id, self.event_name, self.day.isoformat(), self.author_id, now_iso())
        rows = [(sid, m["fid"], m["name"], m["discord_id"], "dabei") for m in present.values()]
        rows += [(sid, m["fid"], m["name"], m["discord_id"], "nein") for m in absent]
        db.run_many("INSERT OR REPLACE INTO attendance (session_id, fid, name, discord_id, status) VALUES (?, ?, ?, ?, ?)", rows)
        self.stop()
        total = len(present) + len(absent)
        pct = round(100 * len(present) / total) if total else 0
        e = embed(T(f"✅ Teilnahme gespeichert · {self.event_name}", f"✅ Attendance saved · {self.event_name}"),
                  T(f"**{len(present)} von {total}** dabei ({pct} %)", f"**{len(present)} of {total}** present ({pct} %)"), GOOD)
        e.add_field(name=T("❌ Gefehlt", "❌ Missing"), value=", ".join(m["name"] for m in absent)[:1000] or T("Niemand 🎉", "Nobody 🎉"),
                    inline=False)
        await interaction.response.edit_message(embed=e, view=None)

    @discord.ui.button(label="Korrigieren", emoji="✏️", style=discord.ButtonStyle.secondary)
    async def correct(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(NamesModal(self))

    @discord.ui.button(label="Verwerfen", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def discard(self, interaction: discord.Interaction, _):
        self.stop()
        await interaction.response.edit_message(embed=embed(T("Teilnahme", "Attendance"), T("Verworfen.", "Discarded.")), view=None)


class Attendance(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(PollButton)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(PollButton)

    group = app_commands.Group(name="teilnahme", description="Wer war dabei? Umfragen und Auswertung", guild_only=True)

    @group.command(name="umfrage", description="Abstimmung mit Buttons: Dabei / Nicht dabei / Vielleicht")
    @app_commands.describe(event="z. B. Bärenfalle, Foundry, SvS", datum="Tag (Standard: heute)", rolle="Optional erwähnen")
    async def poll(self, interaction: discord.Interaction, event: str, datum: str = "", rolle: discord.Role = None):
        if not await require_admin(interaction):
            return
        day = parse_day(datum)
        sid = create_session(interaction.guild.id, event, day, interaction.channel.id, interaction.user.id)
        session = db.one("SELECT * FROM attendance_sessions WHERE id = ?", sid)
        e = poll_embed(session)            # switches to the server language
        await interaction.response.send_message(content=rolle.mention if rolle else None, embed=e,
                                                view=poll_view(sid), allowed_mentions=discord.AllowedMentions(roles=True))
        msg = await interaction.original_response()
        db.run("UPDATE attendance_sessions SET message_id = ? WHERE id = ?", msg.id, sid)

    @group.command(name="import", description="Teilnehmerliste per Screenshot: wer fehlt, wird als 'nicht dabei' gezählt")
    @app_commands.describe(event="z. B. Bärenfalle, Foundry, SvS", bild1="Screenshot der Teilnehmerliste",
                           bild2="Weiterer Screenshot", bild3="Weiterer Screenshot", datum="Tag (Standard: heute)")
    async def import_(self, interaction: discord.Interaction, event: str, bild1: discord.Attachment,
                      bild2: discord.Attachment = None, bild3: discord.Attachment = None, datum: str = ""):
        if not await require_admin(interaction):
            return
        day = parse_day(datum)
        await interaction.response.defer(thinking=True)
        names = []
        if ocr.available():
            for att in (bild1, bild2, bild3):
                if att is None or not (att.content_type or "").startswith("image/"):
                    continue
                text = await ocr.read_image(await att.read())
                for n in ocr.parse_names(text):
                    if n.lower() not in {x.lower() for x in names}:
                        names.append(n)
        view = NamesReview(interaction.user.id, interaction.guild.id, event[:60], day, names)
        await interaction.followup.send(embed=view.render(), view=view)

    @group.command(name="bericht", description="Teilnahme-Quote pro Mitglied")
    @app_commands.describe(tage="Zeitraum in Tagen", event="Nur ein bestimmtes Event (Name enthält …)")
    async def report(self, interaction: discord.Interaction, tage: app_commands.Range[int, 1, 365] = 30, event: str = ""):
        since = (date.today() - timedelta(days=tage)).isoformat()
        sessions = db.q("SELECT * FROM attendance_sessions WHERE guild_id = ? AND day >= ?" +
                        (" AND event_name LIKE ?" if event else ""), interaction.guild.id, since, *([f"%{event}%"] if event else []))
        if not sessions:
            await interaction.response.send_message(T("Keine Teilnahme-Daten in diesem Zeitraum.", "No attendance data in this period."),
                                                    ephemeral=True)
            return
        ids = [s["id"] for s in sessions]
        marks = ",".join("?" * len(ids))
        stats = {}
        for v in db.q(f"SELECT fid, status FROM attendance WHERE session_id IN ({marks})", *ids):
            s = stats.setdefault(v["fid"], {"dabei": 0, "nein": 0, "vielleicht": 0})
            s[v["status"]] = s.get(v["status"], 0) + 1
        rows = []
        for m in guild_members(interaction.guild.id):
            s = stats.get(m["fid"], {"dabei": 0, "nein": 0, "vielleicht": 0})
            pct = round(100 * s["dabei"] / len(sessions))
            rows.append((pct, m["name"], s["dabei"], s["nein"], len(sessions) - sum(s.values())))
        rows.sort(key=lambda r: (-r[0], r[1].lower()))
        lines = [(f"{r[0]}%", r[1], r[2], r[3], r[4]) for r in rows]
        avg = round(sum(r[0] for r in rows) / len(rows)) if rows else 0
        weak = [r[1] for r in rows if r[0] < 50]
        intro = (T(f"**{len(sessions)} Termine** in den letzten {tage} Tagen · Ø Quote **{avg} %**\n",
                   f"**{len(sessions)} dates** in the last {tage} days · average **{avg} %**\n")
                 + (T("**Unter 50 %:** ", "**Below 50 %:** ") + ", ".join(weak)[:800] + "\n" if weak else "")
                 + T("o.A. = ohne Antwort\n", "n/a = no answer\n"))
        header = (T("Quote", "Rate"), "Name", T("Ja", "Yes"), T("Nein", "No"), T("o.A.", "n/a"))
        embeds = []
        for i in range(0, max(len(lines), 1), 45):
            part = table([header] + lines[i:i + 45], [5, 18, 3, 4, 4], ["<", "<", ">", ">", ">"])
            embeds.append(embed(T("📊 Teilnahme-Bericht", "📊 Attendance report") if i == 0 else T("📊 Fortsetzung", "📊 Continued"),
                                (intro if i == 0 else "") + part, BAD if weak and i == 0 else GOOD))
        await interaction.response.send_message(embeds=embeds[:10])


async def setup(bot: commands.Bot):
    await bot.add_cog(Attendance(bot))

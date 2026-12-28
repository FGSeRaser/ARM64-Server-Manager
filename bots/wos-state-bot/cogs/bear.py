"""
Bear trap: damage from screenshots (OCR) or typed in, rankings, statistics and charts.
After a bear trap event ends, a leader just posts the screenshot in the channel – it is read automatically.
"""
from datetime import date

import discord
from discord import app_commands
from discord.ext import commands

from core import db, ocr, charts
from core.db import now_iso
from core.i18n import T, use_user, use_guild
from core.review import ReviewView, review_embed, read_attachments
from core.util import (embed, require_admin, is_admin, utcnow, to_iso, from_iso, parse_day, day_text, short_day, fmt_num, fmt_short, fmt_delta, table,
                       match_member, guild_members, log)
from cogs.members import member_autocomplete, get_member

TRAPS = [app_commands.Choice(name="Falle 1", value=1), app_commands.Choice(name="Falle 2", value=2)]


def save_hunt(guild_id: int, user_id: int, day, trap: int, rows, note: str = "") -> tuple:
    members = guild_members(guild_id)
    total = sum(r["value"] for r in rows)
    hunt_id = db.run("INSERT INTO bear_hunts (guild_id, day, trap, total, created_by, created_at, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     guild_id, day.isoformat(), trap, total, user_id, now_iso(), note[:200])
    data, matched = [], 0
    for r in rows:
        m = match_member(r["name"], members)
        if m:
            matched += 1
        data.append((hunt_id, m["name"] if m else r["name"], m["fid"] if m else None, r["value"]))
    db.run_many("INSERT INTO bear_damage (hunt_id, name, fid, damage) VALUES (?, ?, ?, ?)", data)
    return hunt_id, total, matched


def hunt_summary(hunt) -> discord.Embed:
    rows = db.q("SELECT name, damage FROM bear_damage WHERE hunt_id = ? ORDER BY damage DESC", hunt["id"])
    prev = db.one("SELECT total FROM bear_hunts WHERE guild_id = ? AND trap = ? AND id < ? ORDER BY day DESC, id DESC LIMIT 1",
                  hunt["guild_id"], hunt["trap"], hunt["id"])
    lines = [(f"{i}.", r["name"], fmt_num(r["damage"])) for i, r in enumerate(rows[:30], start=1)]
    text = (f"**{T('Gesamtschaden', 'Total damage')}:** {fmt_num(hunt['total'])} ({fmt_short(hunt['total'])})"
            + (f" · {fmt_delta(hunt['total'] - prev['total'])} " + T("zur letzten Jagd", "vs. last hunt") if prev else "")
            + f"\n**{T('Teilnehmer', 'Participants')}:** {len(rows)}\n"
            + (table(lines, [4, 22, 16], ["<", "<", ">"]) if lines else ""))
    day = date.fromisoformat(hunt["day"])
    return embed(T(f"🐻 Bärenfalle {hunt['trap']} · {day_text(day)}", f"🐻 Bear Trap {hunt['trap']} · {day_text(day)}"), text[:4000])


class ManualModal(discord.ui.Modal):
    def __init__(self, day, trap: int):
        super().__init__(title=T("Bärenschaden eintragen", "Enter bear damage"))
        self.day, self.trap = day, trap
        self.box = discord.ui.TextInput(label=T("Eine Zeile pro Spieler:  Name ; Schaden", "One line per player:  Name ; Damage"),
                                        style=discord.TextStyle.paragraph,
                                        placeholder="Eisbär ; 12.500.000\nFrostQueen ; 9,8M", max_length=4000)
        self.add_item(self.box)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        rows = ocr.text_to_rows(self.box.value)
        if not rows:
            await interaction.response.send_message(T("Keine gültigen Zeilen. Format: `Name ; Zahl`",
                                                      "No valid lines. Format: `Name ; Number`"), ephemeral=True)
            return
        hunt_id, total, matched = save_hunt(interaction.guild.id, interaction.user.id, self.day, self.trap, rows)
        hunt = db.one("SELECT * FROM bear_hunts WHERE id = ?", hunt_id)
        await interaction.response.send_message(embed=hunt_summary(hunt))


def no_shows(session_id, hunt_id) -> list:
    """Said 'going' in the poll but are not in the damage ranking."""
    if not session_id:
        return []
    hit = {r["fid"] for r in db.q("SELECT fid FROM bear_damage WHERE hunt_id = ? AND fid IS NOT NULL", hunt_id)}
    return [r["name"] for r in db.q("SELECT fid, name FROM attendance WHERE session_id = ? AND status = 'dabei'", session_id)
            if r["fid"] not in hit and not r["fid"].startswith("d")]


class AutoBearReview(ReviewView):
    """Preview of a screenshot posted after a bear trap event – any leader may save it."""

    def __init__(self, cog: "Bear", run, author_id: int, rows, matcher):
        self.cog, self.run, self.review_message = cog, run, None
        day = from_iso(run["occurrence"]).date()
        title = T(f"🐻 Bärenfalle {run['bear_trap']} · {day_text(day)} – Vorschau", f"🐻 Bear Trap {run['bear_trap']} · {day_text(day)} – preview")
        hint = T("Automatisch aus dem Screenshot gelesen. Weitere Bilder einfach hinterherposten.",
                 "Read automatically from the screenshot. Just post more images if needed.")
        super().__init__(author_id, title, rows, self.store, hint, matcher)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        use_user(interaction)
        if is_admin(interaction.user, interaction.guild.id):
            return True
        await interaction.response.send_message(T("Speichern dürfen nur Leiter.", "Only leaders can save this."), ephemeral=True)
        return False

    async def store(self, interaction: discord.Interaction, rows) -> None:
        run = db.one("SELECT * FROM event_runs WHERE id = ?", self.run["id"])
        if run["hunt_id"]:
            await interaction.response.edit_message(embed=embed(self.title, T("Schon gespeichert.", "Already saved.")), view=None)
            return
        use_guild(interaction.guild.id)          # the result stays public in the channel: server language
        day = from_iso(run["occurrence"]).date()
        hunt_id, total, _ = save_hunt(interaction.guild.id, interaction.user.id, day, run["bear_trap"], rows)
        db.run("UPDATE event_runs SET hunt_id = ?, bear_until = ? WHERE id = ?", hunt_id, to_iso(utcnow()), run["id"])
        self.cog.pending.pop(run["id"], None)
        e = hunt_summary(db.one("SELECT * FROM bear_hunts WHERE id = ?", hunt_id))
        missing = no_shows(run["poll_session_id"], hunt_id)
        if missing:
            e.add_field(name=T(f"Zugesagt, aber kein Schaden ({len(missing)})", f"Said going, but no damage ({len(missing)})"),
                        value=", ".join(missing)[:1000], inline=False)
        await interaction.response.edit_message(embed=e, view=None)
        await log(self.cog.bot, interaction.guild.id, f"🐻 Bärenjagd gespeichert von {interaction.user}: {len(rows)} Spieler, {fmt_short(total)}",
                  f"🐻 Bear hunt saved by {interaction.user}: {len(rows)} players, {fmt_short(total)}")


class Bear(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.pending = {}   # event run id -> AutoBearReview still waiting for "save"

    # ---------- Screenshot posted after a bear trap ----------

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None:
            return
        images = [a for a in message.attachments if (a.content_type or "").startswith("image/")]
        if not images:
            return
        gid = message.guild.id
        run = db.one("SELECT * FROM event_runs WHERE guild_id = ? AND bear_trap > 0 AND hunt_id IS NULL AND bear_until > ? "
                     "AND (channel_id = ? OR ? = (SELECT ocr_channel_id FROM guild_settings WHERE guild_id = ?)) "
                     "ORDER BY occurrence DESC LIMIT 1", gid, to_iso(utcnow()), message.channel.id, message.channel.id, gid)
        if run is None or not is_admin(message.author, gid):
            return
        use_guild(gid)
        if not ocr.available():
            await message.reply(T("⚠️ Texterkennung (Tesseract) fehlt – bitte `/baer eintragen` benutzen.",
                                  "⚠️ Text recognition (Tesseract) is missing – please use `/bear enter`."), mention_author=False)
            return
        try:
            await message.add_reaction("🔍")
        except discord.HTTPException:
            pass
        rows, _ = await read_attachments(images)
        members = guild_members(gid)
        matcher = lambda name: match_member(name, members)
        view = self.pending.get(run["id"])
        if view is not None and not view.is_finished() and view.review_message is not None:
            for r in rows:   # more screenshots of the same hunt: add the new names
                if not any(x["name"].lower() == r["name"].lower() for x in view.rows):
                    view.rows.append(r)
            view.rows.sort(key=lambda r: r["value"], reverse=True)
            try:
                await view.review_message.edit(embed=review_embed(view.title, view.rows, view.hint, view.matcher), view=view)
                await message.add_reaction("➕")
            except discord.HTTPException:
                pass
            return
        rows.sort(key=lambda r: r["value"], reverse=True)
        view = AutoBearReview(self, run, message.author.id, rows, matcher)
        view.review_message = await message.reply(embed=review_embed(view.title, rows, view.hint, matcher), view=view, mention_author=False)
        self.pending[run["id"]] = view

    group = app_commands.Group(name="baer", description="Bärenfalle: Schaden, Ranking, Statistik", guild_only=True)

    @group.command(name="import", description="Schadens-Rangliste per Screenshot einlesen (bis zu 3 Bilder)")
    @app_commands.describe(bild1="Screenshot der Schadensliste", bild2="Weiterer Screenshot", bild3="Weiterer Screenshot",
                           falle="Falle 1 oder 2", datum="Tag der Jagd (Standard: heute)")
    @app_commands.choices(falle=TRAPS)
    async def import_(self, interaction: discord.Interaction, bild1: discord.Attachment,
                      bild2: discord.Attachment = None, bild3: discord.Attachment = None,
                      falle: app_commands.Choice[int] = None, datum: str = ""):
        if not await require_admin(interaction):
            return
        day = parse_day(datum)
        trap = falle.value if falle else 1
        if not ocr.available():
            await interaction.response.send_message(T("⚠️ Tesseract ist nicht installiert – nutze `/baer eintragen`.",
                                                      "⚠️ Tesseract is not installed – use `/bear enter`."), ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        rows, _ = await read_attachments([bild1, bild2, bild3])
        rows.sort(key=lambda r: r["value"], reverse=True)
        members = guild_members(interaction.guild.id)
        matcher = lambda name: match_member(name, members)
        title = T(f"🐻 Bärenfalle {trap} · {day_text(day)} – Vorschau", f"🐻 Bear Trap {trap} · {day_text(day)} – preview")
        hint = T("Erkannte Schadenswerte:", "Recognised damage values:")

        async def on_save(inter: discord.Interaction, final_rows):
            hunt_id, total, matched = save_hunt(inter.guild.id, inter.user.id, day, trap, final_rows)
            hunt = db.one("SELECT * FROM bear_hunts WHERE id = ?", hunt_id)
            await inter.response.edit_message(embed=hunt_summary(hunt), view=None)
            await log(self.bot, inter.guild.id, f"🐻 Bärenjagd gespeichert von {inter.user}: {len(final_rows)} Spieler, {fmt_short(total)}",
                      f"🐻 Bear hunt saved by {inter.user}: {len(final_rows)} players, {fmt_short(total)}")

        view = ReviewView(interaction.user.id, title, rows, on_save, hint, matcher)
        await interaction.followup.send(embed=review_embed(title, rows, hint, matcher), view=view)

    @group.command(name="eintragen", description="Schaden von Hand eintragen (Name ; Schaden)")
    @app_commands.describe(falle="Falle 1 oder 2", datum="Tag der Jagd (Standard: heute)")
    @app_commands.choices(falle=TRAPS)
    async def manual(self, interaction: discord.Interaction, falle: app_commands.Choice[int] = None, datum: str = ""):
        if not await require_admin(interaction):
            return
        await interaction.response.send_modal(ManualModal(parse_day(datum), falle.value if falle else 1))

    @group.command(name="letzte", description="Ergebnis der letzten Bärenjagd")
    @app_commands.describe(falle="Falle 1 oder 2")
    @app_commands.choices(falle=TRAPS)
    async def last(self, interaction: discord.Interaction, falle: app_commands.Choice[int] = None):
        sql = "SELECT * FROM bear_hunts WHERE guild_id = ?" + (" AND trap = ?" if falle else "") + " ORDER BY day DESC, id DESC LIMIT 1"
        hunt = db.one(sql, interaction.guild.id, *([falle.value] if falle else []))
        if not hunt:
            await interaction.response.send_message(T("Noch keine Bärenjagd gespeichert. `/baer import` oder `/baer eintragen`.",
                                                      "No bear hunt saved yet. `/bear import` or `/bear enter`."), ephemeral=True)
            return
        await interaction.response.send_message(embed=hunt_summary(hunt))

    @group.command(name="statistik", description="Gesamtschaden der letzten Jagden als Diagramm + Top-Spieler")
    @app_commands.describe(falle="Falle 1 oder 2", anzahl="Wie viele Jagden")
    @app_commands.choices(falle=TRAPS)
    async def stats(self, interaction: discord.Interaction, falle: app_commands.Choice[int] = None,
                    anzahl: app_commands.Range[int, 3, 25] = 10):
        sql = "SELECT * FROM bear_hunts WHERE guild_id = ?" + (" AND trap = ?" if falle else "") + " ORDER BY day DESC, id DESC LIMIT ?"
        hunts = list(reversed(db.q(sql, interaction.guild.id, *([falle.value] if falle else []), anzahl)))
        if not hunts:
            await interaction.response.send_message(T("Noch keine Daten.", "No data yet."), ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        labels = [f"{short_day(date.fromisoformat(h['day']))} {T('F', 'T')}{h['trap']}" for h in hunts]
        png = charts.bar_chart(T("Bärenfalle – Gesamtschaden", "Bear Trap – total damage"), labels, [h["total"] for h in hunts],
                               subtitle=T(f"Letzte {len(hunts)} Jagden", f"Last {len(hunts)} hunts"), highlight=len(hunts) - 1)
        ids = [h["id"] for h in hunts]
        marks = ",".join("?" * len(ids))
        top = db.q(f"SELECT name, SUM(damage) AS total, COUNT(*) AS n, MAX(damage) AS best FROM bear_damage "
                   f"WHERE hunt_id IN ({marks}) GROUP BY COALESCE(fid, name) ORDER BY total DESC LIMIT 15", *ids)
        avg = sum(h["total"] for h in hunts) / len(hunts)
        lines = [(f"{i}.", r["name"], fmt_short(r["total"]), f"{r['n']}x", fmt_short(r["best"])) for i, r in enumerate(top, 1)]
        text = (T("**Durchschnitt pro Jagd:** ", "**Average per hunt:** ") + fmt_short(avg) + "\n"
                + T("**Bestwert:** ", "**Best:** ") + fmt_short(max(h["total"] for h in hunts)) + "\n\n"
                + T("**Top-Spieler (Summe · Teilnahmen · Bester Wert)**\n", "**Top players (sum · hunts · best)**\n")
                + table(lines, [4, 18, 10, 4, 10], ["<", "<", ">", ">", ">"]))
        e = embed(T("🐻 Bären-Statistik", "🐻 Bear statistics"), text[:4000])
        e.set_image(url="attachment://bear.png")
        await interaction.followup.send(embed=e, file=discord.File(png, "bear.png"))

    @group.command(name="spieler", description="Schadensverlauf eines Mitglieds")
    @app_commands.describe(mitglied="Name oder Spieler-ID")
    @app_commands.autocomplete(mitglied=member_autocomplete)
    async def player(self, interaction: discord.Interaction, mitglied: str):
        m = get_member(interaction.guild.id, mitglied)
        if not m:
            await interaction.response.send_message(T("Mitglied nicht gefunden.", "Member not found."), ephemeral=True)
            return
        rows = db.q("SELECT h.day, h.trap, d.damage FROM bear_damage d JOIN bear_hunts h ON h.id = d.hunt_id "
                    "WHERE h.guild_id = ? AND d.fid = ? ORDER BY h.day, h.id", interaction.guild.id, m["fid"])
        if not rows:
            await interaction.response.send_message(T(f"Für **{m['name']}** gibt es noch keine Bären-Daten.",
                                                      f"No bear data for **{m['name']}** yet."), ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        points = [(short_day(date.fromisoformat(r["day"])), r["damage"]) for r in rows[-30:]]
        png = charts.line_chart(T(f"Bärenschaden – {m['name']}", f"Bear damage – {m['name']}"), {m["name"]: points},
                                subtitle=T(f"{len(rows)} Jagden", f"{len(rows)} hunts"))
        best = max(r["damage"] for r in rows)
        avg = sum(r["damage"] for r in rows) / len(rows)
        e = embed(f"🐻 {m['name']}", T(f"**Teilnahmen:** {len(rows)}\n**Bester Wert:** {fmt_num(best)}\n"
                                      f"**Durchschnitt:** {fmt_short(avg)}\n**Zuletzt:** {fmt_num(rows[-1]['damage'])}",
                                      f"**Hunts:** {len(rows)}\n**Best:** {fmt_num(best)}\n"
                                      f"**Average:** {fmt_short(avg)}\n**Last:** {fmt_num(rows[-1]['damage'])}"))
        e.set_image(url="attachment://player.png")
        await interaction.followup.send(embed=e, file=discord.File(png, "player.png"))

    @group.command(name="loeschen", description="Eine gespeicherte Bärenjagd löschen")
    @app_commands.describe(datum="Tag der Jagd", falle="Falle 1 oder 2 (leer = beide)")
    @app_commands.choices(falle=TRAPS)
    async def delete(self, interaction: discord.Interaction, datum: str, falle: app_commands.Choice[int] = None):
        if not await require_admin(interaction):
            return
        day = parse_day(datum)
        sql = "SELECT id FROM bear_hunts WHERE guild_id = ? AND day = ?" + (" AND trap = ?" if falle else "")
        hunts = db.q(sql, interaction.guild.id, day.isoformat(), *([falle.value] if falle else []))
        for h in hunts:
            db.run("DELETE FROM bear_damage WHERE hunt_id = ?", h["id"])
            db.run("DELETE FROM bear_hunts WHERE id = ?", h["id"])
        await interaction.response.send_message(T(f"🗑️ {len(hunts)} Jagd(en) vom {day_text(day)} gelöscht.",
                                                  f"🗑️ {len(hunts)} hunt(s) of {day_text(day)} deleted."), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Bear(bot))

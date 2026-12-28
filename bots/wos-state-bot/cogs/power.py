"""Alliance overview, member power (screenshot import, ranking, history) and state ranking of alliances."""
from collections import Counter
from datetime import date, timedelta

import discord
from discord import app_commands
from discord.ext import commands

from core import db, ocr, charts
from core.db import now_iso
from core.i18n import T
from core.review import ReviewView, review_embed, read_attachments
from core.util import (embed, require_admin, fmt_num, fmt_short, fmt_delta, table, match_member, guild_members,
                       utcnow, to_iso, from_iso, ts, short_day, clean_name, log, furnace_sort_key, parse_number, is_admin, GOOD)
from cogs.members import member_autocomplete, get_member, record_change


def power_days_ago(guild_id: int, fid: str, days: int):
    """Power value closest to N days ago (latest snapshot before that point)."""
    row = db.one("SELECT power FROM power_snapshots WHERE guild_id = ? AND fid = ? AND at <= ? ORDER BY at DESC LIMIT 1",
                 guild_id, fid, to_iso(utcnow() - timedelta(days=days)))
    return row["power"] if row else None


class Power(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ---------- Alliance overview ----------

    @app_commands.command(name="allianz", description="Überblick: Mitglieder, Macht, Öfen, Bär, Teilnahme, Staats-Platz")
    @app_commands.guild_only()
    async def alliance(self, interaction: discord.Interaction):
        gid = interaction.guild.id
        s = db.settings(gid)
        members = guild_members(gid)
        powers = [m["power"] for m in members if m["power"]]
        total = sum(powers)
        e = embed(f"❄️ [{s['alliance_tag'] or '?'}] {s['alliance_name'] or T('Allianz', 'Alliance')} · "
                  f"{T('Staat', 'State')} {s['state'] or '?'}")
        e.add_field(name=T("Mitglieder", "Members"), value=str(len(members)))
        e.add_field(name=T("Gesamtmacht", "Total power"), value=fmt_short(total) if total else T("— (`/macht import`)", "— (`/power import`)"))
        e.add_field(name=T("Ø Macht", "Avg. power"), value=fmt_short(total / len(powers)) if powers else "—")
        week = 0
        for m in members:
            old = power_days_ago(gid, m["fid"], 7)
            if old is not None and m["power"]:
                week += m["power"] - old
        if week:
            e.add_field(name=T("Macht 7 Tage", "Power 7 days"), value=fmt_delta(week))
        furnaces = Counter((m["furnace"] or "?") for m in members)
        if furnaces:
            top_f = sorted(furnaces.items(), key=lambda x: furnace_sort_key(x[0]), reverse=True)[:8]
            e.add_field(name=T("Öfen", "Furnaces"), value=" · ".join(f"{k}: {v}" for k, v in top_f)[:1024], inline=False)
        top = sorted((m for m in members if m["power"]), key=lambda m: m["power"], reverse=True)[:5]
        if top:
            e.add_field(name=T("Top 5 Macht", "Top 5 power"),
                        value="\n".join(f"{i}. {m['name']} – {fmt_short(m['power'])}" for i, m in enumerate(top, 1)), inline=False)
        bear = db.one("SELECT * FROM bear_hunts WHERE guild_id = ? ORDER BY day DESC, id DESC LIMIT 1", gid)
        if bear:
            e.add_field(name=T("Letzte Bärenjagd", "Last bear hunt"),
                        value=f"{short_day(date.fromisoformat(bear['day']))} · {T('Falle', 'Trap')} {bear['trap']} · {fmt_short(bear['total'])}")
        since = (utcnow() - timedelta(days=30)).date().isoformat()
        att = db.one("SELECT COUNT(DISTINCT s.id) AS n, SUM(a.status = 'dabei') AS yes, COUNT(a.fid) AS votes "
                     "FROM attendance_sessions s LEFT JOIN attendance a ON a.session_id = s.id "
                     "WHERE s.guild_id = ? AND s.day >= ?", gid, since)
        if att["n"]:
            rate = round(100 * (att["yes"] or 0) / att["votes"]) if att["votes"] else 0
            e.add_field(name=T("Teilnahme (30 T.)", "Attendance (30 d)"),
                        value=T(f"{att['n']} Termine · {rate} % dabei", f"{att['n']} dates · {rate} % going"))
        own = self.own_rank(gid)
        if own:
            e.add_field(name=T("Staats-Ranking", "State ranking"), value=T("Platz", "Rank") + f" **{own['position']}** · {fmt_short(own['power'])}")
        codes = db.one("SELECT COUNT(*) AS n FROM gift_codes WHERE guild_id = ? AND status = 'aktiv'", gid)["n"]
        e.add_field(name=T("Aktive Codes", "Active codes"), value=str(codes))
        await interaction.response.send_message(embed=e)

    def own_rank(self, gid: int):
        s = db.settings(gid)
        last = db.one("SELECT MAX(captured_at) AS at FROM state_rankings WHERE guild_id = ?", gid)["at"]
        if not last or not (s["alliance_tag"] or s["alliance_name"]):
            return None
        keys = {clean_name(x) for x in (s["alliance_tag"], s["alliance_name"]) if x}
        for r in db.q("SELECT * FROM state_rankings WHERE guild_id = ? AND captured_at = ? ORDER BY position", gid, last):
            if any(k and k in clean_name(r["name"]) for k in keys) or (s["alliance_tag"] and f"[{s['alliance_tag'].lower()}]" in r["name"].lower()):
                return r
        return None

    # ---------- Member power ----------

    macht = app_commands.Group(name="macht", description="Macht der Mitglieder", guild_only=True)

    def save_power(self, guild_id: int, rows) -> tuple:
        members = guild_members(guild_id)
        now = now_iso()
        updated, unknown, seen = 0, [], set()
        for r in rows:
            m = match_member(r["name"], members)
            if not m:
                unknown.append(r)
                continue
            if m["fid"] in seen:
                continue
            seen.add(m["fid"])
            if m["power"] and m["power"] != r["value"]:
                record_change(guild_id, m["fid"], "Macht", m["power"], r["value"])
            db.run("UPDATE members SET power = ?, updated_at = ? WHERE guild_id = ? AND fid = ?", r["value"], now, guild_id, m["fid"])
            db.run("INSERT INTO power_snapshots (guild_id, fid, name, power, at) VALUES (?, ?, ?, ?, ?)",
                   guild_id, m["fid"], m["name"], r["value"], now)
            updated += 1
        return updated, unknown

    @macht.command(name="import", description="Macht-Rangliste der Allianz per Screenshot (bis zu 5 Bilder)")
    @app_commands.describe(bild1="Screenshot der Mitgliederliste (nach Macht sortiert)", bild2="Weiterer Screenshot",
                           bild3="Weiterer Screenshot", bild4="Weiterer Screenshot", bild5="Weiterer Screenshot")
    async def power_import(self, interaction: discord.Interaction, bild1: discord.Attachment, bild2: discord.Attachment = None,
                           bild3: discord.Attachment = None, bild4: discord.Attachment = None, bild5: discord.Attachment = None):
        if not await require_admin(interaction):
            return
        if not ocr.available():
            await interaction.response.send_message(T("⚠️ Tesseract fehlt – Macht mit `/macht setzen` eintragen.",
                                                      "⚠️ Tesseract missing – enter power with `/power set`."), ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        rows, _ = await read_attachments([bild1, bild2, bild3, bild4, bild5])
        rows.sort(key=lambda r: r["value"], reverse=True)
        members = guild_members(interaction.guild.id)
        matcher = lambda name: match_member(name, members)
        title = T("💪 Macht-Import – Vorschau", "💪 Power import – preview")

        async def on_save(inter: discord.Interaction, final_rows):
            updated, unknown = self.save_power(inter.guild.id, final_rows)
            text = T(f"**{updated}** Mitglieder aktualisiert.", f"**{updated}** members updated.")
            if unknown:
                text += (T("\n\n**Nicht in der Mitgliederliste** (mit `/mitglied hinzufuegen` anlegen, dann erneut importieren):\n",
                           "\n\n**Not in the member list** (add them with `/member add`, then import again):\n")
                         + "\n".join(f"• {r['name']} – {fmt_short(r['value'])}" for r in unknown[:25]))
            await inter.response.edit_message(embed=embed(T("💪 Macht gespeichert", "💪 Power saved"), text[:4000], GOOD), view=None)
            await log(self.bot, inter.guild.id, f"💪 Macht-Import von {inter.user}: {updated} Mitglieder",
                      f"💪 Power import by {inter.user}: {updated} members")

        hint = T("Allianz → Mitglieder → nach Macht sortiert. Erkannte Werte:", "Alliance → members → sorted by power. Recognised values:")
        view = ReviewView(interaction.user.id, title, rows, on_save, hint, matcher)
        await interaction.followup.send(embed=review_embed(title, rows, hint, matcher), view=view)

    @macht.command(name="setzen", description="Macht eines Mitglieds von Hand setzen")
    @app_commands.autocomplete(mitglied=member_autocomplete)
    @app_commands.describe(mitglied="Name oder Spieler-ID", macht="z. B. 45.3M oder 45300000")
    async def power_set(self, interaction: discord.Interaction, mitglied: str, macht: str):
        m = get_member(interaction.guild.id, mitglied)
        if not m:
            await interaction.response.send_message(T("Mitglied nicht gefunden.", "Member not found."), ephemeral=True)
            return
        if m["discord_id"] != interaction.user.id and not is_admin(interaction.user, interaction.guild.id):
            await interaction.response.send_message(T("⛔ Nur die eigene Macht (oder Leiter).", "⛔ Only your own power (or leaders)."),
                                                    ephemeral=True)
            return
        value = parse_number(macht)
        if not value:
            await interaction.response.send_message(T("Zahl nicht erkannt (z. B. `45.3M`).", "Number not recognised (e.g. `45.3M`)."),
                                                    ephemeral=True)
            return
        self.save_power(interaction.guild.id, [{"name": m["name"], "value": int(value)}])
        await interaction.response.send_message(f"💪 **{m['name']}**: {fmt_num(int(value))}", ephemeral=True)

    @macht.command(name="ranking", description="Macht-Rangliste mit Veränderung")
    @app_commands.describe(tage="Veränderung im Vergleich zu vor N Tagen", anzahl="Wie viele Plätze")
    async def power_ranking(self, interaction: discord.Interaction, tage: app_commands.Range[int, 1, 90] = 7,
                            anzahl: app_commands.Range[int, 5, 100] = 30):
        gid = interaction.guild.id
        members = sorted((m for m in guild_members(gid) if m["power"]), key=lambda m: m["power"], reverse=True)
        if not members:
            await interaction.response.send_message(T("Noch keine Macht-Daten. `/macht import` mit Screenshots.",
                                                      "No power data yet. `/power import` with screenshots."), ephemeral=True)
            return
        lines, gains = [], []
        for i, m in enumerate(members[:anzahl], 1):
            old = power_days_ago(gid, m["fid"], tage)
            delta = m["power"] - old if old is not None else None
            if delta is not None:
                gains.append((delta, m["name"]))
            lines.append((f"{i}.", m["name"], fmt_short(m["power"]), fmt_delta(delta) if delta is not None else T("neu", "new")))
        total = sum(m["power"] for m in members)
        text = T(f"**Gesamt:** {fmt_short(total)} · **Mitglieder mit Daten:** {len(members)}\n",
                 f"**Total:** {fmt_short(total)} · **members with data:** {len(members)}\n")
        if gains:
            best = max(gains)
            text += T(f"**Größtes Wachstum ({tage} T.):** {best[1]} {fmt_delta(best[0])}\n",
                      f"**Biggest growth ({tage} d):** {best[1]} {fmt_delta(best[0])}\n")
        embeds = []
        for i in range(0, len(lines), 40):
            body = table(lines[i:i + 40], [4, 18, 10, 11], ["<", "<", ">", ">"])
            embeds.append(embed(T("💪 Macht-Ranking", "💪 Power ranking") if i == 0 else T("💪 Fortsetzung", "💪 Continued"),
                                (text if i == 0 else "") + body))
        await interaction.response.send_message(embeds=embeds[:10])

    @macht.command(name="verlauf", description="Diagramm: Gesamtmacht der Allianz oder eines Mitglieds")
    @app_commands.describe(mitglied="Leer = ganze Allianz", tage="Zeitraum in Tagen")
    @app_commands.autocomplete(mitglied=member_autocomplete)
    async def power_history(self, interaction: discord.Interaction, mitglied: str = "", tage: app_commands.Range[int, 7, 365] = 60):
        gid = interaction.guild.id
        since = to_iso(utcnow() - timedelta(days=tage))
        if mitglied:
            m = get_member(gid, mitglied)
            if not m:
                await interaction.response.send_message(T("Mitglied nicht gefunden.", "Member not found."), ephemeral=True)
                return
            rows = db.q("SELECT at, power FROM power_snapshots WHERE guild_id = ? AND fid = ? AND at >= ? ORDER BY at", gid, m["fid"], since)
            title, name = T(f"Macht – {m['name']}", f"Power – {m['name']}"), m["name"]
            points = [(short_day(from_iso(r["at"])), r["power"]) for r in rows]
        else:
            rows = db.q("SELECT substr(at, 1, 10) AS day, fid, MAX(power) AS power FROM power_snapshots "
                        "WHERE guild_id = ? AND at >= ? GROUP BY day, fid ORDER BY day", gid, since)
            # Alliance total per import day: latest known value of every member up to that day
            latest, points, by_day = {}, [], {}
            for r in rows:
                by_day.setdefault(r["day"], []).append(r)
            for day in sorted(by_day):
                for r in by_day[day]:
                    latest[r["fid"]] = r["power"]
                points.append((short_day(date.fromisoformat(day)), sum(latest.values())))
            title, name = T("Gesamtmacht der Allianz", "Total alliance power"), T("Allianz", "Alliance")
        if len(points) < 2:
            await interaction.response.send_message(T("Für ein Diagramm braucht es mindestens 2 Importe an verschiedenen Tagen.",
                                                      "A chart needs at least 2 imports on different days."), ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        png = charts.line_chart(title, {name: points}, subtitle=T(f"Letzte {tage} Tage", f"Last {tage} days"))
        change = points[-1][1] - points[0][1]
        e = embed(f"📈 {title}", T(f"**Aktuell:** {fmt_short(points[-1][1])} · **Veränderung:** {fmt_delta(change)}",
                                  f"**Now:** {fmt_short(points[-1][1])} · **Change:** {fmt_delta(change)}"))
        e.set_image(url="attachment://power.png")
        await interaction.followup.send(embed=e, file=discord.File(png, "power.png"))

    # ---------- State ranking ----------

    staat = app_commands.Group(name="staat", description="Allianz-Ranking im Staat", guild_only=True)

    @staat.command(name="import", description="Allianz-Rangliste des Staats per Screenshot einlesen")
    @app_commands.describe(bild1="Screenshot der Allianz-Rangliste", bild2="Weiterer Screenshot", bild3="Weiterer Screenshot")
    async def state_import(self, interaction: discord.Interaction, bild1: discord.Attachment, bild2: discord.Attachment = None,
                           bild3: discord.Attachment = None):
        if not await require_admin(interaction):
            return
        await interaction.response.defer(thinking=True)
        rows = []
        if ocr.available():
            rows, _ = await read_attachments([bild1, bild2, bild3])
            rows.sort(key=lambda r: r["value"], reverse=True)
        title = T("🏰 Staats-Ranking – Vorschau", "🏰 State ranking – preview")

        async def on_save(inter: discord.Interaction, final_rows):
            final_rows = sorted(final_rows, key=lambda r: r["value"], reverse=True)
            at = now_iso()
            db.run_many("INSERT INTO state_rankings (guild_id, captured_at, position, name, power) VALUES (?, ?, ?, ?, ?)",
                        [(inter.guild.id, at, i, r["name"], r["value"]) for i, r in enumerate(final_rows, 1)])
            await inter.response.edit_message(embed=self.ranking_embed(inter.guild.id), view=None)

        hint = T("Ranglisten → Allianz-Macht. Erkannte Allianzen (Name ; Macht):", "Rankings → alliance power. Recognised alliances (name ; power):")
        view = ReviewView(interaction.user.id, title, rows, on_save, hint)
        await interaction.followup.send(embed=review_embed(title, rows, hint), view=view)

    def ranking_embed(self, gid: int) -> discord.Embed:
        caps = [r["captured_at"] for r in db.q("SELECT DISTINCT captured_at FROM state_rankings WHERE guild_id = ? "
                                               "ORDER BY captured_at DESC LIMIT 2", gid)]
        title = T("🏰 Staats-Ranking", "🏰 State ranking")
        if not caps:
            return embed(title, T("Noch keine Daten. `/staat import` mit einem Screenshot der Allianz-Rangliste.",
                                  "No data yet. `/state import` with a screenshot of the alliance ranking."))
        current = db.q("SELECT * FROM state_rankings WHERE guild_id = ? AND captured_at = ? ORDER BY position", gid, caps[0])
        previous = {}
        if len(caps) > 1:
            for r in db.q("SELECT * FROM state_rankings WHERE guild_id = ? AND captured_at = ?", gid, caps[1]):
                previous[clean_name(r["name"])] = r
        own = self.own_rank(gid)
        lines = []
        for r in current[:30]:
            p = previous.get(clean_name(r["name"]))
            move = ""
            if p:
                diff = p["position"] - r["position"]
                move = f"▲{diff}" if diff > 0 else (f"▼{-diff}" if diff < 0 else "=")
            mark = "★" if own and own["id"] == r["id"] else ""
            lines.append((f"{r['position']}.", mark + r["name"], fmt_short(r["power"]),
                          fmt_delta(r["power"] - p["power"]) if p else "", move))
        text = T("Stand: ", "As of: ") + ts(from_iso(caps[0]))
        if len(caps) > 1:
            text += T(" · Vergleich: ", " · compared to: ") + ts(from_iso(caps[1]), "d")
        text += "\n" + table(lines, [4, 18, 9, 11, 3], ["<", "<", ">", ">", ">"])
        return embed(title, text[:4000])

    @staat.command(name="ranking", description="Allianzen im Staat mit Veränderung zum letzten Import")
    @app_commands.describe(diagramm="Diagramm anhängen")
    async def state_ranking(self, interaction: discord.Interaction, diagramm: bool = True):
        gid = interaction.guild.id
        e = self.ranking_embed(gid)
        last = db.one("SELECT MAX(captured_at) AS at FROM state_rankings WHERE guild_id = ?", gid)["at"]
        if not diagramm or not last:
            await interaction.response.send_message(embed=e)
            return
        await interaction.response.defer(thinking=True)
        rows = db.q("SELECT * FROM state_rankings WHERE guild_id = ? AND captured_at = ? ORDER BY position LIMIT 12", gid, last)
        own = self.own_rank(gid)
        highlight = next((i for i, r in enumerate(rows) if own and r["id"] == own["id"]), None)
        png = charts.bar_chart(T("Allianz-Macht im Staat", "Alliance power in the state"), [r["name"] for r in rows],
                               [r["power"] for r in rows], subtitle=f"{T('Staat', 'State')} {db.settings(gid)['state'] or ''}",
                               highlight=highlight)
        e.set_image(url="attachment://state.png")
        await interaction.followup.send(embed=e, file=discord.File(png, "state.png"))


async def setup(bot: commands.Bot):
    await bot.add_cog(Power(bot))

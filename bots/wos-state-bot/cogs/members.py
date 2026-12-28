"""Member list: player ID, name, state, furnace level, power, rank, Discord link."""
import re

import discord
from discord import app_commands
from discord.ext import commands

from core import db, emojis
from core.i18n import T, UserError, use_user
from core.util import (embed, require_admin, is_admin, normalize_furnace, furnace_sort_key, fmt_short,
                       guild_members, table, log, from_iso, ts, GOOD, WARN)

RANKS = ["R5", "R4", "R3", "R2", "R1"]
METRICS = {"Name": "Name", "Ofen": "Furnace", "Macht": "Power"}


def valid_fid(text: str) -> str:
    fid = re.sub(r"\D", "", text or "")
    if not 5 <= len(fid) <= 12:
        raise UserError("Die Spieler-ID besteht aus 5–12 Ziffern (im Spiel: Profil → unter dem Namen).",
                        "The player ID has 5–12 digits (in game: profile → below your name).")
    return fid


async def member_autocomplete(interaction: discord.Interaction, current: str):
    current = (current or "").lower()
    rows = guild_members(interaction.guild.id, active_only=False)
    result = []
    for m in rows:
        label = f"{m['name']} ({m['fid']})" + ("" if m["active"] else T(" · ehemalig", " · former"))
        if current in label.lower():
            result.append(app_commands.Choice(name=label[:100], value=m["fid"]))
        if len(result) >= 25:
            break
    return result


def get_member(guild_id: int, fid: str):
    return db.one("SELECT * FROM members WHERE guild_id = ? AND fid = ?", guild_id, fid)


def record_change(guild_id: int, fid: str, metric: str, old, new) -> None:
    db.run("INSERT INTO member_history (guild_id, fid, metric, old_value, new_value, at) VALUES (?, ?, ?, ?, ?, ?)",
           guild_id, fid, metric, str(old), str(new), db.now_iso())


def member_card(m) -> discord.Embed:
    e = embed(f"👤 {m['name']}", color=GOOD if m["active"] else WARN)
    e.add_field(name=T("Spieler-ID", "Player ID"), value=f"`{m['fid']}`")
    e.add_field(name=T("Staat", "State"), value=str(m["state"] or "—"))
    e.add_field(name=T("Ofen", "Furnace"), value=emojis.furnace_text(m["furnace"]))
    e.add_field(name=T("Macht", "Power"), value=fmt_short(m["power"]) if m["power"] else "—")
    e.add_field(name=T("Rang", "Rank"), value=(emojis.text(m["rank"].lower()) + " " + m["rank"]).strip() if m["rank"] else "—")
    e.add_field(name="Discord", value=f"<@{m['discord_id']}>" if m["discord_id"] else "—")
    if m["note"]:
        e.add_field(name=T("Notiz", "Note"), value=m["note"][:1000], inline=False)
    history = db.q("SELECT * FROM member_history WHERE guild_id = ? AND fid = ? ORDER BY id DESC LIMIT 8", m["guild_id"], m["fid"])
    if history:
        def value(text):
            # Power is stored as a plain number and shown in the reader's format
            return fmt_short(int(text)) if h["metric"] == "Macht" and str(text).isdigit() else text
        lines = []
        for h in history:
            lines.append(f"{ts(from_iso(h['at']), 'd')} {T(h['metric'], METRICS.get(h['metric'], h['metric']))}: "
                         f"{value(h['old_value'])} → {value(h['new_value'])}")
        e.add_field(name=T("Verlauf", "History"), value="\n".join(lines)[:1000], inline=False)
    if not m["active"]:
        e.description = T("*Ehemaliges Mitglied*", "*Former member*")
    return e


class ImportModal(discord.ui.Modal):
    def __init__(self, cog: "Members"):
        super().__init__(title=T("Mitglieder importieren", "Import members"))
        self.cog = cog
        self.box = discord.ui.TextInput(label=T("Eine Zeile pro Spieler:  ID ; Name ; Ofen", "One line per player:  ID ; Name ; Furnace"),
                                        style=discord.TextStyle.paragraph,
                                        placeholder="12345678 ; SeRaser ; FC5\n87654321 ; IceQueen ; 30", max_length=4000)
        self.add_item(self.box)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        added, updated, errors = 0, 0, []
        state = db.settings(interaction.guild.id)["state"]
        for line in self.box.value.splitlines():
            parts = [p.strip() for p in re.split(r"[;,\t]", line) if p.strip()]
            if len(parts) < 2:
                continue
            try:
                fid = valid_fid(parts[0])
            except UserError:
                errors.append(line[:40])
                continue
            furnace = normalize_furnace(parts[2]) if len(parts) > 2 else ""
            new = self.cog.save_member(interaction.guild.id, fid, parts[1], state, furnace)
            added += 1 if new else 0
            updated += 0 if new else 1
        text = T(f"➕ {added} neu · ✏️ {updated} aktualisiert", f"➕ {added} new · ✏️ {updated} updated")
        if errors:
            text += T("\n⚠️ Ungültige Zeilen: ", "\n⚠️ Invalid lines: ") + ", ".join(errors[:10])
        await interaction.response.send_message(embed=embed(T("Import fertig", "Import done"), text, GOOD), ephemeral=True)
        await log(self.cog.bot, interaction.guild.id,
                  f"👥 Import von {interaction.user.display_name}: {added} neu, {updated} aktualisiert",
                  f"👥 Import by {interaction.user.display_name}: {added} new, {updated} updated")


class Members(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ---------- Shared logic ----------

    def save_member(self, guild_id: int, fid: str, name: str, state, furnace: str = "", rank: str = "",
                    discord_id=None) -> bool:
        """Adds or updates a member. Returns True if the member is new."""
        existing = get_member(guild_id, fid)
        now = db.now_iso()
        if existing is None:
            db.run("INSERT INTO members (guild_id, fid, name, state, furnace, rank, discord_id, active, joined_at, updated_at) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)", guild_id, fid, name.strip()[:40], state, furnace, rank,
                   discord_id, now, now)
            gifts = self.bot.get_cog("GiftCodes")
            if gifts is not None:
                gifts.catch_up(guild_id, fid)
            return True
        if name and name.strip() != existing["name"]:
            record_change(guild_id, fid, "Name", existing["name"], name.strip())
        if furnace and furnace != existing["furnace"]:
            record_change(guild_id, fid, "Ofen", existing["furnace"] or "—", furnace)
        db.run("UPDATE members SET name = ?, state = COALESCE(?, state), furnace = ?, rank = ?, "
               "discord_id = COALESCE(?, discord_id), active = 1, updated_at = ? WHERE guild_id = ? AND fid = ?",
               (name or existing["name"]).strip()[:40], state, furnace or existing["furnace"], rank or existing["rank"],
               discord_id, now, guild_id, fid)
        return False

    # ---------- Self registration ----------

    @app_commands.command(name="registrieren", description="Trag dich selbst in die Mitgliederliste ein (für Geschenkcodes & Co.)")
    @app_commands.guild_only()
    @app_commands.describe(spieler_id="Deine Spieler-ID (Profil im Spiel)", name="Dein Name im Spiel",
                           ofen="Ofenstufe, z. B. 30 oder FC5", staat="Nur wenn du aus einem anderen Staat bist")
    async def register(self, interaction: discord.Interaction, spieler_id: str, name: str, ofen: str = "",
                       staat: app_commands.Range[int, 1, 99999] = None):
        gid = interaction.guild.id
        fid = valid_fid(spieler_id)
        state = staat or db.settings(gid)["state"]
        if not state:
            await interaction.response.send_message(T("Die Leiter müssen zuerst `/setup grundlagen` ausführen (Staatsnummer).",
                                                      "The leaders have to run `/setup basics` first (state number)."), ephemeral=True)
            return
        existing = get_member(gid, fid)
        if existing and existing["discord_id"] and existing["discord_id"] != interaction.user.id:
            await interaction.response.send_message(T("Diese ID ist schon mit einem anderen Discord-Konto verknüpft. Frag einen Leiter.",
                                                      "This ID is already linked to another Discord account. Ask a leader."), ephemeral=True)
            return
        new = self.save_member(gid, fid, name, state, normalize_furnace(ofen), discord_id=interaction.user.id)
        text = (f"**{name}** · ID `{fid}` · {T('Staat', 'State')} {state}"
                + (f" · {T('Ofen', 'Furnace')} {normalize_furnace(ofen)}" if ofen else ""))
        if new:
            text += T("\n\n🎁 Aktive Geschenkcodes werden jetzt für dich eingelöst.", "\n\n🎁 Active gift codes are now being redeemed for you.")
        await interaction.response.send_message(embed=embed(
            T("✅ Registriert", "✅ Registered") if new else T("✅ Aktualisiert", "✅ Updated"), text, GOOD), ephemeral=True)
        await log(self.bot, gid, f"👤 {interaction.user.mention} hat sich registriert: {name} ({fid})",
                  f"👤 {interaction.user.mention} registered: {name} ({fid})")

    # ---------- Leader commands ----------

    group = app_commands.Group(name="mitglied", description="Mitgliederliste verwalten", guild_only=True)

    @group.command(name="hinzufuegen", description="Mitglied hinzufügen oder aktualisieren")
    @app_commands.describe(spieler_id="Spieler-ID", name="Name im Spiel", ofen="z. B. 30 oder FC5", rang="R1–R5",
                           discord_nutzer="Verknüpftes Discord-Konto", staat="Nur bei anderem Staat")
    @app_commands.choices(rang=[app_commands.Choice(name=r, value=r) for r in RANKS])
    async def add(self, interaction: discord.Interaction, spieler_id: str, name: str, ofen: str = "",
                  rang: app_commands.Choice[str] = None, discord_nutzer: discord.Member = None,
                  staat: app_commands.Range[int, 1, 99999] = None):
        if not await require_admin(interaction):
            return
        gid = interaction.guild.id
        fid = valid_fid(spieler_id)
        state = staat or db.settings(gid)["state"]
        new = self.save_member(gid, fid, name, state, normalize_furnace(ofen), rang.value if rang else "",
                               discord_nutzer.id if discord_nutzer else None)
        await interaction.response.send_message(embed=member_card(get_member(gid, fid)), ephemeral=True)
        await log(self.bot, gid, f"👥 {'Neu' if new else 'Aktualisiert'}: {name} ({fid}) von {interaction.user.display_name}",
                  f"👥 {'New' if new else 'Updated'}: {name} ({fid}) by {interaction.user.display_name}")

    @group.command(name="import", description="Viele Mitglieder auf einmal eintragen (ID ; Name ; Ofen)")
    async def import_(self, interaction: discord.Interaction):
        if not await require_admin(interaction):
            return
        await interaction.response.send_modal(ImportModal(self))

    @group.command(name="liste", description="Alle Mitglieder anzeigen")
    @app_commands.describe(sortierung="Sortierung", ehemalige="Auch ehemalige Mitglieder zeigen")
    @app_commands.choices(sortierung=[app_commands.Choice(name="Ofen", value="ofen"),
                                      app_commands.Choice(name="Macht", value="macht"),
                                      app_commands.Choice(name="Name", value="name"),
                                      app_commands.Choice(name="Rang", value="rang")])
    async def list_(self, interaction: discord.Interaction, sortierung: app_commands.Choice[str] = None, ehemalige: bool = False):
        rows = list(guild_members(interaction.guild.id, active_only=not ehemalige))
        if not rows:
            await interaction.response.send_message(T("Noch keine Mitglieder. `/registrieren` oder `/mitglied hinzufuegen`.",
                                                      "No members yet. `/register` or `/member add`."), ephemeral=True)
            return
        mode = sortierung.value if sortierung else "ofen"
        if mode == "ofen":
            rows.sort(key=lambda m: (-furnace_sort_key(m["furnace"]), m["name"].lower()))
        elif mode == "macht":
            rows.sort(key=lambda m: -(m["power"] or 0))
        elif mode == "rang":
            rows.sort(key=lambda m: (RANKS.index(m["rank"]) if m["rank"] in RANKS else 9, m["name"].lower()))
        lines = [(i, m["name"] + ("" if m["active"] else " †"), m["furnace"] or "–", fmt_short(m["power"]) if m["power"] else "–",
                  m["rank"] or "", "🔗" if m["discord_id"] else "") for i, m in enumerate(rows, 1)]
        header = [("#", "Name", T("Ofen", "Furn."), T("Macht", "Power"), "R", "")]
        blocks = [lines[i:i + 35] for i in range(0, len(lines), 35)]
        total_power = sum(m["power"] or 0 for m in rows if m["active"])
        embeds = []
        for index, part in enumerate(blocks[:10]):
            text = table(header + part, [3, 18, 6, 10, 2, 2], ["<", "<", "<", ">", "<", "<"])
            if index == 0:
                text = T(f"Gesamtmacht: **{fmt_short(total_power)}** · 🔗 = mit Discord verknüpft\n",
                         f"Total power: **{fmt_short(total_power)}** · 🔗 = linked to Discord\n") + text
            title = T(f"👥 Mitglieder ({len(rows)})", f"👥 Members ({len(rows)})") if index == 0 else T("👥 Fortsetzung", "👥 Continued")
            embeds.append(embed(title, text))
        await interaction.response.send_message(embeds=embeds, ephemeral=True)

    @group.command(name="info", description="Steckbrief eines Mitglieds")
    @app_commands.describe(mitglied="Name oder Spieler-ID")
    @app_commands.autocomplete(mitglied=member_autocomplete)
    async def info(self, interaction: discord.Interaction, mitglied: str):
        m = get_member(interaction.guild.id, mitglied)
        if m is None:
            await interaction.response.send_message(T("Nicht gefunden.", "Not found."), ephemeral=True)
            return
        await interaction.response.send_message(embed=member_card(m), ephemeral=True)

    @group.command(name="bearbeiten", description="Mitglied ändern (nur ausgefüllte Felder werden geändert)")
    @app_commands.describe(mitglied="Name oder Spieler-ID", name="Neuer Name im Spiel", ofen="z. B. 30 oder FC5", rang="R1–R5",
                           staat="Staatsnummer", discord_nutzer="Verknüpftes Discord-Konto", notiz="Notiz (nur Leiter)")
    @app_commands.autocomplete(mitglied=member_autocomplete)
    @app_commands.choices(rang=[app_commands.Choice(name=r, value=r) for r in RANKS])
    async def edit(self, interaction: discord.Interaction, mitglied: str, name: str = "", ofen: str = "",
                   rang: app_commands.Choice[str] = None, staat: app_commands.Range[int, 1, 99999] = None,
                   discord_nutzer: discord.Member = None, notiz: str = None):
        gid = interaction.guild.id
        m = get_member(gid, mitglied)
        if m is None:
            await interaction.response.send_message(T("Nicht gefunden.", "Not found."), ephemeral=True)
            return
        own = m["discord_id"] == interaction.user.id
        if not own and not is_admin(interaction.user, gid):
            await interaction.response.send_message(T("⛔ Du darfst nur deinen eigenen Eintrag ändern.",
                                                      "⛔ You can only change your own entry."), ephemeral=True)
            return
        if not is_admin(interaction.user, gid) and (rang or discord_nutzer or notiz is not None):
            await interaction.response.send_message(T("⛔ Rang, Discord-Verknüpfung und Notiz ändern nur Leiter.",
                                                      "⛔ Only leaders can change rank, Discord link and note."), ephemeral=True)
            return
        self.save_member(gid, mitglied, name, staat, normalize_furnace(ofen), rang.value if rang else "",
                         discord_nutzer.id if discord_nutzer else None)
        if notiz is not None:
            db.run("UPDATE members SET note = ? WHERE guild_id = ? AND fid = ?", notiz[:500], gid, mitglied)
        await interaction.response.send_message(embed=member_card(get_member(gid, mitglied)), ephemeral=True)
        if ofen and normalize_furnace(ofen) != m["furnace"]:
            await log(self.bot, gid, f"🔥 {m['name']}: Ofen {m['furnace'] or '—'} → {normalize_furnace(ofen)}",
                      f"🔥 {m['name']}: furnace {m['furnace'] or '—'} → {normalize_furnace(ofen)}")

    @group.command(name="entfernen", description="Mitglied als ehemalig markieren (Daten bleiben für Statistiken)")
    @app_commands.autocomplete(mitglied=member_autocomplete)
    @app_commands.describe(mitglied="Name oder Spieler-ID", endgueltig="Komplett löschen statt nur als ehemalig markieren")
    async def remove(self, interaction: discord.Interaction, mitglied: str, endgueltig: bool = False):
        if not await require_admin(interaction):
            return
        gid = interaction.guild.id
        m = get_member(gid, mitglied)
        if m is None:
            await interaction.response.send_message(T("Nicht gefunden.", "Not found."), ephemeral=True)
            return
        if endgueltig:
            db.run("DELETE FROM members WHERE guild_id = ? AND fid = ?", gid, mitglied)
            db.run("DELETE FROM code_redemptions WHERE guild_id = ? AND fid = ?", gid, mitglied)
        else:
            db.run("UPDATE members SET active = 0, updated_at = ? WHERE guild_id = ? AND fid = ?", db.now_iso(), gid, mitglied)
        await interaction.response.send_message(
            T(f"✅ {m['name']} gelöscht.", f"✅ {m['name']} deleted.") if endgueltig else
            T(f"✅ {m['name']} als ehemalig markiert.", f"✅ {m['name']} marked as former member."), ephemeral=True)
        await log(self.bot, gid, f"👋 {m['name']} ({mitglied}) {'gelöscht' if endgueltig else 'hat die Allianz verlassen'}",
                  f"👋 {m['name']} ({mitglied}) {'deleted' if endgueltig else 'left the alliance'}")

    @app_commands.command(name="ich", description="Dein eigener Steckbrief")
    @app_commands.guild_only()
    async def me(self, interaction: discord.Interaction):
        rows = db.q("SELECT * FROM members WHERE guild_id = ? AND discord_id = ?", interaction.guild.id, interaction.user.id)
        if not rows:
            await interaction.response.send_message(T("Du bist noch nicht verknüpft. Nutze `/registrieren`.",
                                                      "You are not linked yet. Use `/register`."), ephemeral=True)
            return
        await interaction.response.send_message(embeds=[member_card(m) for m in rows[:5]], ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Members(bot))

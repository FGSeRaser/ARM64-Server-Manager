"""Setup, language, help, info and backups."""
import asyncio
import os
import tempfile

import discord
from discord import app_commands
from discord.ext import commands

from core import db, ocr
from core.config import BOT_NAME, VERSION, AUTHOR, GITHUB
from core.i18n import T, LANGUAGES
from core.util import embed, require_admin, github_view, GOOD, WARN

CHANNEL_KINDS = {
    "codes": ("code_channel_id", "Geschenkcodes (Codes hier posten = automatisch einlösen)", "Gift codes"),
    "erinnerungen": ("reminder_channel_id", "Event-Erinnerungen", "Event reminders"),
    "log": ("log_channel_id", "Protokoll (Codes, neue Mitglieder, Änderungen)", "Log"),
    "screenshots": ("ocr_channel_id", "Screenshots (Hinweis-Kanal für Importe)", "Screenshots"),
}

class Setup(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    setup = app_commands.Group(name="setup", description="Bot für deinen Server einrichten (nur Leiter)", guild_only=True)

    @setup.command(name="grundlagen", description="Staat und Allianz festlegen")
    @app_commands.describe(staat="Deine Staatsnummer (z. B. 1234)", allianz_tag="Kürzel ohne Klammern, z. B. FGS",
                           allianz_name="Voller Allianzname")
    async def basics(self, interaction: discord.Interaction, staat: app_commands.Range[int, 1, 99999],
                     allianz_tag: str, allianz_name: str = ""):
        if not await require_admin(interaction):
            return
        gid = interaction.guild.id
        tag = allianz_tag.strip("[] ").upper()[:8]
        db.set_setting(gid, "state", staat)
        db.set_setting(gid, "alliance_tag", tag)
        db.set_setting(gid, "alliance_name", allianz_name.strip()[:60])
        await interaction.response.send_message(embed=embed(
            T("✅ Grundlagen gespeichert", "✅ Basics saved"),
            T(f"**Staat:** {staat}\n**Allianz:** [{tag}] {allianz_name}\n\nNächste Schritte:\n"

              "• `/setup kanal` – Kanäle für Codes, Erinnerungen und Log\n"
              "• `/setup leiterrolle` – Rolle für R4/R5\n• `/mitglied hinzufuegen` oder `/registrieren` für alle Mitglieder",
              f"**State:** {staat}\n**Alliance:** [{tag}] {allianz_name}\n\nNext steps:\n"

              "• `/setup channel` – channels for codes, reminders and log\n"
              "• `/setup leaderrole` – role for R4/R5\n• `/member add` or `/register` for all members"), GOOD))

    @setup.command(name="kanal", description="Kanal für Codes, Erinnerungen, Log oder Screenshots festlegen")
    @app_commands.describe(typ="Wofür der Kanal ist", kanal="Der Textkanal")
    @app_commands.choices(typ=[app_commands.Choice(name=v[1], value=k) for k, v in CHANNEL_KINDS.items()])
    async def channel(self, interaction: discord.Interaction, typ: app_commands.Choice[str], kanal: discord.TextChannel):
        if not await require_admin(interaction):
            return
        db.set_setting(interaction.guild.id, CHANNEL_KINDS[typ.value][0], kanal.id)
        _, de, en = CHANNEL_KINDS[typ.value]
        await interaction.response.send_message(f"✅ {T(de.split(' (')[0], en)}: {kanal.mention}", ephemeral=True)

    @setup.command(name="leiterrolle", description="Rolle, die alle Leiter-Befehle nutzen darf (R4/R5)")
    @app_commands.describe(rolle="Die Rolle")
    async def leader_role(self, interaction: discord.Interaction, rolle: discord.Role):
        if not await require_admin(interaction):
            return
        db.set_setting(interaction.guild.id, "admin_role_id", rolle.id)
        await interaction.response.send_message(T(f"✅ Leiter-Rolle: {rolle.mention}", f"✅ Leader role: {rolle.mention}"), ephemeral=True)

    @setup.command(name="eventrolle", description="Rolle, die bei Event-Erinnerungen erwähnt wird")
    @app_commands.describe(rolle="Die Rolle")
    async def event_role(self, interaction: discord.Interaction, rolle: discord.Role):
        if not await require_admin(interaction):
            return
        db.set_setting(interaction.guild.id, "event_role_id", rolle.id)
        await interaction.response.send_message(T(f"✅ Event-Rolle: {rolle.mention}", f"✅ Event role: {rolle.mention}"), ephemeral=True)

    @setup.command(name="mitgliedsrolle", description="Rolle, die jeder nach der Registrierung automatisch bekommt")
    @app_commands.describe(rolle="Die Rolle (Bot-Rolle muss darüber stehen)")
    async def member_role(self, interaction: discord.Interaction, rolle: discord.Role):
        if not await require_admin(interaction):
            return
        db.set_setting(interaction.guild.id, "member_role_id", rolle.id)
        me = interaction.guild.me
        warn = ""
        if me is not None and (not me.guild_permissions.manage_roles or me.top_role <= rolle):
            warn = T("\n⚠️ Der Bot braucht „Rollen verwalten“ und seine Rolle muss in der Rollenliste ÜBER dieser Rolle stehen.",
                     "\n⚠️ The bot needs \"Manage Roles\" and its role must be ABOVE this role in the role list.")
        await interaction.response.send_message(T(f"✅ Mitglieds-Rolle: {rolle.mention}", f"✅ Member role: {rolle.mention}") + warn,
                                                ephemeral=True)

    @setup.command(name="panel", description="Klick-Panel posten: Registrierung für Mitglieder oder Steuerung für Leiter")
    @app_commands.describe(typ="Welches Panel", kanal="Wo es hin soll (Standard: hier)")
    @app_commands.choices(typ=[app_commands.Choice(name="Registrierung & Mitglieder", value="mitglieder"),
                               app_commands.Choice(name="Leiter-Steuerung", value="leiter")])
    async def panel(self, interaction: discord.Interaction, typ: app_commands.Choice[str], kanal: discord.TextChannel = None):
        if not await require_admin(interaction):
            return
        await self.bot.get_cog("Panels").post(interaction, typ.value, kanal or interaction.channel)

    @setup.command(name="server", description="Alles automatisch: Rollen, Kanäle, Rechte, Einstellungen und Panels anlegen")
    @app_commands.describe(staat="Deine Staatsnummer", allianz_tag="Kürzel ohne Klammern, z. B. FGS",
                           allianz_name="Voller Allianzname", sprache="Sprache der Kanäle und automatischen Nachrichten")
    @app_commands.choices(sprache=[app_commands.Choice(name=v, value=k) for k, v in LANGUAGES.items()])
    async def server(self, interaction: discord.Interaction, staat: app_commands.Range[int, 1, 99999] = None,
                     allianz_tag: str = "", allianz_name: str = "", sprache: app_commands.Choice[str] = None):
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(T("⛔ Nur Server-Administratoren.", "⛔ Server administrators only."), ephemeral=True)
            return
        from core import server_blueprint
        from core.i18n import use, use_user
        missing = server_blueprint.missing_permissions(interaction.guild.me)
        if missing:
            await interaction.response.send_message(T(
                "⚠️ Dem Bot fehlen Rechte: **" + ", ".join(missing) + "**.\nServer-Einstellungen → Rollen → Bot-Rolle → Rechte einschalten "
                "(oder den Bot mit Administrator-Recht neu einladen), dann nochmal.",
                "⚠️ The bot is missing permissions: **" + ", ".join(missing) + "**.\nServer settings → Roles → bot role → enable them "
                "(or re-invite the bot with Administrator), then try again."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        gid = interaction.guild.id
        if sprache:
            db.set_setting(gid, "language", sprache.value)
        if staat:
            db.set_setting(gid, "state", staat)
        if allianz_tag:
            db.set_setting(gid, "alliance_tag", allianz_tag.strip("[] ").upper()[:8])
        if allianz_name:
            db.set_setting(gid, "alliance_name", allianz_name.strip()[:60])
        await self.build_server(interaction)

    async def build_server(self, interaction: discord.Interaction, extra: str = "") -> None:
        """Creates roles, channels, panels (only what is missing) and sends the overview. Used by /setup server and /setup umzug."""
        from core import server_blueprint
        from core.i18n import use, use_user
        gid = interaction.guild.id
        lang = db.settings(gid)["language"] or "de"
        try:
            result = await server_blueprint.build(interaction.guild, interaction.user, lang)
        except discord.HTTPException as error:
            await interaction.followup.send(T(f"⚠️ Discord hat abgelehnt: {error}. Steht die Bot-Rolle in der Rollenliste oben genug?",
                                              f"⚠️ Discord refused: {error}. Is the bot role high enough in the role list?"), ephemeral=True)
            return
        # Panels only into channels that were created just now (no duplicates when run again)
        from cogs.panels import member_panel_embed, leader_panel_embed, panel_view, MEMBER_BUTTONS, LEADER_BUTTONS
        use(lang)
        reg, reg_new = result["channels"]["registration"]
        ctl, ctl_new = result["channels"]["control"]
        if reg_new:
            await reg.send(embed=member_panel_embed(gid), view=panel_view(MEMBER_BUTTONS))
        if ctl_new:
            await ctl.send(embed=leader_panel_embed(gid), view=panel_view(LEADER_BUTTONS))
        min_ch, min_new = result["channels"]["minister"]
        minister = interaction.client.get_cog("Minister")
        if min_new and minister is not None:
            await minister.post_board(gid, min_ch)
        from core import guides
        for key, (channel, new) in result["channels"].items():
            if key.startswith("guide:") and new:
                await guides.post(interaction.guild, key[6:], channel)
        events_cog = interaction.client.get_cog("Events")
        if events_cog is not None and result["channels"]["calendar"][1]:
            try:
                await events_cog.update_calendar(gid)
            except discord.HTTPException:
                pass
        use_user(interaction)
        s = db.settings(gid)
        ch = {k: v[0].mention for k, v in result["channels"].items()}
        roles = result["roles"]
        text = T(
            f"**Angelegt:** {', '.join(result['created']) or 'nichts – alles war schon da'}\n\n"
            f"**Rollen:** {roles['leader'].mention} (Leiter, R4/R5) · {roles['member'].mention} (bekommt jeder nach der Registrierung) · "
            f"{roles['friend'].mention} (Gäste, per Knopf)\n"
            f"**Registrierung:** {ch['registration']} – das Einzige, was Neue sehen\n"
            f"**Community** (Mitglieder + Freunde): {ch['calendar']} · {ch['next_svs']} · {ch['minister']} · {ch['svs_results']} · {ch['general']} · {ch['english']} · {ch['offtopic']}\n"
            f"**Guides** (Mitglieder + Freunde, nur lesen): {' · '.join(v[0].mention for k, v in result['channels'].items() if k.startswith('guide:'))}\n"
            f"**Allianz** (nur Mitglieder): {ch['events']} · {ch['daily']} · {ch['codes']} · {ch['chat']} · {ch['screenshots']}\n"
            f"**Leitung:** {ch['control']} · {ch['minister_review']} · {ch['log']}\n"
            f"**Diplomacy** (Leitung + die jeweilige Allianz): `/allianzen hinzufuegen kuerzel:BBQ, HOT, ARD`\n"
            + (f"\n**Umbenannt (Englisch):** {', '.join(result['renamed'][:15])}\n" if result.get("renamed") else "") +
            "\n**Jetzt noch:**\n• R4/R5 die Rolle Leitung geben (du hast sie schon)\n"
            "• `/event vorlage` → Bärenfalle mit eurer Startzeit\n• Allen den Link zu " + ch["registration"] + " schicken",
            f"**Created:** {', '.join(result['created']) or 'nothing – everything was there already'}\n\n"
            f"**Roles:** {roles['leader'].mention} (leaders, R4/R5) · {roles['member'].mention} (everyone gets it after registering) · "
            f"{roles['friend'].mention} (guests, via button)\n"
            f"**Registration:** {ch['registration']} – the only thing new people see\n"
            f"**Community** (members + friends): {ch['calendar']} · {ch['next_svs']} · {ch['minister']} · {ch['svs_results']} · {ch['general']} · {ch['english']} · {ch['offtopic']}\n"
            f"**Guides** (members + friends, read only): {' · '.join(v[0].mention for k, v in result['channels'].items() if k.startswith('guide:'))}\n"
            f"**Alliance** (members only): {ch['events']} · {ch['daily']} · {ch['codes']} · {ch['chat']} · {ch['screenshots']}\n"
            f"**Leaders:** {ch['control']} · {ch['minister_review']} · {ch['log']}\n"
            f"**Diplomacy** (leaders + that alliance): `/alliances add tags:BBQ, HOT, ARD`\n"
            + (f"\n**Renamed (English):** {', '.join(result['renamed'][:15])}\n" if result.get("renamed") else "") +
            "\n**Still to do:**\n• give R4/R5 the leader role (you have it already)\n"
            "• `/event preset` → Bear Trap with your start time\n• send everyone the link to " + ch["registration"])
        text = extra + text
        if not s["state"]:
            text += T("\n\n⚠️ Staatsnummer fehlt noch: `/setup grundlagen`", "\n\n⚠️ State number still missing: `/setup basics`")
        await interaction.followup.send(embed=embed(T("✅ Server eingerichtet", "✅ Server set up"), text[:4000], GOOD), ephemeral=True)


    # ---------- Move from an old (deleted) server ----------

    @setup.command(name="umzug", description="Alles vom alten (gelöschten) Server übernehmen: Mitglieder, Events, Codes, Statistiken")
    async def move(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(T("⛔ Nur Server-Administratoren.", "⛔ Server administrators only."), ephemeral=True)
            return
        from core import umzug
        if not umzug.target_is_fresh(interaction.guild.id):
            await interaction.response.send_message(T(
                "⚠️ Auf diesem Server sind schon Mitglieder registriert. Der Umzug geht nur auf einen frischen Server, "
                "damit nichts doppelt oder vermischt wird.",
                "⚠️ This server already has registered members. The move only works on a fresh server, "
                "so nothing gets mixed up."), ephemeral=True)
            return
        found = umzug.candidates([g.id for g in self.bot.guilds])
        if not found:
            await interaction.response.send_message(T("In der Datenbank ist kein alter Server mit Daten, den der Bot nicht mehr kennt.",
                                                      "There is no old server with data in the database that the bot is no longer on."),
                                                    ephemeral=True)
            return
        lines = [self._move_line(c) for c in found[:10]]
        await interaction.response.send_message(
            embed=embed(T("📦 Umzug vom alten Server", "📦 Move from the old server"),
                        T("Diese alten Server hat der Bot noch gespeichert. Wähle deinen aus – danach wird **alles übernommen** "
                          "(Mitglieder, Macht-Verlauf, Codes, Events, Bär-Statistik, Teilnahme, Minister, Allianzen, Staats-Infos) "
                          "und dieser Server automatisch eingerichtet. Vorher wird ein Backup gemacht.\n\n",
                          "The bot still has these old servers saved. Pick yours – then **everything is taken over** "
                          "(members, power history, codes, events, bear stats, attendance, ministers, alliances, state info) "
                          "and this server is set up automatically. A backup is made first.\n\n") + "\n".join(lines), WARN),
            view=MoveView(self, found[:10]), ephemeral=True)

    @staticmethod
    def _move_line(c: dict) -> str:
        tag = f"[{c['tag']}] {c['name']}".strip() if c["tag"] else T("ohne Allianz-Kürzel", "no alliance tag")
        return T(f"**{tag}** · Staat {c['state'] or '?'} · {c['members']} Mitglieder · {c['events']} Events · {c['codes']} Codes",
                 f"**{tag}** · state {c['state'] or '?'} · {c['members']} members · {c['events']} events · {c['codes']} codes")

    async def run_move(self, interaction: discord.Interaction, old: int) -> None:
        from core import umzug
        gid = interaction.guild.id
        await interaction.response.edit_message(content=T("⏳ Ziehe um …", "⏳ Moving …"), embed=None, view=None)
        try:
            moved = await asyncio.to_thread(umzug.move, old, gid)
        except Exception as error:
            await interaction.followup.send(T(f"⚠️ Umzug fehlgeschlagen, es wurde nichts verändert: {error}",
                                              f"⚠️ Move failed, nothing was changed: {error}"), ephemeral=True)
            return
        missing = server_blueprint_missing(interaction.guild.me)
        if missing:
            await interaction.followup.send(T(
                "✅ Daten übernommen. Dem Bot fehlen aber Rechte zum Einrichten: **" + ", ".join(missing) + "** – danach `/setup server`.",
                "✅ Data taken over. But the bot lacks permissions to build the server: **" + ", ".join(missing) + "** – then `/setup server`."),
                ephemeral=True)
            return
        # Alliances: role + diplomacy channel again (the old ones were on the deleted server)
        from cogs.alliances import all_alliances, add_alliance
        n = sum(moved.values())
        extra = T(f"📦 **Umzug fertig:** {n} Einträge übernommen "
                  f"({moved.get('members', 0)} Mitglieder, {moved.get('events', 0)} Events, {moved.get('gift_codes', 0)} Codes).\n"
                  "Alte Mitglieder drücken in der Registrierung einfach **📝 Registrieren** – sie werden erkannt und bekommen sofort ihre Rolle.\n\n",
                  f"📦 **Move done:** {n} entries taken over "
                  f"({moved.get('members', 0)} members, {moved.get('events', 0)} events, {moved.get('gift_codes', 0)} codes).\n"
                  "Old members just press **📝 Register** in the registration channel – they are recognised and get their role at once.\n\n")
        await self.build_server(interaction, extra)
        umzug.reconnect(gid)
        for row in all_alliances(gid):
            try:
                await add_alliance(interaction.guild, row["tag"], row["name"] or "")
            except discord.HTTPException:
                pass
        events_cog = self.bot.get_cog("Events")
        if events_cog is not None:
            try:
                await events_cog.update_calendar(gid)
            except Exception:
                pass
        minister = self.bot.get_cog("Minister")
        if minister is not None:
            await minister.refresh_board(gid)

    @setup.command(name="anzeigen", description="Aktuelle Einstellungen anzeigen")
    async def show(self, interaction: discord.Interaction):
        s = db.settings(interaction.guild.id)

        def ch(cid):
            return f"<#{cid}>" if cid else "—"

        leader = f"<@&{s['admin_role_id']}>" if s["admin_role_id"] else T("— (Admins + „Server verwalten“)", "— (admins + \"Manage Server\")")
        event_role = f"<@&{s['event_role_id']}>" if s["event_role_id"] else "—"
        member_role = f"<@&{s['member_role_id']}>" if s["member_role_id"] else "—"
        friend_role = f"<@&{s['friend_role_id']}>" if s["friend_role_id"] else "—"
        on, off = T("an", "on"), T("aus", "off")
        text = T(
            f"**Staat:** {s['state'] or '— (bitte /setup grundlagen)'}\n"
            f"**Allianz:** [{s['alliance_tag'] or '?'}] {s['alliance_name'] or ''}\n"
            f"**Sprache (automatische Nachrichten):** {LANGUAGES.get(s['language'] or 'de')}\n"
            f"**Leiter-Rolle:** {leader}\n**Event-Rolle:** {event_role}\n**Mitglieds-Rolle:** {member_role} · **Freunde:** {friend_role}\n"
            f"**Codes:** {ch(s['code_channel_id'])} · automatisch einlösen: {on if s['auto_redeem'] else off}\n"
            f"**Erinnerungen:** {ch(s['reminder_channel_id'])}\n**Log:** {ch(s['log_channel_id'])}\n"
            f"**Screenshots:** {ch(s['ocr_channel_id'])}\n"
            f"**Minister-Posten:** {s['minister_positions']} · Slots à {s['minister_slot_minutes']} Min.\n"
            f"**Texterkennung:** {'bereit' if ocr.available() else '⚠️ Tesseract nicht gefunden'}",
            f"**State:** {s['state'] or '— (please /setup basics)'}\n"
            f"**Alliance:** [{s['alliance_tag'] or '?'}] {s['alliance_name'] or ''}\n"
            f"**Language (automatic messages):** {LANGUAGES.get(s['language'] or 'de')}\n"
            f"**Leader role:** {leader}\n**Event role:** {event_role}\n**Member role:** {member_role} · **Friends:** {friend_role}\n"
            f"**Codes:** {ch(s['code_channel_id'])} · auto redeem: {on if s['auto_redeem'] else off}\n"
            f"**Reminders:** {ch(s['reminder_channel_id'])}\n**Log:** {ch(s['log_channel_id'])}\n"
            f"**Screenshots:** {ch(s['ocr_channel_id'])}\n"
            f"**Minister positions:** {s['minister_positions']} · slots of {s['minister_slot_minutes']} min.\n"
            f"**Text recognition:** {'ready' if ocr.available() else '⚠️ Tesseract not found'}")
        await interaction.response.send_message(embed=embed(T("⚙️ Einstellungen", "⚙️ Settings"), text), ephemeral=True)

    # ---------- Help / info ----------

    @app_commands.command(name="hilfe", description="Alle Befehle im Überblick")
    async def help(self, interaction: discord.Interaction):
        e = embed(T(f"❄️ {BOT_NAME} – Hilfe", f"❄️ {BOT_NAME} – Help"),
                  T("Alle Befehle mit `/` eintippen, Discord zeigt die Optionen an.",
                    "Type `/` for every command, Discord shows the options."))
        fields = [
            (T("⚙️ Einrichten (Leiter)", "⚙️ Setup (leaders)"),
             T("`/setup server` (alles auf einmal) · `/setup grundlagen` · `/setup sprache` · `/setup kanal` · `/setup leiterrolle` · `/setup eventrolle` · `/setup mitgliedsrolle` · `/setup panel` · `/setup anzeigen`",
               "`/setup server` (everything at once) · `/setup basics` · `/setup channel` · `/setup leaderrole` · `/setup eventrole` · `/setup memberrole` · `/setup panel` · `/setup show`")),
            (T("👥 Mitglieder", "👥 Members"),
             T("`/registrieren` (jeder selbst) · `/ich` · `/mitglied hinzufuegen` · `/mitglied liste` · `/mitglied info` · "
               "`/mitglied bearbeiten` · `/mitglied entfernen` · `/mitglied import`",
               "`/register` (everyone) · `/me` · `/member add` · `/member list` · `/member info` · "
               "`/member edit` · `/member remove` · `/member import`")),
            (T("🎁 Geschenkcodes", "🎁 Gift codes"),
             T("`/code einloesen` · `/code liste` · `/code status` · `/code automatisch` – oder Code einfach in den Code-Kanal posten",
               "`/code redeem` · `/code list` · `/code status` · `/code auto` – or just post the code in the code channel")),
            (T("⏰ Events", "⏰ Events"),
             T("`/event neu` · `/event vorlage` · `/event liste` · `/event verschieben` · `/event pause` · `/event loeschen` · `/event kalender` · `/spielzeit`",
               "`/event new` · `/event preset` · `/event list` · `/event move` · `/event pause` · `/event delete` · `/event calendar` · `/gametime`")),
            (T("🐻 Bärenfalle", "🐻 Bear trap"),
             T("`/baer import` (Screenshot) · `/baer eintragen` · `/baer letzte` · `/baer statistik` · `/baer spieler` · `/baer loeschen`",
               "`/bear import` (screenshot) · `/bear enter` · `/bear last` · `/bear stats` · `/bear player` · `/bear delete`")),
            (T("✅ Teilnahme", "✅ Attendance"),
             T("`/teilnahme umfrage` · `/teilnahme import` · `/teilnahme bericht`",
               "`/attendance poll` · `/attendance import` · `/attendance report`")),
            (T("💪 Macht & Staat", "💪 Power & state"),
             T("`/allianz` · `/macht import` · `/macht setzen` · `/macht ranking` · `/macht verlauf` · `/staat import` · `/staat ranking`",
               "`/alliance` · `/power import` · `/power set` · `/power ranking` · `/power history` · `/state import` · `/state ranking`")),
            (T("🏛️ Minister", "🏛️ Ministers"),
             T("Im Kanal 🏛️-svs-minister per Knopf bewerben · `/minister autoplan` · `/minister bewerbungen` · `/minister sheet` · "
               "`/minister buchen` · `/minister plan` · `/minister freigeben` · `/minister leeren` · `/minister posten` · `/minister panel`",
               "Apply with the button in 🏛️-svs-minister · `/minister autoplan` · `/minister applications` · `/minister sheet` · "
               "`/minister book` · `/minister plan` · `/minister release` · `/minister clear` · `/minister positions` · `/minister panel`")),
            (T("📚 Guides", "📚 Guides"),
             T("`/guide zeigen` · `/guide senden` · `/guide hochladen` · `/guide datei` · `/guide original`",
               "`/guide show` · `/guide post` · `/guide upload` · `/guide file` · `/guide original`")),
            (T("🏳️ Andere Allianzen", "🏳️ Other alliances"),
             T("`/allianzen hinzufuegen` (z. B. BBQ, HOT, ARD) · `/allianzen liste` · `/allianzen entfernen`",
               "`/alliances add` (e.g. BBQ, HOT, ARD) · `/alliances list` · `/alliances remove`")),
            (T("🌐 Übersetzung", "🌐 Translation"),
             T("`/uebersetzung kanal` (automatisch DE/EN) · `/uebersetzung liste` · Rechtsklick auf Nachricht → Apps → **Übersetzen**",
               "`/translation channel` (automatic DE/EN) · `/translation list` · right-click a message → Apps → **Translate**")),
            (T("🖼️ Bilder & Spaß", "🖼️ Pictures & fun"),
             T("`/emojis importieren` (Helden-Bilder von eurem Allianz-Server) · `/emojis liste` · `/bnn` 🍌 · `/bananen`",
               "`/emojis import` (hero pictures from your alliance server) · `/emojis list` · `/bnn` 🍌 · `/bananas`")),
            (T("🛟 Sonstiges", "🛟 Other"),
             T("`/backup` · `/wiederherstellen` · `/info`", "`/backup` · `/restore` · `/info`")),
        ]
        for name, value in fields:
            e.add_field(name=name, value=value, inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True, view=github_view())

    @app_commands.command(name="info", description="Über diesen Bot")
    async def info(self, interaction: discord.Interaction):
        members = db.one("SELECT COUNT(*) AS n FROM members WHERE active = 1")["n"]
        text = T(f"**{BOT_NAME} {VERSION}**\nDiscord-Bot für Whiteout Survival: Geschenkcodes, Mitglieder, Events, "
                 f"Bärenfalle, Teilnahme, Macht- und Staats-Ranking, Minister-Slots.\n\n"
                 f"Entwickelt von **{AUTHOR}** – {GITHUB}\n\n"
                 f"Server: {len(self.bot.guilds)} · Mitglieder gesamt: {members}\n"
                 "Inoffizielles Fan-Tool, nicht verbunden mit Century Games.",
                 f"**{BOT_NAME} {VERSION}**\nDiscord bot for Whiteout Survival: gift codes, members, events, "
                 f"bear trap, attendance, power and state ranking, minister slots.\n\n"
                 f"Made by **{AUTHOR}** – {GITHUB}\n\n"
                 f"Servers: {len(self.bot.guilds)} · members in total: {members}\n"
                 "Unofficial fan tool, not affiliated with Century Games.")
        await interaction.response.send_message(embed=embed("ℹ️ Info", text), view=github_view())

    # ---------- Backups ----------

    @app_commands.command(name="backup", description="Datenbank sichern und als Datei schicken (nur Leiter)")
    @app_commands.guild_only()
    async def backup(self, interaction: discord.Interaction):
        if not await require_admin(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        path = await asyncio.to_thread(db.backup)
        await interaction.followup.send(T("💾 Backup erstellt. Gut aufheben – damit lässt sich alles wiederherstellen.",
                                          "💾 Backup created. Keep it safe – everything can be restored with it."),
                                        file=discord.File(path, filename=os.path.basename(path)), ephemeral=True)

    @app_commands.command(name="wiederherstellen", description="Backup-Datei einspielen (überschreibt ALLE Daten, nur Server-Admins)")
    @app_commands.describe(datei="Die .db-Datei aus /backup")
    @app_commands.guild_only()
    async def restore(self, interaction: discord.Interaction, datei: discord.Attachment):
        if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(T("⛔ Nur Server-Administratoren.", "⛔ Server administrators only."), ephemeral=True)
            return
        if not datei.filename.endswith(".db"):
            await interaction.response.send_message(T("Bitte eine .db-Datei aus `/backup` anhängen.",
                                                      "Please attach a .db file from `/backup`."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "restore.db")
            await datei.save(path)
            with open(path, "rb") as f:
                if not f.read(16).startswith(b"SQLite format 3"):
                    await interaction.followup.send(T("Das ist keine gültige Backup-Datei.", "That is not a valid backup file."), ephemeral=True)
                    return
            await asyncio.to_thread(db.restore, path)
        await interaction.followup.send(embed=embed(T("✅ Wiederhergestellt", "✅ Restored"),
                                                    T("Der vorherige Stand wurde vorher noch gesichert.",
                                                      "The previous state was backed up first."), WARN), ephemeral=True)


def server_blueprint_missing(me):
    from core import server_blueprint
    return server_blueprint.missing_permissions(me)


class MoveSelect(discord.ui.Select):
    def __init__(self, cog, found):
        options = [discord.SelectOption(label=(f"[{c['tag']}] {c['name']}".strip() if c["tag"] else str(c["guild_id"]))[:100],
                                        description=T(f"Staat {c['state'] or '?'} · {c['members']} Mitglieder · {c['events']} Events",
                                                      f"State {c['state'] or '?'} · {c['members']} members · {c['events']} events")[:100],
                                        value=str(c["guild_id"])) for c in found]
        super().__init__(placeholder=T("Alten Server auswählen …", "Pick the old server …"), options=options)
        self.cog = cog

    async def callback(self, interaction: discord.Interaction):
        self.view.choice = int(self.values[0])
        self.view.go.disabled = False
        await interaction.response.edit_message(view=self.view)


class MoveView(discord.ui.View):
    def __init__(self, cog, found):
        super().__init__(timeout=600)
        self.cog, self.choice = cog, None
        self.add_item(MoveSelect(cog, found))
        self.go = discord.ui.Button(label=T("Umzug starten", "Start move"), emoji="📦", style=discord.ButtonStyle.success, disabled=True)
        self.go.callback = self._go
        self.add_item(self.go)

    async def _go(self, interaction: discord.Interaction):
        if self.choice is None:
            return
        self.stop()
        await self.cog.run_move(interaction, self.choice)


async def setup(bot: commands.Bot):
    await bot.add_cog(Setup(bot))

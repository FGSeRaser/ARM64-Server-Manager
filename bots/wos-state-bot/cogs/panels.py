"""
Click panels: one message with buttons, everything else happens in small private windows.

- Member panel (registration channel): register with ID + name, then click the furnace level, profile, power, events, codes
- Leader panel (control channel): codes, events, polls, members, rankings, backup … all with buttons

The buttons keep working after a restart (DynamicItem). Answers are private (only the clicker sees them).
"""
import logging

import discord
from discord import app_commands
from discord.ext import commands

from core import db, emojis
from core.i18n import T, UserError, use_user, use_guild
from core.util import embed, is_admin, require_admin, utcnow, from_iso, ts, log, GOOD, WARN
from cogs.members import valid_fid, get_member, member_card

log_ = logging.getLogger("panels")

# action -> (emoji, German label, English label, style, row)
MEMBER_BUTTONS = {
    "register": ("📝", "Registrieren", "Register", discord.ButtonStyle.success, 0),
    "furnace": ("🔥", "Ofen ändern", "Change furnace", discord.ButtonStyle.primary, 0),
    "profile": ("👤", "Mein Profil", "My profile", discord.ButtonStyle.secondary, 0),
    "power": ("💪", "Macht eintragen", "Enter power", discord.ButtonStyle.secondary, 1),
    "events": ("⏰", "Nächste Events", "Next events", discord.ButtonStyle.secondary, 1),
    "codes": ("🎁", "Meine Codes", "My codes", discord.ButtonStyle.secondary, 1),
    "guides": ("📚", "Guides", "Guides", discord.ButtonStyle.secondary, 2),
    "calendar": ("📅", "Event-Kalender", "Event calendar", discord.ButtonStyle.secondary, 2),
    "friend": ("🤝", "Ich bin Freund/Gast", "I'm a friend/guest", discord.ButtonStyle.secondary, 2),
    "alliance": ("🏳️", "Andere Allianz", "Other alliance", discord.ButtonStyle.secondary, 2),
    "minister": ("🏛️", "SvS-Minister bewerben", "Apply for SvS minister", discord.ButtonStyle.secondary, 3),
}
LEADER_BUTTONS = {
    "l_code": ("🎁", "Code einlösen", "Redeem code", discord.ButtonStyle.success, 0),
    "l_codes": ("📜", "Code-Liste", "Code list", discord.ButtonStyle.secondary, 0),
    "l_event": ("⏰", "Event anlegen", "Create event", discord.ButtonStyle.success, 0),
    "l_events": ("📅", "Events", "Events", discord.ButtonStyle.secondary, 0),
    "l_poll": ("📋", "Umfrage starten", "Start poll", discord.ButtonStyle.primary, 0),
    "l_members": ("👥", "Mitgliederliste", "Member list", discord.ButtonStyle.secondary, 1),
    "l_addmember": ("➕", "Mitglied hinzufügen", "Add member", discord.ButtonStyle.secondary, 1),
    "l_alliance": ("❄️", "Allianz", "Alliance", discord.ButtonStyle.secondary, 1),
    "l_power": ("💪", "Macht-Ranking", "Power ranking", discord.ButtonStyle.secondary, 1),
    "l_state": ("🏰", "Staats-Ranking", "State ranking", discord.ButtonStyle.secondary, 1),
    "l_bear": ("🐻", "Bär-Statistik", "Bear stats", discord.ButtonStyle.secondary, 2),
    "l_attendance": ("📊", "Teilnahme", "Attendance", discord.ButtonStyle.secondary, 2),
    "l_minister": ("🏛️", "Minister heute", "Ministers today", discord.ButtonStyle.secondary, 2),
    "l_settings": ("⚙️", "Einstellungen", "Settings", discord.ButtonStyle.secondary, 2),
    "l_backup": ("💾", "Backup", "Backup", discord.ButtonStyle.secondary, 2),
    "l_alliances": ("🏳️", "Allianzen hinzufügen", "Add alliances", discord.ButtonStyle.secondary, 3),
    "l_calendar": ("📅", "Kalender", "Calendar", discord.ButtonStyle.secondary, 3),
    "l_translate": ("🌐", "Übersetzung hier an/aus", "Translation here on/off", discord.ButtonStyle.secondary, 3),
    "l_times": ("🕒", "Event-Zeiten (CJ, Canyon)", "Event times (CJ, Canyon)", discord.ButtonStyle.primary, 4),
    "l_daily": ("📋", "Tagesnachricht jetzt", "Daily message now", discord.ButtonStyle.secondary, 4),
    "l_plan": ("📅", "Event-Plan 14 Tage", "Event plan 14 days", discord.ButtonStyle.secondary, 4),
    "l_svs": ("⚔️", "Nächstes SvS", "Next SvS", discord.ButtonStyle.secondary, 4),
}


# ---------- Private answers when existing commands are reused ----------

class _PrivateResponse:
    def __init__(self, response):
        self._r = response

    def __getattr__(self, name):
        return getattr(self._r, name)

    async def send_message(self, *args, **kwargs):
        kwargs["ephemeral"] = True
        return await self._r.send_message(*args, **kwargs)

    async def defer(self, **kwargs):
        kwargs["ephemeral"] = True
        kwargs.setdefault("thinking", True)
        return await self._r.defer(**kwargs)


class _PrivateFollowup:
    def __init__(self, followup):
        self._f = followup

    def __getattr__(self, name):
        return getattr(self._f, name)

    async def send(self, *args, **kwargs):
        kwargs["ephemeral"] = True
        return await self._f.send(*args, **kwargs)


class Private:
    """The interaction, but every answer is private. channel= can point public output elsewhere."""

    def __init__(self, interaction: discord.Interaction, channel=None):
        self._i = interaction
        self.response = _PrivateResponse(interaction.response)
        self.followup = _PrivateFollowup(interaction.followup)
        if channel is not None:
            self.channel = channel

    def __getattr__(self, name):
        return getattr(self._i, name)


async def run_command(bot: commands.Bot, interaction: discord.Interaction, path: str, channel=None, **kwargs) -> None:
    """Runs an existing slash command for a button click, privately."""
    command = bot.tree.get_command(path.split()[0])
    for part in path.split()[1:]:
        command = command.get_command(part)
    try:
        await command.callback(command.binding, Private(interaction, channel), **kwargs)
    except UserError as error:
        await send_private(interaction, f"⚠️ {error.text()}")
    except Exception as error:
        log_.exception("Panel %s", path)
        await send_private(interaction, T(f"⚠️ Fehler: {error}", f"⚠️ Error: {error}"))


async def send_private(interaction: discord.Interaction, content=None, **kwargs):
    kwargs["ephemeral"] = True
    if interaction.response.is_done():
        return await interaction.followup.send(content, **kwargs)
    return await interaction.response.send_message(content, **kwargs)


def linked_member(interaction: discord.Interaction):
    return db.one("SELECT * FROM members WHERE guild_id = ? AND discord_id = ? AND active = 1 ORDER BY updated_at DESC",
                  interaction.guild.id, interaction.user.id)


# ---------- Registration ----------

class FurnaceSelect(discord.ui.Select):
    def __init__(self, fid: str, finish: bool):
        options = [discord.SelectOption(label=label, value=value, emoji=emojis.get(icon) or "🔥") for value, icon, label in emojis.FURNACES]
        super().__init__(placeholder=T("Deine Ofenstufe auswählen …", "Choose your furnace level …"), options=options)
        self.fid, self.finish = fid, finish

    async def callback(self, interaction: discord.Interaction):
        use_user(interaction)
        gid = interaction.guild.id
        m = get_member(gid, self.fid)
        if m is None:
            await interaction.response.edit_message(content=T("Nicht gefunden.", "Not found."), embed=None, view=None)
            return
        members_cog = interaction.client.get_cog("Members")
        members_cog.save_member(gid, self.fid, m["name"], None, self.values[0])
        role_note = await give_member_role(interaction) if self.finish else ""
        card = member_card(get_member(gid, self.fid))
        title = T("✅ Fertig eingerichtet!", "✅ All set!") if self.finish else T("✅ Ofen gespeichert", "✅ Furnace saved")
        text = T("Geschenkcodes bekommst du ab jetzt automatisch ins Spiel-Postfach.",
                 "From now on you get every gift code automatically in your in-game mail.") if self.finish else ""
        await interaction.response.edit_message(content=None, embeds=[embed(title, text + role_note, GOOD), card], view=None)


class FurnaceView(discord.ui.View):
    def __init__(self, fid: str, finish: bool):
        super().__init__(timeout=900)
        self.add_item(FurnaceSelect(fid, finish))


async def give_member_role(interaction: discord.Interaction) -> str:
    role_id = db.settings(interaction.guild.id)["member_role_id"]
    if not role_id or not isinstance(interaction.user, discord.Member):
        return ""
    role = interaction.guild.get_role(role_id)
    if role is None or role in interaction.user.roles:
        return ""
    try:
        await interaction.user.add_roles(role, reason="WOS State Bot: registriert")
        return T(f"\nDu hast jetzt die Rolle {role.mention} und siehst alle Kanäle.", f"\nYou now have the role {role.mention} and can see all channels.")
    except discord.HTTPException:
        await log(interaction.client, interaction.guild.id,
                  f"⚠️ Konnte {interaction.user.mention} die Rolle {role.name} nicht geben – Bot-Rolle muss über der Rolle stehen und 'Rollen verwalten' haben.",
                  f"⚠️ Could not give {interaction.user.mention} the role {role.name} – the bot role must be above it and have 'Manage Roles'.")
        return ""


async def toggle_friend(interaction: discord.Interaction) -> None:
    """Guests click once to get the friends role (chat + guides), click again to remove it."""
    role_id = db.settings(interaction.guild.id)["friend_role_id"]
    role = interaction.guild.get_role(role_id) if role_id else None
    if role is None or not isinstance(interaction.user, discord.Member):
        await send_private(interaction, T("Hier gibt es keine Freunde-Rolle. Frag einen Leiter.", "There is no friends role here. Ask a leader."))
        return
    try:
        if role in interaction.user.roles:
            await interaction.user.remove_roles(role, reason="WOS State Bot: Freund/Gast aus")
            await send_private(interaction, T(f"Rolle {role.mention} entfernt.", f"Role {role.mention} removed."))
        else:
            await interaction.user.add_roles(role, reason="WOS State Bot: Freund/Gast")
            await send_private(interaction, T(f"🤝 Willkommen! Du hast jetzt die Rolle {role.mention} und siehst Chat und Guides.\n"
                                              f"Bist du in unserer Allianz? Dann lieber **📝 Registrieren**, dann bekommst du auch die Geschenkcodes.",
                                              f"🤝 Welcome! You now have the role {role.mention} and can see chat and guides.\n"
                                              f"Are you in our alliance? Then better **📝 Register**, so you also get the gift codes."))
    except discord.HTTPException:
        await send_private(interaction, T("Konnte die Rolle nicht vergeben – Bot-Rolle muss über der Freunde-Rolle stehen.",
                                          "Could not give the role – the bot role must be above the friends role."))


class RegisterModal(discord.ui.Modal):
    def __init__(self, state):
        super().__init__(title=T("Registrieren", "Register"))
        self.fid = discord.ui.TextInput(label=T("Spieler-ID (Profil im Spiel)", "Player ID (in-game profile)"),
                                        placeholder="12345678", min_length=5, max_length=12)
        self.name = discord.ui.TextInput(label=T("Name im Spiel", "Name in game"), max_length=40)
        self.state = discord.ui.TextInput(label=T("Staat (nur wenn ein anderer)", "State (only if a different one)"),
                                          placeholder=str(state or ""), required=False, max_length=5)
        for item in (self.fid, self.name, self.state):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        gid = interaction.guild.id
        try:
            fid = valid_fid(self.fid.value)
        except UserError as error:
            await interaction.response.send_message(f"⚠️ {error.text()}", ephemeral=True)
            return
        state = int(self.state.value) if self.state.value.strip().isdigit() else db.settings(gid)["state"]
        if not state:
            await interaction.response.send_message(T("Die Leiter müssen zuerst den Staat festlegen (`/setup grundlagen`).",
                                                      "The leaders have to set the state first (`/setup basics`)."), ephemeral=True)
            return
        existing = get_member(gid, fid)
        if existing and existing["discord_id"] and existing["discord_id"] != interaction.user.id:
            await interaction.response.send_message(T("Diese ID ist schon mit einem anderen Discord-Konto verknüpft. Frag einen Leiter.",
                                                      "This ID is already linked to another Discord account. Ask a leader."), ephemeral=True)
            return
        new = interaction.client.get_cog("Members").save_member(gid, fid, self.name.value, state, "", discord_id=interaction.user.id)
        if new:
            await log(interaction.client, gid, f"👤 {interaction.user.mention} hat sich registriert: {self.name.value} ({fid})",
                      f"👤 {interaction.user.mention} registered: {self.name.value} ({fid})")
        await interaction.response.send_message(
            embed=embed(T("Fast fertig! 🔥", "Almost done! 🔥"),
                        T(f"**{self.name.value}** · ID `{fid}` · Staat {state}\n\nJetzt nur noch deine **Ofenstufe** anklicken:",
                          f"**{self.name.value}** · ID `{fid}` · state {state}\n\nNow just click your **furnace level**:")),
            view=FurnaceView(fid, finish=True), ephemeral=True)


class PowerModal(discord.ui.Modal):
    def __init__(self, fid: str):
        super().__init__(title=T("Macht eintragen", "Enter power"))
        self.fid = fid
        self.value = discord.ui.TextInput(label=T("Deine Macht (z. B. 45.3M)", "Your power (e.g. 45.3M)"), max_length=20)
        self.add_item(self.value)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        await run_command(interaction.client, interaction, "macht setzen", mitglied=self.fid, macht=self.value.value)


# ---------- Leader dialogs ----------

class CodeModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title=T("Geschenkcode einlösen", "Redeem gift code"))
        self.code = discord.ui.TextInput(label="Code", placeholder="WOSHAPPY2026", max_length=24)
        self.add_item(self.code)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        s = db.settings(interaction.guild.id)
        channel = interaction.client.get_channel(s["code_channel_id"]) if s["code_channel_id"] else None
        await run_command(interaction.client, interaction, "code einloesen", channel=channel, code=self.code.value.strip())


class AddMemberModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title=T("Mitglied hinzufügen", "Add member"))
        self.fid = discord.ui.TextInput(label=T("Spieler-ID", "Player ID"), min_length=5, max_length=12)
        self.name = discord.ui.TextInput(label=T("Name im Spiel", "Name in game"), max_length=40)
        self.furnace = discord.ui.TextInput(label=T("Ofen (z. B. 30 oder FC5)", "Furnace (e.g. 30 or FC5)"), required=False, max_length=8)
        for item in (self.fid, self.name, self.furnace):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        await run_command(interaction.client, interaction, "mitglied hinzufuegen",
                          spieler_id=self.fid.value, name=self.name.value, ofen=self.furnace.value)


class PollModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title=T("Umfrage starten", "Start poll"))
        self.event = discord.ui.TextInput(label=T("Wofür? (z. B. Foundry, SvS)", "What for? (e.g. Foundry, SvS)"), max_length=60)
        self.add_item(self.event)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        from cogs.attendance import create_session, poll_embed, poll_view
        s = db.settings(interaction.guild.id)
        channel = interaction.client.get_channel(s["reminder_channel_id"]) if s["reminder_channel_id"] else interaction.channel
        sid = create_session(interaction.guild.id, self.event.value, utcnow().date(), channel.id, interaction.user.id)
        session = db.one("SELECT * FROM attendance_sessions WHERE id = ?", sid)
        ping = f"<@&{s['event_role_id']}>" if s["event_role_id"] else ""
        use_guild(interaction.guild.id)
        headline = T(f"📋 Umfrage: **{self.event.value}** – bist du dabei?", f"📋 Poll: **{self.event.value}** – are you in?")
        msg = await channel.send(content=f"{ping} {headline}".strip(), embed=poll_embed(session), view=poll_view(sid),
                                 allowed_mentions=discord.AllowedMentions(roles=True))
        db.run("UPDATE attendance_sessions SET message_id = ? WHERE id = ?", msg.id, sid)
        use_user(interaction)
        await interaction.response.send_message(T(f"📋 Umfrage gepostet in {channel.mention}.", f"📋 Poll posted in {channel.mention}."),
                                                ephemeral=True)


class EventStartModal(discord.ui.Modal):
    def __init__(self, preset: str):
        super().__init__(title=preset[:45])
        self.preset = preset
        reset = preset.startswith("Tagesreset")
        self.start = discord.ui.TextInput(label=T("Start in Spielzeit (UTC)", "Start in game time (UTC)"), required=not reset,
                                          placeholder=T("20:30 · morgen 20:30 · 26.10.2026 20:30", "20:30 · tomorrow 20:30 · 2026-10-26 20:30"),
                                          max_length=30)
        self.duration = discord.ui.TextInput(label=T("Dauer: 30 · 2h · 3d (leer = Vorschlag)", "Duration: 30 · 2h · 3d (empty = default)"),
                                             required=False, max_length=12)
        self.add_item(self.start)
        self.add_item(self.duration)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        dauer = self.duration.value.strip()
        await run_command(interaction.client, interaction, "event vorlage",
                          event=app_commands.Choice(name=self.preset, value=self.preset), start=self.start.value.strip(),
                          wiederholung=None, vorwarnung="30,10,0", dauer=dauer, rolle=None, kanal=None)


class PresetSelect(discord.ui.Select):
    def __init__(self):
        from cogs.events import PRESETS
        from core.i18n import pick, current
        options = [discord.SelectOption(label=pick(current() if current() != "both" else "de", p["de"], p["en"]), value=key,
                                        description=key if key != p["de"] else None)
                   for key, p in PRESETS.items()]
        super().__init__(placeholder=T("Welches Event?", "Which event?"), options=options)

    async def callback(self, interaction: discord.Interaction):
        use_user(interaction)
        if not is_admin(interaction.user, interaction.guild.id):
            await interaction.response.send_message("⛔", ephemeral=True)
            return
        await interaction.response.send_modal(EventStartModal(self.values[0]))


class PresetView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=600)
        self.add_item(PresetSelect())


# ---------- The panel buttons ----------

class PanelButton(discord.ui.DynamicItem[discord.ui.Button], template=r"pnl:(?P<action>[a-z_]+)"):
    def __init__(self, action: str):
        emoji, de, en, style, row = MEMBER_BUTTONS.get(action) or LEADER_BUTTONS.get(action) or ("❔", action, action, discord.ButtonStyle.secondary, 0)
        super().__init__(discord.ui.Button(label=T(de, en), emoji=emoji, style=style, row=row, custom_id=f"pnl:{action}"))
        self.action = action

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"])

    async def callback(self, interaction: discord.Interaction):
        use_user(interaction)
        if interaction.guild is None:
            return
        if self.action.startswith("l_"):
            if not is_admin(interaction.user, interaction.guild.id):
                await send_private(interaction, T("⛔ Diese Knöpfe sind nur für Leiter.", "⛔ These buttons are for leaders only."))
                return
            await self.leader(interaction)
        else:
            await self.member(interaction)

    async def member(self, interaction: discord.Interaction):
        bot, gid = interaction.client, interaction.guild.id
        me = linked_member(interaction)
        if self.action == "guides":
            from cogs.guides import GuideView
            await send_private(interaction, T("Welchen Guide möchtest du sehen?", "Which guide do you want to see?"), view=GuideView())
            return
        if self.action == "friend":
            await toggle_friend(interaction)
            return
        if self.action == "alliance":
            from cogs.alliances import AllianceSelectView, all_alliances
            if not all_alliances(gid):
                await toggle_friend(interaction)
                return
            await send_private(interaction, T("Aus welcher Allianz bist du?", "Which alliance are you from?"), view=AllianceSelectView(gid))
            return
        if self.action == "minister":
            from cogs.minister import start_application
            await start_application(interaction)
            return
        if self.action == "calendar":
            from cogs.events import calendar_embed
            await send_private(interaction, embed=calendar_embed(gid))
            return
        if self.action == "register":
            if me:
                role_note = await give_member_role(interaction)      # e.g. after a server move: role back at once
                await send_private(interaction, embeds=[embed(T("Du bist schon registriert ✅", "You are already registered ✅"),
                                                              T("Ofen ändern? Einfach unten auswählen.", "Change your furnace? Just pick it below.")
                                                              + role_note),
                                                        member_card(me)], view=FurnaceView(me["fid"], finish=False))
                return
            await interaction.response.send_modal(RegisterModal(db.settings(gid)["state"]))
            return
        if me is None:
            await send_private(interaction, T("Du bist noch nicht registriert. Drück zuerst auf **📝 Registrieren**.",
                                              "You are not registered yet. Press **📝 Register** first."))
            return
        if self.action == "furnace":
            await send_private(interaction, T("Deine neue Ofenstufe:", "Your new furnace level:"), view=FurnaceView(me["fid"], finish=False))
        elif self.action == "profile":
            await send_private(interaction, embed=member_card(me))
        elif self.action == "power":
            await interaction.response.send_modal(PowerModal(me["fid"]))
        elif self.action == "events":
            await run_command(bot, interaction, "event liste")
        elif self.action == "codes":
            rows = db.q("SELECT g.code, g.added_at, r.status FROM gift_codes g LEFT JOIN code_redemptions r "
                        "ON r.guild_id = g.guild_id AND r.code = g.code AND r.fid = ? WHERE g.guild_id = ? "
                        "ORDER BY g.added_at DESC LIMIT 15", me["fid"], gid)
            from core.wos_api import result_text
            lines = [f"`{r['code']}` · {result_text(r['status'])} · {ts(from_iso(r['added_at']), 'R')}" for r in rows]
            await send_private(interaction, embed=embed(T("🎁 Deine Codes", "🎁 Your codes"),
                                                        "\n".join(lines) or T("Noch keine Codes.", "No codes yet.")))

    async def leader(self, interaction: discord.Interaction):
        bot, a = interaction.client, self.action
        if a == "l_code":
            await interaction.response.send_modal(CodeModal())
        elif a == "l_addmember":
            await interaction.response.send_modal(AddMemberModal())
        elif a == "l_poll":
            await interaction.response.send_modal(PollModal())
        elif a == "l_alliances":
            from cogs.alliances import AddAlliancesModal
            await interaction.response.send_modal(AddAlliancesModal(bot.get_cog("Alliances")))
        elif a == "l_calendar":
            from cogs.events import calendar_embed
            await send_private(interaction, embed=calendar_embed(interaction.guild.id))
        elif a == "l_translate":
            from cogs.translate import toggle_channel
            await send_private(interaction, toggle_channel(interaction.guild.id, interaction.channel))
        elif a == "l_times":
            from cogs.svs import EventTimesView
            await send_private(interaction, T("Feste Uhrzeiten (UTC). Ohne feste Zeit fragt der Bot einen Tag vorher hier nach.",
                                              "Fixed times (UTC). Without a fixed time the bot asks here one day before."),
                               view=EventTimesView(interaction.guild.id))
        elif a == "l_daily":
            await run_command(bot, interaction, "eventplan jetzt")
        elif a == "l_plan":
            await run_command(bot, interaction, "eventplan woche")
        elif a == "l_svs":
            await run_command(bot, interaction, "svs naechstes")
        elif a == "l_event":
            await send_private(interaction, T("Welches Event soll angelegt werden?", "Which event should be created?"), view=PresetView())
        else:
            commands_ = {
                "l_codes": ("code liste", {}), "l_events": ("event liste", {}),
                "l_members": ("mitglied liste", {"sortierung": None, "ehemalige": False}),
                "l_alliance": ("allianz", {}), "l_power": ("macht ranking", {"tage": 7, "anzahl": 30}),
                "l_state": ("staat ranking", {"diagramm": True}), "l_bear": ("baer statistik", {"falle": None, "anzahl": 10}),
                "l_attendance": ("teilnahme bericht", {"tage": 30, "event": ""}),
                "l_minister": ("minister plan", {"tag": "", "posten": ""}),
                "l_settings": ("setup anzeigen", {}), "l_backup": ("backup", {}),
            }
            path, kwargs = commands_[a]
            await run_command(bot, interaction, path, **kwargs)


def panel_view(buttons: dict) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for action in buttons:
        view.add_item(PanelButton(action))
    return view


def member_panel_embed(guild_id: int) -> discord.Embed:
    s = db.settings(guild_id)
    fc = " ".join(emojis.text(n) for n in ("f30", "fc1", "fc3", "fc5", "fc8", "fc10") if emojis.text(n))
    e = embed(T("❄️ Willkommen in der Allianz!", "❄️ Welcome to the alliance!"),
              T(f"**So richtest du dich in 30 Sekunden ein:**\n"
                f"1️⃣ **📝 Registrieren** drücken und Spieler-ID + Namen eingeben (die ID steht im Spiel im Profil)\n"
                f"2️⃣ Deine Ofenstufe anklicken {fc}\n"
                f"3️⃣ Fertig! Ab jetzt bekommst du **jeden Geschenkcode automatisch** ins Spiel-Postfach.\n\n"
                f"Mit den anderen Knöpfen siehst du dein Profil, trägst deine Macht ein, schaust die nächsten Events oder die Guides an.\n\n"
                f"🤝 **Nicht in unserer Allianz?** Drück **🏳️ Andere Allianz** (oder „Ich bin Freund/Gast“) – dann siehst du Chat, Kalender und Guides.",
                f"**Set yourself up in 30 seconds:**\n"
                f"1️⃣ Press **📝 Register** and enter your player ID + name (the ID is in your in-game profile)\n"
                f"2️⃣ Click your furnace level {fc}\n"
                f"3️⃣ Done! From now on you get **every gift code automatically** in your in-game mail.\n\n"
                f"With the other buttons you see your profile, enter your power, check the next events or the guides.\n\n"
                f"🤝 **Not in our alliance?** Press **🏳️ Other alliance** (or \"I'm a friend/guest\") – then you see chat, calendar and guides."))
    if s["alliance_tag"]:
        e.set_author(name=f"[{s['alliance_tag']}] {s['alliance_name'] or ''} · {T('Staat', 'State')} {s['state'] or '?'}")
    return e


def leader_panel_embed(guild_id: int) -> discord.Embed:
    return embed(T("🛠️ Leiter-Steuerung", "🛠️ Leader controls"),
                 T("Alles mit einem Klick. Antworten siehst nur du.\n\n"
                   "**Zeile 1:** Codes, Events, Umfragen\n**Zeile 2:** Mitglieder und Rankings\n**Zeile 3:** Auswertungen, Einstellungen, Backup\n**Zeile 4:** Allianzen, Kalender, Übersetzung\n**Zeile 5:** Event-Zeiten, Tagesnachricht, Event-Plan, nächstes SvS\n\n"
                   "Screenshots (Bär, Macht, Staat) einfach mit `/baer import`, `/macht import` oder `/staat import` hochladen. "
                   "Nach einer Bärenfalle reicht es, das Bild in den Kanal zu posten.",
                   "Everything with one click. Only you see the answers.\n\n"
                   "**Row 1:** codes, events, polls\n**Row 2:** members and rankings\n**Row 3:** reports, settings, backup\n**Row 4:** alliances, calendar, translation\n**Row 5:** event times, daily message, event plan, next SvS\n\n"
                   "Upload screenshots (bear, power, state) with `/bear import`, `/power import` or `/state import`. "
                   "After a bear trap it is enough to post the picture in the channel."), WARN)


class Panels(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(PanelButton)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(PanelButton)

    @commands.Cog.listener()
    async def on_ready(self):
        """After an update: bring the panels already posted up to date (new buttons appear by themselves)."""
        if getattr(self, "_refreshed", False):
            return
        self._refreshed = True
        for guild in self.bot.guilds:
            try:
                await self.refresh(guild)
            except Exception:
                log_.exception("Panel-Update %s", guild.id)

    async def refresh(self, guild: discord.Guild) -> int:
        from core.server_blueprint import layout_get
        done = 0
        channels = [guild.get_channel(layout_get(guild.id, k) or 0) for k in ("ch:control", "ch:registration")]
        for channel in [c for c in channels if c is not None]:
            try:
                async for msg in channel.history(limit=50):
                    if msg.author.id != self.bot.user.id or not msg.components:
                        continue
                    ids = [getattr(c, "custom_id", "") or "" for row in msg.components for c in getattr(row, "children", [])]
                    if not any(i.startswith("pnl:") for i in ids):
                        continue
                    use_guild(guild.id)
                    leader = any(i[4:] in LEADER_BUTTONS for i in ids if i.startswith("pnl:"))
                    if leader:
                        await msg.edit(embed=leader_panel_embed(guild.id), view=panel_view(LEADER_BUTTONS))
                    else:
                        await msg.edit(embed=member_panel_embed(guild.id), view=panel_view(MEMBER_BUTTONS))
                    done += 1
            except discord.HTTPException:
                continue
        return done

    async def post(self, interaction: discord.Interaction, kind: str, channel: discord.TextChannel) -> None:
        use_guild(interaction.guild.id)          # the panel is public: server language
        if kind == "leiter":
            e, view = leader_panel_embed(interaction.guild.id), panel_view(LEADER_BUTTONS)
        else:
            e, view = member_panel_embed(interaction.guild.id), panel_view(MEMBER_BUTTONS)
        await channel.send(embed=e, view=view)
        use_user(interaction)
        await interaction.response.send_message(T(f"✅ Panel gepostet in {channel.mention}.", f"✅ Panel posted in {channel.mention}."),
                                                ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Panels(bot))

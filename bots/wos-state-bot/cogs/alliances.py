"""
Other alliances on the server (state Discord): each gets a role [TAG] and its own diplomacy channel
(visible to that alliance + our leadership). Guests pick their alliance with a button and also get the friends role
(community chat + guides). Our own alliance is the one from /setup grundlagen.
"""
import random

import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.i18n import T, use_user
from core.util import embed, require_admin, is_admin, log, GOOD

ALLIANCE_COLORS = [(231, 76, 60), (230, 126, 34), (241, 196, 15), (46, 204, 113), (26, 188, 156), (52, 152, 219),
                   (155, 89, 182), (233, 30, 99), (149, 165, 166), (121, 85, 72)]


def _table():
    db.run("CREATE TABLE IF NOT EXISTS alliances (guild_id INTEGER, tag TEXT, name TEXT DEFAULT '', role_id INTEGER, "
           "channel_id INTEGER, PRIMARY KEY (guild_id, tag))")


def all_alliances(guild_id: int):
    _table()
    return db.q("SELECT * FROM alliances WHERE guild_id = ? ORDER BY tag", guild_id)


def clean_tag(text: str) -> str:
    return "".join(c for c in (text or "").strip("[] ").upper() if c.isalnum())[:6]


async def add_alliance(guild: discord.Guild, tag: str, name: str = "") -> tuple:
    """Creates role + diplomacy channel. Returns (row, created?)."""
    _table()
    gid = guild.id
    existing = db.one("SELECT * FROM alliances WHERE guild_id = ? AND tag = ?", gid, tag)
    if existing and guild.get_role(existing["role_id"] or 0):
        return existing, False
    reason = f"WOS State Bot: Allianz {tag}"
    role = discord.utils.get(guild.roles, name=f"[{tag}]")
    if role is None:
        role = await guild.create_role(name=f"[{tag}]", colour=discord.Colour.from_rgb(*random.choice(ALLIANCE_COLORS)),
                                       hoist=True, mentionable=True, reason=reason)
    from core.server_blueprint import layout_get, layout_set, BOT_PERMS
    s = db.settings(gid)
    leader = guild.get_role(s["admin_role_id"] or 0)
    category = guild.get_channel(layout_get(gid, "cat:diplomacy") or 0)
    overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False),
                  guild.me: discord.PermissionOverwrite(**BOT_PERMS),
                  role: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, read_message_history=True)}
    if leader is not None:
        overwrites[leader] = discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True,
                                                         read_message_history=True, manage_messages=True)
    if category is None:
        cat_rights = {k: v for k, v in overwrites.items() if k is not role}
        category = await guild.create_category("🤝 Diplomacy", overwrites=cat_rights, reason=reason)
        layout_set(gid, "cat:diplomacy", category.id)
    channel_name = f"🤝-{tag.lower()}"
    channel = discord.utils.get(category.text_channels, name=channel_name)
    if channel is None:
        own = s["alliance_tag"] or "?"
        channel = await guild.create_text_channel(channel_name, category=category, overwrites=overwrites, reason=reason,
                                                  topic=f"[{tag}] {name} ↔ [{own}] – diplomacy / Absprachen")
    db.run("INSERT OR REPLACE INTO alliances (guild_id, tag, name, role_id, channel_id) VALUES (?, ?, ?, ?, ?)",
           gid, tag, name[:40], role.id, channel.id)
    return db.one("SELECT * FROM alliances WHERE guild_id = ? AND tag = ?", gid, tag), True


async def tag_autocomplete(interaction: discord.Interaction, current: str):
    return [app_commands.Choice(name=f"[{r['tag']}] {r['name']}".strip(), value=r["tag"])
            for r in all_alliances(interaction.guild.id) if current.upper() in r["tag"]][:25]


class AllianceSelect(discord.ui.Select):
    """Guests: 'I'm from alliance …' -> role [TAG] + friends role."""

    def __init__(self, guild_id: int):
        rows = all_alliances(guild_id)
        options = [discord.SelectOption(label=f"[{r['tag']}] {r['name']}".strip()[:100], value=r["tag"], emoji="🏳️") for r in rows[:24]]
        options.append(discord.SelectOption(label=T("Keine / andere – nur Gast", "None / other – guest only"), value="-", emoji="🤝"))
        super().__init__(placeholder=T("Aus welcher Allianz bist du?", "Which alliance are you from?"), options=options)

    async def callback(self, interaction: discord.Interaction):
        use_user(interaction)
        guild, user = interaction.guild, interaction.user
        s = db.settings(guild.id)
        give, remove = [], []
        friend = guild.get_role(s["friend_role_id"] or 0)
        if friend is not None:
            give.append(friend)
        for r in all_alliances(guild.id):
            role = guild.get_role(r["role_id"] or 0)
            if role is None:
                continue
            (give if r["tag"] == self.values[0] else remove).append(role)
        try:
            if remove:
                await user.remove_roles(*[r for r in remove if r in user.roles], reason="WOS State Bot: Allianz gewechselt")
            await user.add_roles(*give, reason="WOS State Bot: Allianz gewählt")
        except discord.HTTPException:
            await interaction.response.edit_message(content=T("Konnte die Rolle nicht vergeben – Bot-Rolle muss höher stehen.",
                                                              "Could not give the role – the bot role must be higher."), view=None)
            return
        row = db.one("SELECT * FROM alliances WHERE guild_id = ? AND tag = ?", guild.id, self.values[0]) if self.values[0] != "-" else None
        text = T("🤝 Willkommen! Du siehst jetzt Community-Chat, Event-Kalender und Guides.",
                 "🤝 Welcome! You can now see the community chat, event calendar and guides.")
        if row:
            text += T(f"\nFür Absprachen mit unserer Leitung: <#{row['channel_id']}>", f"\nFor talks with our leadership: <#{row['channel_id']}>")
            await log(interaction.client, guild.id, f"🏳️ {user.mention} ist als [{row['tag']}] beigetreten.",
                      f"🏳️ {user.mention} joined as [{row['tag']}].")
        await interaction.response.edit_message(content=text, view=None)


class AllianceSelectView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=600)
        self.add_item(AllianceSelect(guild_id))


class AddAlliancesModal(discord.ui.Modal):
    def __init__(self, cog: "Alliances"):
        super().__init__(title=T("Allianzen hinzufügen", "Add alliances"))
        self.cog = cog
        self.tags = discord.ui.TextInput(label=T("Kürzel, mit Komma getrennt", "Tags, comma separated"), placeholder="BBQ, HOT, ARD", max_length=200)
        self.add_item(self.tags)

    async def on_submit(self, interaction: discord.Interaction):
        use_user(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(embed=await self.cog.add_many(interaction.guild, self.tags.value), ephemeral=True)


class Alliances(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    group = app_commands.Group(name="allianzen", description="Andere Allianzen auf dem Server (Rollen + Diplomatie-Kanäle)", guild_only=True)

    async def add_many(self, guild: discord.Guild, text: str) -> discord.Embed:
        lines = []
        for part in text.replace(";", ",").split(","):
            tag, _, name = part.strip().partition(" ")
            tag = clean_tag(tag)
            if not tag:
                continue
            if tag == clean_tag(db.settings(guild.id)["alliance_tag"] or ""):
                lines.append(T(f"[{tag}] ist eure eigene Allianz – übersprungen.", f"[{tag}] is your own alliance – skipped."))
                continue
            try:
                row, new = await add_alliance(guild, tag, name.strip())
            except discord.HTTPException as error:
                lines.append(f"[{tag}] ⚠️ {error}")
                continue
            lines.append(f"{'➕' if new else '✔️'} <@&{row['role_id']}> · <#{row['channel_id']}>")
        return embed(T("🏳️ Allianzen", "🏳️ Alliances"),
                     "\n".join(lines) + T("\n\nGäste wählen ihre Allianz im Registrierungs-Kanal über **🏳️ Andere Allianz**.",
                                         "\n\nGuests pick their alliance in the registration channel via **🏳️ Other alliance**."), GOOD)

    @group.command(name="hinzufuegen", description="Allianzen hinzufügen, z. B. BBQ, HOT, ARD (Leiter)")
    @app_commands.describe(kuerzel="Kürzel mit Komma getrennt, optional mit Namen: BBQ Grillmeister, HOT, ARD")
    async def add(self, interaction: discord.Interaction, kuerzel: str):
        if not await require_admin(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(embed=await self.add_many(interaction.guild, kuerzel), ephemeral=True)

    @group.command(name="liste", description="Alle Allianzen auf dem Server")
    async def list_(self, interaction: discord.Interaction):
        rows = all_alliances(interaction.guild.id)
        own = db.settings(interaction.guild.id)
        text = T("**Eigene Allianz:** ", "**Own alliance:** ") + f"[{own['alliance_tag'] or '?'}] {own['alliance_name'] or ''}\n\n"
        text += "\n".join(f"🏳️ <@&{r['role_id']}> {r['name']} · <#{r['channel_id']}>" for r in rows) or T("Noch keine anderen Allianzen.",
                                                                                                        "No other alliances yet.")
        await interaction.response.send_message(embed=embed(T("🏳️ Allianzen", "🏳️ Alliances"), text), ephemeral=True)

    @group.command(name="entfernen", description="Allianz entfernen (Leiter)")
    @app_commands.describe(kuerzel="Welche Allianz", aufraeumen="Rolle und Diplomatie-Kanal auch löschen")
    @app_commands.autocomplete(kuerzel=tag_autocomplete)
    async def remove(self, interaction: discord.Interaction, kuerzel: str, aufraeumen: bool = False):
        if not await require_admin(interaction):
            return
        row = db.one("SELECT * FROM alliances WHERE guild_id = ? AND tag = ?", interaction.guild.id, clean_tag(kuerzel))
        if row is None:
            await interaction.response.send_message(T("Nicht gefunden.", "Not found."), ephemeral=True)
            return
        if aufraeumen:
            for obj in (interaction.guild.get_role(row["role_id"] or 0), interaction.guild.get_channel(row["channel_id"] or 0)):
                if obj is not None:
                    try:
                        await obj.delete(reason="WOS State Bot: Allianz entfernt")
                    except discord.HTTPException:
                        pass
        db.run("DELETE FROM alliances WHERE guild_id = ? AND tag = ?", interaction.guild.id, row["tag"])
        await interaction.response.send_message(T(f"🗑️ [{row['tag']}] entfernt.", f"🗑️ [{row['tag']}] removed."), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Alliances(bot))

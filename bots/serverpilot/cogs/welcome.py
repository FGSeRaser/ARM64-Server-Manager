"""Willkommen/Abschied mit Bild-Karte, Autorollen. von FGSeRaser – https://github.com/FGSeRaser"""
import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.cards import welcome_card
from core.util import T, embed, GREEN, RED

DEFAULT_DE = "👋 Willkommen {user} auf **{server}**! Du bist Mitglied Nr. **{count}**."
DEFAULT_EN = "👋 Welcome {user} to **{server}**! You are member #**{count}**."


def fill(text: str, m: discord.Member) -> str:
    return (text.replace("{user}", m.mention).replace("{name}", m.display_name)
            .replace("{server}", m.guild.name).replace("{count}", str(m.guild.member_count)))


class Welcome(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    welcome = app_commands.Group(name="welcome", description="Welcome & leave messages",
                                 default_permissions=discord.Permissions(manage_guild=True), guild_only=True)
    autorole = app_commands.Group(name="autorole", description="Roles every new member gets",
                                  default_permissions=discord.Permissions(manage_roles=True), guild_only=True)

    @welcome.command(name="set", description="Channel and text for welcome messages ({user} {name} {server} {count})")
    @app_commands.describe(channel="Where to greet", text="Your text – placeholders: {user} {name} {server} {count}",
                           leave_text="Text when someone leaves (empty = no message)", card="Show a picture card", dm="Also send as DM")
    async def set_(self, interaction: discord.Interaction, channel: discord.TextChannel, text: str = None,
                   leave_text: str = None, card: bool = True, dm: bool = False):
        s = db.settings(interaction.guild.id)
        s["welcome"].update(channel=channel.id, text=text, leave_text=leave_text, card=card, dm=dm)
        db.save(interaction.guild.id, s)
        await interaction.response.send_message(embed=embed(None, f"✅ {channel.mention}", GREEN), ephemeral=True)
        await self.greet(interaction.user, preview_channel=interaction.channel) if isinstance(interaction.user, discord.Member) else None

    @welcome.command(name="off", description="Turn welcome messages off")
    async def off(self, interaction: discord.Interaction):
        s = db.settings(interaction.guild.id)
        s["welcome"]["channel"] = None
        db.save(interaction.guild.id, s)
        await interaction.response.send_message(embed=embed(None, "✅ " + T(interaction.guild, "Aus", "Off"), GREEN), ephemeral=True)

    @welcome.command(name="test", description="Show the welcome message for yourself")
    async def test(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await self.greet(interaction.user, preview_channel=interaction.channel)
        await interaction.followup.send("✅", ephemeral=True)

    async def greet(self, m: discord.Member, preview_channel=None):
        g = m.guild
        w = db.settings(g.id)["welcome"]
        ch = preview_channel or g.get_channel(w.get("channel") or 0)
        if ch is None:
            return
        text = fill(w.get("text") or T(g, DEFAULT_DE, DEFAULT_EN), m)
        file = None
        if w.get("card", True):
            buf = await welcome_card(m.display_name, m.display_avatar.url, g.name, g.member_count, T(g, "de", "en") == "de")
            file = discord.File(buf, "welcome.png")
        try:
            await ch.send(content=text, file=file, allowed_mentions=discord.AllowedMentions(users=True))
        except discord.HTTPException:
            pass
        if w.get("dm") and preview_channel is None:
            try:
                await m.send(fill(w.get("text") or T(g, DEFAULT_DE, DEFAULT_EN), m))
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_member_join(self, m: discord.Member):
        s = db.settings(m.guild.id)
        roles = [m.guild.get_role(r) for r in s["autoroles"]]
        roles = [r for r in roles if r and r < m.guild.me.top_role]
        if roles and not m.bot:
            try:
                await m.add_roles(*roles, reason="ServerPilot Autorolle")
            except discord.HTTPException:
                pass
        if s["welcome"].get("channel"):
            await self.greet(m)

    @commands.Cog.listener()
    async def on_member_remove(self, m: discord.Member):
        w = db.settings(m.guild.id)["welcome"]
        ch = m.guild.get_channel(w.get("channel") or 0)
        if ch and w.get("leave_text"):
            try:
                await ch.send(fill(w["leave_text"], m).replace(m.mention, f"**{m.display_name}**"))
            except discord.HTTPException:
                pass

    @autorole.command(name="add", description="Add an auto role")
    async def ar_add(self, interaction: discord.Interaction, role: discord.Role):
        s = db.settings(interaction.guild.id)
        if role >= interaction.guild.me.top_role:
            return await interaction.response.send_message(embed=embed(None, T(interaction.guild,
                "⛔ Die Rolle steht über meiner – schieb meine Rolle höher.", "⛔ That role is above mine – move my role higher."), RED), ephemeral=True)
        if role.id not in s["autoroles"]:
            s["autoroles"].append(role.id)
        db.save(interaction.guild.id, s)
        await interaction.response.send_message(embed=embed(None, "✅ " + " ".join(f"<@&{r}>" for r in s["autoroles"]), GREEN), ephemeral=True)

    @autorole.command(name="remove", description="Remove an auto role")
    async def ar_remove(self, interaction: discord.Interaction, role: discord.Role):
        s = db.settings(interaction.guild.id)
        s["autoroles"] = [r for r in s["autoroles"] if r != role.id]
        db.save(interaction.guild.id, s)
        await interaction.response.send_message(embed=embed(None, "✅ " + (" ".join(f"<@&{r}>" for r in s["autoroles"]) or "–"), GREEN), ephemeral=True)


async def setup(bot):
    await bot.add_cog(Welcome(bot))

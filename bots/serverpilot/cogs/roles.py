"""Rollen per Knopf (Reaction Roles wie Carl-bot/MEE6). von FGSeRaser – https://github.com/FGSeRaser"""
import discord
from discord import app_commands
from discord.ext import commands

from core.util import T, embed, GREEN, RED, BLUE


class RoleButton(discord.ui.DynamicItem[discord.ui.Button], template=r"sp:role:(?P<rid>\d+)"):
    def __init__(self, role_id: int, label: str = None, emoji: str = None):
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary,
                                           custom_id=f"sp:role:{role_id}"))
        self.role_id = role_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["rid"]))

    async def callback(self, interaction: discord.Interaction):
        g = interaction.guild
        role = g.get_role(self.role_id)
        if role is None:
            return await interaction.response.send_message(T(g, "Diese Rolle gibt es nicht mehr.", "That role no longer exists."), ephemeral=True)
        try:
            if role in interaction.user.roles:
                await interaction.user.remove_roles(role, reason="ServerPilot Rollen-Knopf")
                await interaction.response.send_message(f"➖ {role.mention}", ephemeral=True)
            else:
                await interaction.user.add_roles(role, reason="ServerPilot Rollen-Knopf")
                await interaction.response.send_message(f"➕ {role.mention}", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message(T(g, "⛔ Ich darf diese Rolle nicht vergeben (meine Rolle muss darüber stehen).",
                                                      "⛔ I can't give that role (my role must be above it)."), ephemeral=True)


class Roles(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        bot.add_dynamic_items(RoleButton)

    rolepanel = app_commands.Group(name="rolepanel", description="Role buttons",
                                   default_permissions=discord.Permissions(manage_roles=True), guild_only=True)

    @rolepanel.command(name="create", description="Post a role panel with up to 5 roles (more with /rolepanel add)")
    @app_commands.describe(title="Headline", text="Text above the buttons")
    async def create(self, interaction: discord.Interaction, title: str, role1: discord.Role, role2: discord.Role = None,
                     role3: discord.Role = None, role4: discord.Role = None, role5: discord.Role = None, text: str = None):
        roles = [r for r in (role1, role2, role3, role4, role5) if r]
        bad = [r for r in roles if r >= interaction.guild.me.top_role or r.managed]
        if bad:
            return await interaction.response.send_message(embed=embed(None, T(interaction.guild, "⛔ Diese Rollen kann ich nicht vergeben: ",
                                                                               "⛔ I can't give these roles: ") + " ".join(r.mention for r in bad), RED), ephemeral=True)
        view = discord.ui.View(timeout=None)
        for r in roles:
            view.add_item(RoleButton(r.id, r.name[:80]))
        await interaction.channel.send(embed=embed(f"🎭 {title}", text or T(interaction.guild, "Klick auf einen Knopf, um die Rolle zu bekommen oder wieder abzugeben.",
                                                                           "Click a button to get the role or remove it again."), BLUE), view=view)
        await interaction.response.send_message("✅", ephemeral=True)

    @rolepanel.command(name="add", description="Add a role button to an existing panel (message link or ID)")
    async def add(self, interaction: discord.Interaction, message_id: str, role: discord.Role, emoji: str = None):
        try:
            msg = await interaction.channel.fetch_message(int(message_id.rstrip("/").split("/")[-1]))
        except (ValueError, discord.HTTPException):
            return await interaction.response.send_message(embed=embed(None, T(interaction.guild, "Nachricht nicht gefunden (im selben Kanal ausführen).",
                                                                               "Message not found (run it in the same channel)."), RED), ephemeral=True)
        if msg.author != self.bot.user:
            return await interaction.response.send_message("⛔", ephemeral=True)
        view = discord.ui.View.from_message(msg, timeout=None)
        if len(view.children) >= 25:
            return await interaction.response.send_message("⛔ max 25", ephemeral=True)
        view.add_item(RoleButton(role.id, role.name[:80], emoji))
        await msg.edit(view=view)
        await interaction.response.send_message(embed=embed(None, f"✅ {role.mention}", GREEN), ephemeral=True)


async def setup(bot):
    await bot.add_cog(Roles(bot))

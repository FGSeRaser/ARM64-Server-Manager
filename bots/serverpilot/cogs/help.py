"""/help – Übersicht aller Funktionen. von FGSeRaser – https://github.com/FGSeRaser"""
import discord
from discord import app_commands
from discord.ext import commands

from core.util import T, embed, NAME, VERSION, GITHUB, BLUE


class Help(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="help", description="All ServerPilot features")
    async def help(self, interaction: discord.Interaction):
        g = interaction.guild
        e = embed(f"🧭 {NAME} v{VERSION}", T(g, "Alles, was MEE6, ProBot und FlaviBot können – kostenlos und auf deinem eigenen Handy.",
                                               "Everything MEE6, ProBot and FlaviBot do – free and on your own phone."), BLUE)
        e.add_field(name="📜 Logs", value="`/setup logs` · `/setup logchannel`", inline=False)
        e.add_field(name="📊 Server-Status", value=T(g, "Live-Statistik im Kanal 🔴》server-status", "Live stats in 🔴》server-status"), inline=False)
        e.add_field(name="💾 Backup & " + T(g, "Klonen", "clone"), value="`/backup create` · `load` · `list` · `info` · `export` · `import` · `auto`", inline=False)
        e.add_field(name="👋 " + T(g, "Willkommen", "Welcome"), value="`/welcome set` · `test` · `off` · `/autorole add/remove`", inline=False)
        e.add_field(name="⭐ Level", value="`/rank` · `/leaderboard` · `/levels role` · `channel` · `noxp` · `toggle` · `setxp`", inline=False)
        e.add_field(name="🔨 Moderation", value="`/ban` `/unban` `/kick` `/timeout` `/untimeout` `/warn` `/warnings` `/clearwarns` `/purge` `/slowmode` `/lock` `/unlock` `/userinfo`", inline=False)
        e.add_field(name="🛡️ AutoMod", value="`/automod set` · `word` · `ignore`", inline=False)
        e.add_field(name="🎭 " + T(g, "Rollen-Knöpfe", "Role buttons"), value="`/rolepanel create` · `add`", inline=False)
        e.add_field(name="🎫 Tickets", value="`/ticket panel` · `add`", inline=False)
        e.add_field(name="🎁 Giveaways", value="`/giveaway start` · `end` · `reroll`", inline=False)
        e.add_field(name="🔊 Temp-Voice", value="`/tempvoice`", inline=False)
        e.add_field(name="⚙️ Setup", value="`/setup language` · `modrole` · `show`", inline=False)
        e.add_field(name="🔗", value=f"[GitHub]({GITHUB}) · ARM64 Server Manager", inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Help(bot))

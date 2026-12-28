"""Temp-Voice: „➕ Kanal erstellen“ betreten -> eigener Sprachkanal, wird leer gelöscht. von FGSeRaser"""
import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.util import T, embed, GREEN


class TempVoice(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="tempvoice", description="Create a 'Join to create' voice channel")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    async def setup_cmd(self, interaction: discord.Interaction, category: discord.CategoryChannel = None):
        g = interaction.guild
        hub = await g.create_voice_channel(T(g, "➕ Kanal erstellen", "➕ Join to create"), category=category)
        s = db.settings(g.id)
        s["tempvoice"] = {"hub": hub.id, "category": category.id if category else None}
        db.save(g.id, s)
        await interaction.response.send_message(embed=embed(None, f"✅ {hub.mention}", GREEN), ephemeral=True)

    @commands.Cog.listener()
    async def on_voice_state_update(self, m: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        g = m.guild
        tv = db.settings(g.id).get("tempvoice") or {}
        if after.channel and after.channel.id == tv.get("hub"):
            try:
                ch = await g.create_voice_channel(f"🔊 {m.display_name}", category=after.channel.category,
                                                  overwrites={m: discord.PermissionOverwrite(manage_channels=True, move_members=True, mute_members=True)})
                db.run("INSERT OR REPLACE INTO tempvoice (channel_id, guild_id, owner_id) VALUES (?, ?, ?)", ch.id, g.id, m.id)
                await m.move_to(ch)
            except discord.HTTPException:
                pass
        if before.channel and before.channel.id != tv.get("hub") and not before.channel.members:
            if db.one("SELECT 1 FROM tempvoice WHERE channel_id = ?", before.channel.id):
                db.run("DELETE FROM tempvoice WHERE channel_id = ?", before.channel.id)
                try:
                    await before.channel.delete(reason="Temp-Voice leer")
                except discord.HTTPException:
                    pass


async def setup(bot):
    await bot.add_cog(TempVoice(bot))

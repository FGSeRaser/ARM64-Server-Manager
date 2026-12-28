"""Giveaways wie GiveawayBot/ProBot: Knopf zum Mitmachen, automatische Auslosung, Neu-Auslosung. von FGSeRaser"""
import json
import random
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from core import db
from core.util import T, embed, ts, parse_duration, GREEN, RED, ORANGE


def gw_embed(g, prize, winners, ends, host_id, count, ended=False, result=None):
    if ended:
        text = T(g, f"🎉 **Gewinner:** {result or 'niemand'}\nVon <@{host_id}>", f"🎉 **Winner(s):** {result or 'nobody'}\nHosted by <@{host_id}>")
        return embed(f"🎁 {prize}", text + f"\n👥 {count}", GREEN)
    return embed(f"🎁 {prize}", T(g, f"Klick auf 🎉 um mitzumachen!\n⏰ Endet {ts(ends, 'R')} ({ts(ends)})\n🏆 {winners} Gewinner · von <@{host_id}>\n👥 **{count}** Teilnehmer",
                                   f"Click 🎉 to join!\n⏰ Ends {ts(ends, 'R')} ({ts(ends)})\n🏆 {winners} winner(s) · hosted by <@{host_id}>\n👥 **{count}** entries"), ORANGE)


class JoinButton(discord.ui.DynamicItem[discord.ui.Button], template=r"sp:gw:join"):
    def __init__(self):
        super().__init__(discord.ui.Button(emoji="🎉", label="Join", style=discord.ButtonStyle.success, custom_id="sp:gw:join"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        row = db.one("SELECT * FROM giveaways WHERE message_id = ?", interaction.message.id)
        g = interaction.guild
        if not row or row["ended"]:
            return await interaction.response.send_message(T(g, "Dieses Giveaway ist vorbei.", "This giveaway has ended."), ephemeral=True)
        ent = json.loads(row["entrants"])
        if interaction.user.id in ent:
            ent.remove(interaction.user.id)
            msg = T(g, "❌ Du machst nicht mehr mit.", "❌ You left the giveaway.")
        else:
            ent.append(interaction.user.id)
            msg = T(g, "🎉 Du bist dabei – viel Glück!", "🎉 You're in – good luck!")
        db.run("UPDATE giveaways SET entrants = ? WHERE message_id = ?", json.dumps(ent), row["message_id"])
        await interaction.response.edit_message(embed=gw_embed(g, row["prize"], row["winners"], row["ends"], row["host_id"], len(ent)))
        await interaction.followup.send(msg, ephemeral=True)


class Giveaways(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        bot.add_dynamic_items(JoinButton)
        self.check.start()

    def cog_unload(self):
        self.check.cancel()

    giveaway = app_commands.Group(name="giveaway", description="Giveaways",
                                  default_permissions=discord.Permissions(manage_guild=True), guild_only=True)

    @giveaway.command(name="start", description="Start a giveaway (duration e.g. 1h, 2d)")
    async def start(self, interaction: discord.Interaction, prize: str, duration: str,
                    winners: app_commands.Range[int, 1, 20] = 1, channel: discord.TextChannel = None):
        sec = parse_duration(duration)
        if not sec:
            return await interaction.response.send_message(T(interaction.guild, "Dauer z. B. 30m, 2h, 3d.", "Duration e.g. 30m, 2h, 3d."), ephemeral=True)
        ch = channel or interaction.channel
        ends = time.time() + sec
        view = discord.ui.View(timeout=None)
        view.add_item(JoinButton())
        msg = await ch.send(embed=gw_embed(interaction.guild, prize, winners, ends, interaction.user.id, 0), view=view)
        db.run("INSERT INTO giveaways (message_id, guild_id, channel_id, prize, winners, ends, host_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
               msg.id, interaction.guild.id, ch.id, prize, winners, ends, interaction.user.id)
        await interaction.response.send_message(f"✅ {msg.jump_url}", ephemeral=True)

    async def finish(self, row, reroll=False):
        g = self.bot.get_guild(row["guild_id"])
        ch = g.get_channel(row["channel_id"]) if g else None
        if ch is None:
            db.run("UPDATE giveaways SET ended = 1 WHERE message_id = ?", row["message_id"])
            return
        ent = json.loads(row["entrants"])
        picks = random.sample(ent, min(len(ent), row["winners"])) if ent else []
        result = " ".join(f"<@{u}>" for u in picks)
        db.run("UPDATE giveaways SET ended = 1 WHERE message_id = ?", row["message_id"])
        try:
            msg = await ch.fetch_message(row["message_id"])
            await msg.edit(embed=gw_embed(g, row["prize"], row["winners"], row["ends"], row["host_id"], len(ent), True, result), view=None)
            await msg.reply(T(g, f"🎉 Glückwunsch {result}! Ihr habt **{row['prize']}** gewonnen!" if picks else "😢 Niemand hat mitgemacht.",
                              f"🎉 Congratulations {result}! You won **{row['prize']}**!" if picks else "😢 Nobody joined.")
                            + (" (Reroll)" if reroll else ""), allowed_mentions=discord.AllowedMentions(users=True))
        except discord.HTTPException:
            pass

    @giveaway.command(name="end", description="End a giveaway now (message ID)")
    async def end(self, interaction: discord.Interaction, message_id: str):
        row = db.one("SELECT * FROM giveaways WHERE message_id = ? AND guild_id = ?", int(message_id), interaction.guild.id)
        if not row or row["ended"]:
            return await interaction.response.send_message("❌", ephemeral=True)
        await interaction.response.send_message("✅", ephemeral=True)
        await self.finish(row)

    @giveaway.command(name="reroll", description="Draw new winner(s) (message ID)")
    async def reroll(self, interaction: discord.Interaction, message_id: str):
        row = db.one("SELECT * FROM giveaways WHERE message_id = ? AND guild_id = ?", int(message_id), interaction.guild.id)
        if not row:
            return await interaction.response.send_message("❌", ephemeral=True)
        await interaction.response.send_message("✅", ephemeral=True)
        await self.finish(row, reroll=True)

    @tasks.loop(seconds=30)
    async def check(self):
        for row in db.q("SELECT * FROM giveaways WHERE ended = 0 AND ends <= ?", time.time()):
            await self.finish(row)

    @check.before_loop
    async def before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Giveaways(bot))

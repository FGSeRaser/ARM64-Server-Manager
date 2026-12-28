"""Level-System wie MEE6: XP pro Nachricht, Rang-Karte, Bestenliste, Level-Rollen. von FGSeRaser"""
import random
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.cards import rank_card
from core.util import T, embed, GREEN, PURPLE


def need_for(level: int) -> int:
    """XP vom Level zum nächsten (MEE6-Formel)."""
    return 5 * level * level + 50 * level + 100


def level_of(total: int) -> tuple[int, int, int]:
    level = 0
    while total >= need_for(level):
        total -= need_for(level)
        level += 1
    return level, total, need_for(level)


class Levels(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, m: discord.Message):
        if not m.guild or m.author.bot:
            return
        s = db.settings(m.guild.id)["levels"]
        if not s.get("on", True) or m.channel.id in s.get("no_xp_channels", []):
            return
        row = db.one("SELECT xp, last FROM xp WHERE guild_id = ? AND user_id = ?", m.guild.id, m.author.id)
        now = time.time()
        if row and now - row["last"] < 60:          # 1 Minute Abklingzeit wie bei MEE6
            db.run("UPDATE xp SET msgs = msgs + 1 WHERE guild_id = ? AND user_id = ?", m.guild.id, m.author.id)
            return
        old = row["xp"] if row else 0
        new = old + random.randint(15, 25)
        db.run("INSERT INTO xp (guild_id, user_id, xp, msgs, last) VALUES (?, ?, ?, 1, ?) "
               "ON CONFLICT(guild_id, user_id) DO UPDATE SET xp = ?, msgs = msgs + 1, last = ?",
               m.guild.id, m.author.id, new, now, new, now)
        lvl_old, lvl_new = level_of(old)[0], level_of(new)[0]
        if lvl_new > lvl_old:
            await self.level_up(m, lvl_new, s)

    async def level_up(self, m: discord.Message, level: int, s: dict):
        g = m.guild
        got = []
        for lv, rid in sorted(((int(k), v) for k, v in s.get("roles", {}).items())):
            role = g.get_role(rid)
            if role and lv <= level and role not in m.author.roles and role < g.me.top_role:
                got.append(role)
        if got:
            try:
                await m.author.add_roles(*got, reason=f"Level {level}")
                if not s.get("stack", True):
                    lower = [g.get_role(v) for k, v in s["roles"].items() if int(k) < level]
                    old = [r for r in lower if r and r in m.author.roles and r not in got[-1:]]
                    if old:
                        await m.author.remove_roles(*old, reason="Level-Rollen nicht stapeln")
            except discord.HTTPException:
                pass
        ch = g.get_channel(s.get("channel") or 0) or m.channel
        text = T(g, f"🎉 {m.author.mention} ist jetzt **Level {level}**!", f"🎉 {m.author.mention} reached **level {level}**!")
        if got:
            text += " " + T(g, "Neue Rolle: ", "New role: ") + " ".join(r.mention for r in got)
        try:
            await ch.send(text, allowed_mentions=discord.AllowedMentions(users=True))
        except discord.HTTPException:
            pass

    @app_commands.command(name="rank", description="Your level card (or someone else's)")
    @app_commands.guild_only()
    async def rank(self, interaction: discord.Interaction, member: discord.Member = None):
        member = member or interaction.user
        await interaction.response.defer()
        row = db.one("SELECT xp FROM xp WHERE guild_id = ? AND user_id = ?", interaction.guild.id, member.id)
        total = row["xp"] if row else 0
        pos = db.one("SELECT COUNT(*) + 1 AS r FROM xp WHERE guild_id = ? AND xp > ?", interaction.guild.id, total)["r"]
        lvl, cur, need = level_of(total)
        buf = await rank_card(member.display_name, member.display_avatar.url, lvl, cur, need, total, pos,
                              T(interaction.guild, "de", "en") == "de")
        await interaction.followup.send(file=discord.File(buf, "rank.png"))

    @app_commands.command(name="leaderboard", description="Top 10 by XP")
    @app_commands.guild_only()
    async def leaderboard(self, interaction: discord.Interaction):
        g = interaction.guild
        rows = db.q("SELECT user_id, xp, msgs FROM xp WHERE guild_id = ? ORDER BY xp DESC LIMIT 10", g.id)
        medals = ["🥇", "🥈", "🥉"] + [f"`{i}.`" for i in range(4, 11)]
        lines = [f"{medals[i]} <@{r['user_id']}> · **Level {level_of(r['xp'])[0]}** · {r['xp']:,} XP".replace(",", ".")
                 for i, r in enumerate(rows)]
        await interaction.response.send_message(embed=embed(f"🏆 {T(g, 'Bestenliste', 'Leaderboard')} – {g.name}",
                                                            "\n".join(lines) or "–", PURPLE),
                                                allowed_mentions=discord.AllowedMentions.none())

    levels = app_commands.Group(name="levels", description="Level system settings",
                                default_permissions=discord.Permissions(manage_guild=True), guild_only=True)

    @levels.command(name="toggle", description="Turn the level system on/off")
    async def toggle(self, interaction: discord.Interaction, on: bool):
        s = db.settings(interaction.guild.id)
        s["levels"]["on"] = on
        db.save(interaction.guild.id, s)
        await interaction.response.send_message(embed=embed(None, "✅ " + ("On" if on else "Off"), GREEN), ephemeral=True)

    @levels.command(name="channel", description="Where level-up messages go (empty = same channel)")
    async def channel(self, interaction: discord.Interaction, channel: discord.TextChannel = None):
        s = db.settings(interaction.guild.id)
        s["levels"]["channel"] = channel.id if channel else None
        db.save(interaction.guild.id, s)
        await interaction.response.send_message(embed=embed(None, "✅ " + (channel.mention if channel else "–"), GREEN), ephemeral=True)

    @levels.command(name="role", description="Give a role at a level (empty role = remove)")
    async def role(self, interaction: discord.Interaction, level: app_commands.Range[int, 1, 500], role: discord.Role = None):
        s = db.settings(interaction.guild.id)
        if role:
            s["levels"]["roles"][str(level)] = role.id
        else:
            s["levels"]["roles"].pop(str(level), None)
        db.save(interaction.guild.id, s)
        lines = [f"Level {k}: <@&{v}>" for k, v in sorted(s["levels"]["roles"].items(), key=lambda x: int(x[0]))]
        await interaction.response.send_message(embed=embed(None, "\n".join(lines) or "–", GREEN), ephemeral=True)

    @levels.command(name="noxp", description="Channel without XP (toggle)")
    async def noxp(self, interaction: discord.Interaction, channel: discord.TextChannel):
        s = db.settings(interaction.guild.id)
        lst = s["levels"]["no_xp_channels"]
        if channel.id in lst:
            lst.remove(channel.id)
        else:
            lst.append(channel.id)
        db.save(interaction.guild.id, s)
        await interaction.response.send_message(embed=embed(None, " ".join(f"<#{c}>" for c in lst) or "–", GREEN), ephemeral=True)

    @levels.command(name="setxp", description="Set someone's XP")
    async def setxp(self, interaction: discord.Interaction, member: discord.Member, xp: app_commands.Range[int, 0, 10_000_000]):
        db.run("INSERT INTO xp (guild_id, user_id, xp) VALUES (?, ?, ?) ON CONFLICT(guild_id, user_id) DO UPDATE SET xp = ?",
               interaction.guild.id, member.id, xp, xp)
        await interaction.response.send_message(embed=embed(None, f"✅ {member.mention}: {xp} XP · Level {level_of(xp)[0]}", GREEN), ephemeral=True)


async def setup(bot):
    await bot.add_cog(Levels(bot))

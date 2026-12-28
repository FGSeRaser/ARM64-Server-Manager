"""Moderation: ban, kick, timeout, warn, purge, lock, slowmode – alles ins Mod-Log. von FGSeRaser"""
import datetime
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.util import T, embed, fmt_user, ts, parse_duration, is_mod, GREEN, RED, ORANGE
from cogs.logs import send_log


async def check(interaction: discord.Interaction, target: discord.Member = None) -> bool:
    g = interaction.guild
    if not is_mod(interaction.user):
        await interaction.response.send_message(embed=embed(None, T(g, "⛔ Nur für Moderatoren.", "⛔ Moderators only."), RED), ephemeral=True)
        return False
    if target is not None and isinstance(target, discord.Member):
        if target == g.owner or (target.top_role >= interaction.user.top_role and interaction.user != g.owner):
            await interaction.response.send_message(embed=embed(None, T(g, "⛔ Diese Person steht über dir oder gleich.",
                                                                        "⛔ That member is above or equal to you."), RED), ephemeral=True)
            return False
        if target.top_role >= g.me.top_role:
            await interaction.response.send_message(embed=embed(None, T(g, "⛔ Diese Person steht über mir.", "⛔ That member is above me."), RED), ephemeral=True)
            return False
    return True


async def modlog(g, action: str, target, mod, reason: str = None, color=ORANGE, extra: str = ""):
    e = embed(None, f"**{action}** · {fmt_user(target)}\n👮 {mod.mention}" + (f"\n📝 {reason}" if reason else "") + extra, color)
    e.set_author(name=str(target), icon_url=target.display_avatar.url)
    await send_log(g, "mod", e)


async def dm(target, g, text):
    try:
        await target.send(text)
    except discord.HTTPException:
        pass


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="ban", description="Ban a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    @app_commands.describe(delete_days="Delete their messages of the last X days (0–7)")
    async def ban(self, interaction: discord.Interaction, member: discord.Member, reason: str = None,
                  delete_days: app_commands.Range[int, 0, 7] = 0):
        if not await check(interaction, member):
            return
        await dm(member, interaction.guild, T(interaction.guild, f"🔨 Du wurdest von **{interaction.guild.name}** gebannt.", f"🔨 You were banned from **{interaction.guild.name}**.") + (f"\n📝 {reason}" if reason else ""))
        await member.ban(reason=f"{interaction.user}: {reason or '-'}", delete_message_seconds=delete_days * 86400)
        await modlog(interaction.guild, "🔨 Ban", member, interaction.user, reason, RED)
        await interaction.response.send_message(embed=embed(None, f"🔨 {member.mention} " + T(interaction.guild, "gebannt.", "banned."), RED))

    @app_commands.command(name="unban", description="Unban a user by ID")
    @app_commands.guild_only()
    @app_commands.default_permissions(ban_members=True)
    async def unban(self, interaction: discord.Interaction, user_id: str, reason: str = None):
        if not await check(interaction):
            return
        user = await self.bot.fetch_user(int(user_id))
        await interaction.guild.unban(user, reason=reason)
        await modlog(interaction.guild, "🕊️ Unban", user, interaction.user, reason, GREEN)
        await interaction.response.send_message(embed=embed(None, f"🕊️ {user} " + T(interaction.guild, "entbannt.", "unbanned."), GREEN))

    @app_commands.command(name="kick", description="Kick a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(kick_members=True)
    async def kick(self, interaction: discord.Interaction, member: discord.Member, reason: str = None):
        if not await check(interaction, member):
            return
        await dm(member, interaction.guild, T(interaction.guild, f"👢 Du wurdest von **{interaction.guild.name}** gekickt.", f"👢 You were kicked from **{interaction.guild.name}**.") + (f"\n📝 {reason}" if reason else ""))
        await member.kick(reason=f"{interaction.user}: {reason or '-'}")
        await modlog(interaction.guild, "👢 Kick", member, interaction.user, reason, ORANGE)
        await interaction.response.send_message(embed=embed(None, f"👢 {member.mention} " + T(interaction.guild, "gekickt.", "kicked."), ORANGE))

    @app_commands.command(name="timeout", description="Timeout a member (e.g. 10m, 2h, 1d)")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def timeout(self, interaction: discord.Interaction, member: discord.Member, duration: str, reason: str = None):
        if not await check(interaction, member):
            return
        sec = parse_duration(duration)
        if not sec or sec > 28 * 86400:
            return await interaction.response.send_message(embed=embed(None, T(interaction.guild, "Dauer z. B. 10m, 2h, 1d (max. 28d).",
                                                                               "Duration e.g. 10m, 2h, 1d (max 28d)."), RED), ephemeral=True)
        until = discord.utils.utcnow() + datetime.timedelta(seconds=sec)
        await member.timeout(until, reason=f"{interaction.user}: {reason or '-'}")
        await modlog(interaction.guild, "⏳ Timeout", member, interaction.user, reason, ORANGE, f"\n⏱️ {ts(until.timestamp())}")
        await interaction.response.send_message(embed=embed(None, f"⏳ {member.mention} → {ts(until.timestamp(), 'R')}", ORANGE))

    @app_commands.command(name="untimeout", description="Remove a timeout")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def untimeout(self, interaction: discord.Interaction, member: discord.Member):
        if not await check(interaction, member):
            return
        await member.timeout(None)
        await modlog(interaction.guild, "✅ Timeout removed", member, interaction.user, None, GREEN)
        await interaction.response.send_message(embed=embed(None, f"✅ {member.mention}", GREEN))

    @app_commands.command(name="warn", description="Warn a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def warn(self, interaction: discord.Interaction, member: discord.Member, reason: str):
        if not await check(interaction, member):
            return
        db.run("INSERT INTO warns (guild_id, user_id, mod_id, reason, ts) VALUES (?, ?, ?, ?, ?)",
               interaction.guild.id, member.id, interaction.user.id, reason, time.time())
        n = db.one("SELECT COUNT(*) AS n FROM warns WHERE guild_id = ? AND user_id = ?", interaction.guild.id, member.id)["n"]
        await dm(member, interaction.guild, T(interaction.guild, f"⚠️ Verwarnung auf **{interaction.guild.name}**: {reason}",
                                              f"⚠️ Warning on **{interaction.guild.name}**: {reason}"))
        await modlog(interaction.guild, f"⚠️ Warn #{n}", member, interaction.user, reason)
        extra = ""
        if n in (3, 5):     # automatische Stufen: 3 = 1h Timeout, 5 = 1 Tag
            sec = 3600 if n == 3 else 86400
            try:
                await member.timeout(discord.utils.utcnow() + datetime.timedelta(seconds=sec), reason=f"{n} warns")
                extra = T(interaction.guild, f"\n⏳ Automatisch {sec // 3600}h Timeout ({n} Verwarnungen).",
                          f"\n⏳ Automatic {sec // 3600}h timeout ({n} warnings).")
            except discord.HTTPException:
                pass
        await interaction.response.send_message(embed=embed(None, f"⚠️ {member.mention} · #{n} · {reason}{extra}", ORANGE))

    @app_commands.command(name="warnings", description="Show someone's warnings")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def warnings(self, interaction: discord.Interaction, member: discord.Member):
        rows = db.q("SELECT * FROM warns WHERE guild_id = ? AND user_id = ? ORDER BY ts DESC LIMIT 20", interaction.guild.id, member.id)
        text = "\n".join(f"`#{r['id']}` {ts(r['ts'], 'd')} · <@{r['mod_id']}> · {r['reason']}" for r in rows) or "–"
        await interaction.response.send_message(embed=embed(f"⚠️ {member}", text, ORANGE), ephemeral=True)

    @app_commands.command(name="clearwarns", description="Delete all warnings of a member")
    @app_commands.guild_only()
    @app_commands.default_permissions(moderate_members=True)
    async def clearwarns(self, interaction: discord.Interaction, member: discord.Member):
        if not await check(interaction):
            return
        db.run("DELETE FROM warns WHERE guild_id = ? AND user_id = ?", interaction.guild.id, member.id)
        await modlog(interaction.guild, "🧽 Warnings cleared", member, interaction.user, None, GREEN)
        await interaction.response.send_message(embed=embed(None, f"🧽 {member.mention}", GREEN), ephemeral=True)

    @app_commands.command(name="purge", description="Delete the last messages (optionally only from one member)")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_messages=True)
    async def purge(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 500], member: discord.Member = None):
        if not await check(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        deleted = await interaction.channel.purge(limit=amount, check=(lambda m: m.author == member) if member else None,
                                                  reason=f"/purge by {interaction.user}")
        await interaction.followup.send(embed=embed(None, f"🧹 {len(deleted)} " + T(interaction.guild, "Nachrichten gelöscht.", "messages deleted."), GREEN), ephemeral=True)

    @app_commands.command(name="slowmode", description="Set slowmode for this channel (0 = off)")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    async def slowmode(self, interaction: discord.Interaction, seconds: app_commands.Range[int, 0, 21600]):
        if not await check(interaction):
            return
        await interaction.channel.edit(slowmode_delay=seconds)
        await interaction.response.send_message(embed=embed(None, f"🐢 Slowmode: {seconds}s", GREEN))

    @app_commands.command(name="lock", description="Lock this channel for @everyone")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    async def lock(self, interaction: discord.Interaction, reason: str = None):
        if not await check(interaction):
            return
        ow = interaction.channel.overwrites_for(interaction.guild.default_role)
        ow.send_messages = False
        await interaction.channel.set_permissions(interaction.guild.default_role, overwrite=ow, reason=reason)
        await interaction.response.send_message(embed=embed(None, "🔒 " + T(interaction.guild, "Kanal gesperrt.", "Channel locked.") + (f"\n📝 {reason}" if reason else ""), RED))

    @app_commands.command(name="unlock", description="Unlock this channel")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_channels=True)
    async def unlock(self, interaction: discord.Interaction):
        if not await check(interaction):
            return
        ow = interaction.channel.overwrites_for(interaction.guild.default_role)
        ow.send_messages = None
        await interaction.channel.set_permissions(interaction.guild.default_role, overwrite=ow)
        await interaction.response.send_message(embed=embed(None, "🔓 " + T(interaction.guild, "Kanal entsperrt.", "Channel unlocked."), GREEN))

    @app_commands.command(name="userinfo", description="Info about a member")
    @app_commands.guild_only()
    async def userinfo(self, interaction: discord.Interaction, member: discord.Member = None):
        m = member or interaction.user
        g = interaction.guild
        e = embed(str(m), m.mention, m.color.value or 0x5865F2)
        e.set_thumbnail(url=m.display_avatar.url)
        e.add_field(name=T(g, "Konto erstellt", "Account created"), value=ts(m.created_at.timestamp(), "D"))
        e.add_field(name=T(g, "Beigetreten", "Joined"), value=ts(m.joined_at.timestamp(), "D") if m.joined_at else "–")
        warns = db.one("SELECT COUNT(*) AS n FROM warns WHERE guild_id = ? AND user_id = ?", g.id, m.id)["n"]
        e.add_field(name="⚠️ Warns", value=str(warns))
        e.add_field(name=T(g, "Rollen", "Roles"), value=" ".join(r.mention for r in reversed(m.roles[1:]))[:1024] or "–", inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Moderation(bot))

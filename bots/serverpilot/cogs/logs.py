"""Logs wie ProBot: gelöschte/bearbeitete Nachrichten, Sprachkanäle, Kanäle, Rollen, Mitglieder, Befehle.
von FGSeRaser – https://github.com/FGSeRaser"""
import io
import time

import discord
from discord.ext import commands

from core import db
from core.util import T, embed, fmt_user, ts, RED, GREEN, ORANGE, BLUE, GREY, PURPLE


async def send_log(guild: discord.Guild, kind: str, e: discord.Embed, file: discord.File = None):
    ch_id = db.settings(guild.id)["logs"].get(kind)
    ch = guild.get_channel(ch_id or 0)
    if ch is None:
        return
    try:
        await ch.send(embed=e, file=file, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass


def author_block(e: discord.Embed, user: discord.abc.User):
    e.set_author(name=str(user), icon_url=user.display_avatar.url)
    return e


class Logs(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ---------- Nachrichten ----------
    @commands.Cog.listener()
    async def on_message_delete(self, m: discord.Message):
        if not m.guild or m.author.bot:
            return
        g = m.guild
        e = author_block(embed(None, T(g, f"🗑️ **Nachricht von {m.author.mention} in {m.channel.mention} gelöscht.**",
                                         f"🗑️ **Message by {m.author.mention} deleted in {m.channel.mention}.**"), RED), m.author)
        if m.content:
            e.add_field(name=T(g, "Inhalt", "Content"), value=m.content[:1024], inline=False)
        if m.attachments:
            e.add_field(name=T(g, "Anhänge", "Attachments"), value="\n".join(a.filename for a in m.attachments)[:1024], inline=False)
        e.add_field(name="ID", value=f"{m.author.id} · {T(g, 'gesendet', 'sent')} {ts(m.created_at.timestamp(), 'R')}", inline=False)
        await send_log(g, "messages", e)

    @commands.Cog.listener()
    async def on_bulk_message_delete(self, msgs: list[discord.Message]):
        if not msgs or not msgs[0].guild:
            return
        g, ch = msgs[0].guild, msgs[0].channel
        text = "\n".join(f"[{m.created_at:%d.%m.%Y %H:%M}] {m.author}: {m.content}" for m in sorted(msgs, key=lambda x: x.created_at))
        f = discord.File(io.BytesIO(text.encode()), filename=f"deleted-{ch.name}.txt")
        await send_log(g, "messages", embed(None, T(g, f"🧹 **{len(msgs)} Nachrichten in {ch.mention} gelöscht.**",
                                                   f"🧹 **{len(msgs)} messages deleted in {ch.mention}.**"), RED), f)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if not before.guild or before.author.bot or before.content == after.content:
            return
        g = before.guild
        e = author_block(embed(None, T(g, f"✏️ **{before.author.mention} hat eine Nachricht in {before.channel.mention} bearbeitet.** [Zur Nachricht]({after.jump_url})",
                                         f"✏️ **{before.author.mention} edited a message in {before.channel.mention}.** [Jump]({after.jump_url})"), ORANGE), before.author)
        e.add_field(name=T(g, "Vorher", "Before"), value=(before.content or "–")[:1024], inline=False)
        e.add_field(name=T(g, "Nachher", "After"), value=(after.content or "–")[:1024], inline=False)
        await send_log(g, "messages", e)

    # ---------- Sprachkanäle ----------
    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        g = member.guild
        if before.channel == after.channel:
            return
        if before.channel is None:
            e = embed(None, T(g, f"{member.mention} ist dem Sprachkanal 🔊 **{after.channel.name}** beigetreten",
                              f"{member.mention} joined voice channel 🔊 **{after.channel.name}**"), GREEN)
        elif after.channel is None:
            e = embed(None, T(g, f"{member.mention} hat den Sprachkanal 🔊 **{before.channel.name}** verlassen",
                              f"{member.mention} left voice channel 🔊 **{before.channel.name}**"), RED)
        else:
            e = embed(None, T(g, f"{member.mention} ist von 🔊 **{before.channel.name}** nach 🔊 **{after.channel.name}** gewechselt",
                              f"{member.mention} switched from 🔊 **{before.channel.name}** to 🔊 **{after.channel.name}**"), BLUE)
        author_block(e, member)
        e.add_field(name="ID", value=str(member.id))
        await send_log(g, "voice", e)

    # ---------- Kanäle ----------
    @commands.Cog.listener()
    async def on_guild_channel_create(self, ch):
        g = ch.guild
        await send_log(g, "channels", embed(None, T(g, f"➕ Kanal **{ch.name}** ({ch.mention}) erstellt", f"➕ Channel **{ch.name}** ({ch.mention}) created"), GREEN))

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, ch):
        g = ch.guild
        await send_log(g, "channels", embed(None, T(g, f"➖ Kanal **{ch.name}** gelöscht", f"➖ Channel **{ch.name}** deleted"), RED))

    @commands.Cog.listener()
    async def on_guild_channel_update(self, b, a):
        g = a.guild
        changes = []
        if b.name != a.name:
            changes.append(T(g, f"Name: **{b.name}** → **{a.name}**", f"Name: **{b.name}** → **{a.name}**"))
        if getattr(b, "topic", None) != getattr(a, "topic", None):
            changes.append(T(g, f"Thema: {b.topic or '–'} → {a.topic or '–'}", f"Topic: {b.topic or '–'} → {a.topic or '–'}"))
        if b.category != a.category:
            changes.append(T(g, f"Kategorie: {b.category} → {a.category}", f"Category: {b.category} → {a.category}"))
        if getattr(b, "slowmode_delay", 0) != getattr(a, "slowmode_delay", 0):
            changes.append(f"Slowmode: {b.slowmode_delay}s → {a.slowmode_delay}s")
        if b.overwrites != a.overwrites:
            changes.append(T(g, "🔐 Berechtigungen geändert", "🔐 Permissions changed"))
        if not changes:
            return
        await send_log(g, "channels", embed(None, T(g, f"🛠️ Kanal {a.mention} geändert\n", f"🛠️ Channel {a.mention} changed\n") + "\n".join(changes), ORANGE))

    # ---------- Rollen ----------
    @commands.Cog.listener()
    async def on_guild_role_create(self, r: discord.Role):
        await send_log(r.guild, "roles", embed(None, T(r.guild, f"➕ Rolle {r.mention} erstellt", f"➕ Role {r.mention} created"), GREEN))

    @commands.Cog.listener()
    async def on_guild_role_delete(self, r: discord.Role):
        await send_log(r.guild, "roles", embed(None, T(r.guild, f"➖ Rolle **{r.name}** gelöscht", f"➖ Role **{r.name}** deleted"), RED))

    @commands.Cog.listener()
    async def on_guild_role_update(self, b: discord.Role, a: discord.Role):
        g = a.guild
        changes = []
        if b.name != a.name:
            changes.append(f"Name: **{b.name}** → **{a.name}**")
        if b.color != a.color:
            changes.append(T(g, f"Farbe: {b.color} → {a.color}", f"Color: {b.color} → {a.color}"))
        if b.permissions != a.permissions:
            added = [p for p, v in a.permissions if v and not getattr(b.permissions, p)]
            removed = [p for p, v in b.permissions if v and not getattr(a.permissions, p)]
            if added:
                changes.append("✅ " + ", ".join(added))
            if removed:
                changes.append("❌ " + ", ".join(removed))
        if b.hoist != a.hoist or b.mentionable != a.mentionable:
            changes.append(T(g, "Anzeige/Erwähnbar geändert", "Display/mentionable changed"))
        if changes:
            await send_log(g, "roles", embed(None, T(g, f"🛠️ Rolle {a.mention} geändert\n", f"🛠️ Role {a.mention} changed\n") + "\n".join(changes)[:3800], ORANGE))

    # ---------- Mitglieder ----------
    @commands.Cog.listener()
    async def on_member_update(self, b: discord.Member, a: discord.Member):
        g = a.guild
        if b.roles != a.roles:
            plus = [r.mention for r in a.roles if r not in b.roles]
            minus = [r.mention for r in b.roles if r not in a.roles]
            text = T(g, f"🎭 Rollen von {a.mention} geändert", f"🎭 Roles of {a.mention} changed")
            if plus:
                text += "\n✅ " + " ".join(plus)
            if minus:
                text += "\n❌ " + " ".join(minus)
            await send_log(g, "roles", author_block(embed(None, text, PURPLE), a))
        if b.nick != a.nick:
            await send_log(g, "members", author_block(embed(None, T(g, f"🏷️ {a.mention}: Nickname **{b.nick or '–'}** → **{a.nick or '–'}**",
                                                                     f"🏷️ {a.mention}: nickname **{b.nick or '–'}** → **{a.nick or '–'}**"), BLUE), a))
        if b.timed_out_until != a.timed_out_until and a.timed_out_until:
            await send_log(g, "mod", author_block(embed(None, T(g, f"⏳ {a.mention} Timeout bis {ts(a.timed_out_until.timestamp())}",
                                                                 f"⏳ {a.mention} timed out until {ts(a.timed_out_until.timestamp())}"), ORANGE), a))

    @commands.Cog.listener()
    async def on_member_join(self, m: discord.Member):
        g = m.guild
        age = (time.time() - m.created_at.timestamp()) / 86400
        e = author_block(embed(None, T(g, f"📥 {fmt_user(m)} ist beigetreten · Mitglied Nr. **{g.member_count}**",
                                         f"📥 {fmt_user(m)} joined · member #**{g.member_count}**"), GREEN), m)
        e.add_field(name=T(g, "Konto erstellt", "Account created"), value=ts(m.created_at.timestamp(), "R") + (" ⚠️ " + T(g, "neu!", "new!") if age < 7 else ""))
        await send_log(g, "members", e)

    @commands.Cog.listener()
    async def on_member_remove(self, m: discord.Member):
        g = m.guild
        roles = " ".join(r.mention for r in m.roles[1:][:20]) or "–"
        e = author_block(embed(None, T(g, f"📤 {fmt_user(m)} hat den Server verlassen", f"📤 {fmt_user(m)} left the server"), RED), m)
        e.add_field(name=T(g, "Rollen", "Roles"), value=roles[:1024])
        await send_log(g, "members", e)

    @commands.Cog.listener()
    async def on_member_ban(self, g: discord.Guild, user):
        await send_log(g, "members", author_block(embed(None, f"🔨 {fmt_user(user)} " + T(g, "wurde gebannt", "was banned"), RED), user))

    @commands.Cog.listener()
    async def on_member_unban(self, g: discord.Guild, user):
        await send_log(g, "members", author_block(embed(None, f"🕊️ {fmt_user(user)} " + T(g, "wurde entbannt", "was unbanned"), GREEN), user))

    # ---------- Befehle ----------
    @commands.Cog.listener()
    async def on_app_command_completion(self, interaction: discord.Interaction, command):
        if not interaction.guild:
            return
        g = interaction.guild
        opts = " ".join(f"{o['name']}:{o.get('value', '…')}" for o in (interaction.data.get("options") or [])
                        if isinstance(o, dict) and "value" in o)
        await send_log(g, "commands", embed(None, f"⌨️ {interaction.user.mention} → `/{command.qualified_name}` {opts}"[:4000]
                                          + T(g, f" in {interaction.channel.mention}", f" in {interaction.channel.mention}"), GREY))


async def setup(bot):
    await bot.add_cog(Logs(bot))

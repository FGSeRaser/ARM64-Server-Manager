"""AutoMod: Einladungen, Links, Spam, CAPS, verbotene Wörter. von FGSeRaser – https://github.com/FGSeRaser"""
import datetime
import re
import time
from collections import defaultdict, deque

import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.util import T, embed, is_mod, GREEN, ORANGE
from cogs.logs import send_log

INVITE = re.compile(r"(discord\.gg|discord(app)?\.com/invite)/\w+", re.I)
LINK = re.compile(r"https?://\S+", re.I)


class AutoMod(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.recent = defaultdict(lambda: deque(maxlen=8))

    @commands.Cog.listener()
    async def on_message(self, m: discord.Message):
        if not m.guild or m.author.bot or not isinstance(m.author, discord.Member) or is_mod(m.author):
            return
        a = db.settings(m.guild.id)["automod"]
        if any(r.id in a.get("ignore_roles", []) for r in m.author.roles):
            return
        g = m.guild
        reason = None
        text = m.content or ""
        if a.get("invites") and INVITE.search(text):
            reason = T(g, "Discord-Einladung", "Discord invite")
        elif a.get("links") and LINK.search(text):
            reason = "Link"
        elif a.get("words") and any(re.search(rf"\b{re.escape(w)}\b", text, re.I) for w in a["words"]):
            reason = T(g, "Verbotenes Wort", "Blocked word")
        elif a.get("caps") and len(text) >= 12 and sum(c.isupper() for c in text) / max(1, sum(c.isalpha() for c in text)) > 0.75:
            reason = "CAPS"
        if a.get("spam") and reason is None:
            q = self.recent[(g.id, m.author.id)]
            q.append(time.time())
            if len(q) >= 6 and q[-1] - q[-6] < 6:
                reason = "Spam"
                q.clear()
                try:
                    await m.author.timeout(discord.utils.utcnow() + datetime.timedelta(minutes=5), reason="AutoMod Spam")
                except discord.HTTPException:
                    pass
        if reason is None:
            return
        try:
            await m.delete()
        except discord.HTTPException:
            pass
        try:
            await m.channel.send(T(g, f"🛡️ {m.author.mention}, das ist hier nicht erlaubt ({reason}).",
                                   f"🛡️ {m.author.mention}, that's not allowed here ({reason})."), delete_after=6)
        except discord.HTTPException:
            pass
        e = embed(None, f"🛡️ **AutoMod · {reason}** · {m.author.mention} in {m.channel.mention}\n```{text[:900]}```", ORANGE)
        e.set_author(name=str(m.author), icon_url=m.author.display_avatar.url)
        await send_log(g, "mod", e)

    automod = app_commands.Group(name="automod", description="AutoMod settings",
                                 default_permissions=discord.Permissions(manage_guild=True), guild_only=True)

    @automod.command(name="set", description="Turn filters on/off")
    async def set_(self, interaction: discord.Interaction, invites: bool = None, links: bool = None,
                   spam: bool = None, caps: bool = None):
        s = db.settings(interaction.guild.id)
        for k, v in (("invites", invites), ("links", links), ("spam", spam), ("caps", caps)):
            if v is not None:
                s["automod"][k] = v
        db.save(interaction.guild.id, s)
        a = s["automod"]
        await interaction.response.send_message(embed=embed("🛡️ AutoMod", "\n".join(
            f"{'✅' if a[k] else '❌'} {k}" for k in ("invites", "links", "spam", "caps")) +
            f"\n🚫 {len(a['words'])} " + T(interaction.guild, "Wörter", "words"), GREEN), ephemeral=True)

    @automod.command(name="word", description="Add or remove a blocked word (toggle)")
    async def word(self, interaction: discord.Interaction, word: str):
        s = db.settings(interaction.guild.id)
        w = word.strip().lower()
        lst = s["automod"]["words"]
        lst.remove(w) if w in lst else lst.append(w)
        db.save(interaction.guild.id, s)
        await interaction.response.send_message(embed=embed(None, "🚫 " + (", ".join(f"||{x}||" for x in lst) or "–"), GREEN), ephemeral=True)

    @automod.command(name="ignore", description="Role that AutoMod ignores (toggle)")
    async def ignore(self, interaction: discord.Interaction, role: discord.Role):
        s = db.settings(interaction.guild.id)
        lst = s["automod"]["ignore_roles"]
        lst.remove(role.id) if role.id in lst else lst.append(role.id)
        db.save(interaction.guild.id, s)
        await interaction.response.send_message(embed=embed(None, " ".join(f"<@&{r}>" for r in lst) or "–", GREEN), ephemeral=True)


async def setup(bot):
    await bot.add_cog(AutoMod(bot))

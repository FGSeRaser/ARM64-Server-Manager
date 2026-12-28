"""Server-Status: eine Live-Nachricht mit Statistik, alle 5 Minuten aktualisiert. von FGSeRaser"""
import os
import platform
import time

import discord
from discord.ext import commands, tasks

from core import db
from core.util import T, embed, STARTED, BLUE, NAME, VERSION


def host_info() -> str:
    parts = []
    try:
        with open("/proc/loadavg") as f:
            parts.append("Load " + f.read().split()[0])
    except OSError:
        pass
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0])
        used = (info["MemTotal"] - info.get("MemAvailable", info.get("MemFree", 0))) / 1048576
        parts.append(f"RAM {used:.1f}/{info['MemTotal'] / 1048576:.1f} GB")
    except Exception:
        pass
    for p in ("/sys/class/thermal/thermal_zone0/temp", "/sys/class/power_supply/battery/temp"):
        try:
            with open(p) as f:
                v = int(f.read().strip())
            parts.append(f"{v / (1000 if v > 1000 else 10):.0f} °C")
            break
        except Exception:
            continue
    return " · ".join(parts) or platform.machine()


def uptime(sec: float) -> str:
    d, sec = divmod(int(sec), 86400)
    h, sec = divmod(sec, 3600)
    return f"{d}d {h}h {sec // 60}m"


class Status(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.loop.start()

    def cog_unload(self):
        self.loop.cancel()

    def build(self, g: discord.Guild) -> discord.Embed:
        humans = sum(1 for m in g.members if not m.bot)
        bots = sum(1 for m in g.members if m.bot)
        voice = sum(len(c.members) for c in g.voice_channels)
        e = embed(f"📊 {g.name}", T(g, f"Zuletzt aktualisiert <t:{int(time.time())}:R>", f"Last updated <t:{int(time.time())}:R>"), BLUE)
        if g.icon:
            e.set_thumbnail(url=g.icon.url)
        e.add_field(name="👥 " + T(g, "Mitglieder", "Members"), value=f"**{humans}** + {bots} Bots")
        e.add_field(name="🔊 " + T(g, "Im Sprachchat", "In voice"), value=f"**{voice}**")
        e.add_field(name="🚀 Boosts", value=f"**{g.premium_subscription_count}** (Level {g.premium_tier})")
        e.add_field(name="💬 " + T(g, "Kanäle", "Channels"), value=f"{len(g.text_channels)} Text · {len(g.voice_channels)} Voice")
        e.add_field(name="🎭 " + T(g, "Rollen", "Roles"), value=str(len(g.roles) - 1))
        e.add_field(name="📅 " + T(g, "Erstellt", "Created"), value=f"<t:{int(g.created_at.timestamp())}:D>")
        e.add_field(name="🤖 " + NAME, value=f"v{VERSION} · Ping {round(self.bot.latency * 1000)} ms · Uptime {uptime(time.time() - STARTED)}", inline=False)
        e.add_field(name="📱 Host", value=host_info(), inline=False)
        return e

    async def update_guild(self, g: discord.Guild, force_new: bool = False):
        s = db.settings(g.id)
        ch = g.get_channel(s.get("status_channel") or 0)
        if ch is None:
            return
        e = self.build(g)
        msg = None
        if s.get("status_message") and not force_new:
            try:
                msg = await ch.fetch_message(s["status_message"])
                await msg.edit(embed=e)
                return
            except discord.HTTPException:
                msg = None
        try:
            msg = await ch.send(embed=e)
            s["status_message"] = msg.id
            db.save(g.id, s)
        except discord.HTTPException:
            pass

    @tasks.loop(minutes=5)
    async def loop(self):
        for g in self.bot.guilds:
            try:
                await self.update_guild(g)
            except Exception:
                pass

    @loop.before_loop
    async def before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Status(bot))

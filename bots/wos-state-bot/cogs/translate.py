"""
Translation with DeepL (free API key: 500,000 characters per month).

- Automatic in chosen channels: under every message the bot posts 🇩🇪 German and 🇬🇧 English
  (a German message only gets English, an English one only German, Spanish gets both …).
- Right click on any message → Apps → "Übersetzen": only you see it, in your own Discord language.
"""
import logging
import re
import time

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG
from core.i18n import T, use_user
from core.util import embed, require_admin, GOOD

log_ = logging.getLogger("translate")

FLAGS = {"DE": "🇩🇪", "EN": "🇬🇧", "EN-GB": "🇬🇧", "EN-US": "🇺🇸", "ES": "🇪🇸", "FR": "🇫🇷", "IT": "🇮🇹", "PT": "🇵🇹", "PT-BR": "🇧🇷",
         "PT-PT": "🇵🇹", "NL": "🇳🇱", "PL": "🇵🇱", "RU": "🇷🇺", "TR": "🇹🇷", "UK": "🇺🇦", "JA": "🇯🇵", "KO": "🇰🇷", "ZH": "🇨🇳",
         "AR": "🇸🇦", "ID": "🇮🇩", "SV": "🇸🇪", "DA": "🇩🇰", "NB": "🇳🇴", "FI": "🇫🇮", "CS": "🇨🇿", "RO": "🇷🇴", "HU": "🇭🇺",
         "EL": "🇬🇷", "BG": "🇧🇬", "SK": "🇸🇰", "SL": "🇸🇮", "LT": "🇱🇹", "LV": "🇱🇻", "ET": "🇪🇪"}

# Discord language -> DeepL target language
LOCALE_TARGET = {"de": "DE", "en-US": "EN-US", "en-GB": "EN-GB", "es-ES": "ES", "es-419": "ES", "fr": "FR", "it": "IT",
                 "pt-BR": "PT-BR", "nl": "NL", "pl": "PL", "ru": "RU", "tr": "TR", "uk": "UK", "ja": "JA", "ko": "KO",
                 "zh-CN": "ZH", "zh-TW": "ZH", "id": "ID", "sv-SE": "SV", "da": "DA", "no": "NB", "fi": "FI", "cs": "CS",
                 "ro": "RO", "hu": "HU", "el": "EL", "bg": "BG", "lt": "LT"}

SKIP = re.compile(r"^(\s|<a?:\w+:\d+>|<[@#&!]+\d+>|https?://\S+|[^\w])*$")   # only emojis, mentions, links, symbols


def deepl_url(key: str) -> str:
    return "https://api-free.deepl.com/v2/translate" if key.endswith(":fx") else "https://api.deepl.com/v2/translate"


class DeepL:
    def __init__(self):
        self.session = None
        self.blocked_until = 0.0

    @property
    def key(self) -> str:
        return (CONFIG.get("deepl_key") or "").strip()

    async def translate(self, text: str, target: str):
        """Returns (translated text, detected source language) or (None, None)."""
        if not self.key or time.monotonic() < self.blocked_until:
            return None, None
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        try:
            async with self.session.post(deepl_url(self.key), json={"text": [text], "target_lang": target},
                                         headers={"Authorization": f"DeepL-Auth-Key {self.key}"}) as resp:
                if resp.status in (429, 456):          # too many requests / monthly quota used up
                    self.blocked_until = time.monotonic() + (3600 if resp.status == 456 else 60)
                    log_.warning("DeepL: HTTP %s – pausiere", resp.status)
                    return None, None
                if resp.status != 200:
                    log_.warning("DeepL: HTTP %s %s", resp.status, (await resp.text())[:200])
                    return None, None
                data = await resp.json()
                item = data["translations"][0]
                return item["text"], item.get("detected_source_language", "").upper()
        except (aiohttp.ClientError, KeyError, IndexError, ValueError) as error:
            log_.warning("DeepL: %s", error)
            return None, None

    async def close(self):
        if self.session is not None:
            await self.session.close()


def _table():
    db.run("CREATE TABLE IF NOT EXISTS translate_channels (guild_id INTEGER, channel_id INTEGER PRIMARY KEY)")


def channel_on(channel_id: int) -> bool:
    _table()
    return db.one("SELECT 1 FROM translate_channels WHERE channel_id = ?", channel_id) is not None


def set_channel(guild_id: int, channel, on: bool) -> str:
    _table()
    if on:
        db.run("INSERT OR IGNORE INTO translate_channels (guild_id, channel_id) VALUES (?, ?)", guild_id, channel.id)
    else:
        db.run("DELETE FROM translate_channels WHERE channel_id = ?", channel.id)
    note = "" if (CONFIG.get("deepl_key") or "").strip() else T(
        "\n⚠️ Es fehlt noch der DeepL-Schlüssel in config.json (`deepl_key`) – kostenlos auf deepl.com/pro-api.",
        "\n⚠️ The DeepL key is still missing in config.json (`deepl_key`) – free at deepl.com/pro-api.")
    return (T(f"🌐 Übersetzung in {channel.mention}: **an** 🇩🇪🇬🇧", f"🌐 Translation in {channel.mention}: **on** 🇩🇪🇬🇧") if on else
            T(f"🌐 Übersetzung in {channel.mention}: **aus**", f"🌐 Translation in {channel.mention}: **off**")) + note


def toggle_channel(guild_id: int, channel) -> str:
    return set_channel(guild_id, channel, not channel_on(channel.id))


class Translate(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.deepl = DeepL()
        self.menu = app_commands.ContextMenu(name="Übersetzen", callback=self.translate_for_me)
        self.bot.tree.add_command(self.menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.menu.name, type=self.menu.type)
        await self.deepl.close()

    # ---------- Automatic in chosen channels ----------

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None or not self.deepl.key:
            return
        text = (message.content or "").strip()
        if len(text) < 4 or SKIP.match(text) or not channel_on(message.channel.id):
            return
        english, source = await self.deepl.translate(text, "EN-GB")
        if english is None:
            return
        lines = []
        if source != "DE":
            german, _ = await self.deepl.translate(text, "DE")
            if german and german.strip().lower() != text.lower():
                lines.append(f"🇩🇪 {german}")
        if source != "EN" and english.strip().lower() != text.lower():
            lines.append(f"🇬🇧 {english}")
        if not lines:
            return
        e = discord.Embed(description="\n".join(lines)[:4000], colour=discord.Colour.from_rgb(47, 49, 54))
        targets = "/".join(t for t, flag in (("DE", "🇩🇪"), ("EN", "🇬🇧")) if any(l.startswith(flag) for l in lines))
        e.set_footer(text=f"{FLAGS.get(source, '🌐')} {source} → {targets} · DeepL")
        try:
            await message.reply(embed=e, mention_author=False, silent=True)
        except discord.HTTPException:
            pass

    # ---------- Right click → Apps → Übersetzen ----------

    async def translate_for_me(self, interaction: discord.Interaction, message: discord.Message):
        use_user(interaction)
        if not self.deepl.key:
            await interaction.response.send_message(T("Übersetzung ist nicht eingerichtet (DeepL-Schlüssel fehlt in config.json).",
                                                      "Translation is not set up (DeepL key missing in config.json)."), ephemeral=True)
            return
        text = (message.content or "").strip() or "\n".join(e.description or "" for e in message.embeds).strip()
        if not text:
            await interaction.response.send_message(T("Da ist kein Text zum Übersetzen.", "There is no text to translate."), ephemeral=True)
            return
        target = LOCALE_TARGET.get(str(interaction.locale), "EN-GB")
        await interaction.response.defer(ephemeral=True, thinking=True)
        result, source = await self.deepl.translate(text[:4000], target)
        if result is None:
            await interaction.followup.send(T("Übersetzen hat gerade nicht geklappt – später nochmal.", "Translation failed – try again later."),
                                            ephemeral=True)
            return
        e = discord.Embed(description=result[:4000], colour=discord.Colour.from_rgb(47, 49, 54))
        e.set_footer(text=f"{FLAGS.get(source, '🌐')} {source} → {FLAGS.get(target, '')} {target} · DeepL")
        await interaction.followup.send(embed=e, ephemeral=True)

    # ---------- Settings ----------

    group = app_commands.Group(name="uebersetzung", description="Automatische Übersetzung DE/EN in Kanälen (DeepL)", guild_only=True)

    @group.command(name="kanal", description="Automatische Übersetzung in einem Kanal an- oder ausschalten (Leiter)")
    @app_commands.describe(kanal="Der Kanal (Standard: hier)", an="An oder aus")
    async def channel(self, interaction: discord.Interaction, an: bool, kanal: discord.TextChannel = None):
        if not await require_admin(interaction):
            return
        await interaction.response.send_message(set_channel(interaction.guild.id, kanal or interaction.channel, an), ephemeral=True)

    @group.command(name="liste", description="In welchen Kanälen übersetzt wird")
    async def list_(self, interaction: discord.Interaction):
        _table()
        rows = db.q("SELECT channel_id FROM translate_channels WHERE guild_id = ?", interaction.guild.id)
        text = "\n".join(f"🌐 <#{r['channel_id']}>" for r in rows) or T("Noch in keinem Kanal.", "Not in any channel yet.")
        text += "\n\n" + (T("DeepL: ✅ eingerichtet", "DeepL: ✅ set up") if self.deepl.key else
                          T("DeepL: ⚠️ Schlüssel fehlt in config.json", "DeepL: ⚠️ key missing in config.json"))
        await interaction.response.send_message(embed=embed(T("🌐 Übersetzung", "🌐 Translation"), text, GOOD), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Translate(bot))

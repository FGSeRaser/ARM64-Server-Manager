"""ServerPilot – Management-Bot für Discord: Logs, Server-Status, Backups & Klonen, Willkommen, Level,
Moderation, AutoMod, Rollen-Buttons, Tickets, Giveaways, Temp-Voice. Läuft 24/7 im ARM64 Server Manager.
von FGSeRaser – https://github.com/FGSeRaser"""
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

import discord
from discord.ext import commands

from core import db
from core.util import NAME, VERSION, AUTHOR, GITHUB, T, embed, RED

COGS = ["cogs.setup", "cogs.logs", "cogs.status", "cogs.welcome", "cogs.levels", "cogs.moderation",
        "cogs.automod", "cogs.roles", "cogs.backup", "cogs.tickets", "cogs.giveaways", "cogs.tempvoice", "cogs.help"]

handler = RotatingFileHandler(os.path.join(db.DATA_DIR, "serverpilot.log"), maxBytes=2_000_000, backupCount=2, encoding="utf-8")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    handlers=[handler, logging.StreamHandler(sys.stdout)])
logging.getLogger("discord.http").setLevel(logging.WARNING)
log = logging.getLogger("serverpilot")


class Pilot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True            # Willkommen, Autorolle, Rollen-Log  (im Developer Portal einschalten!)
        intents.message_content = True    # Nachrichten-Log, AutoMod, Level   (im Developer Portal einschalten!)
        intents.voice_states = True
        intents.moderation = True
        super().__init__(command_prefix=commands.when_mentioned, intents=intents, help_command=None,
                         activity=discord.Activity(type=discord.ActivityType.watching, name="/help · ServerPilot"))

    async def setup_hook(self):
        db.con()
        for c in COGS:
            await self.load_extension(c)
        synced = await self.tree.sync()
        log.info("%d Slash-Befehle synchronisiert", len(synced))

    async def on_ready(self):
        log.info("%s %s online als %s auf %d Server(n) – von %s (%s)", NAME, VERSION, self.user, len(self.guilds), AUTHOR, GITHUB)


bot = Pilot()


@bot.tree.error
async def on_app_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    original = getattr(error, "original", error)
    if isinstance(error, discord.app_commands.MissingPermissions):
        text = T(interaction.guild, "⛔ Dafür fehlen dir Rechte.", "⛔ You don't have permission for that.")
    elif isinstance(original, discord.Forbidden):
        text = T(interaction.guild, "⛔ Mir fehlen Rechte (Bot-Rolle weiter nach oben schieben?).",
                 "⛔ I'm missing permissions (move my role higher?).")
    else:
        log.exception("Fehler in /%s", interaction.command.qualified_name if interaction.command else "?", exc_info=original)
        text = f"⚠️ {type(original).__name__}: {original}"[:1800]
    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed(None, text, RED), ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed(None, text, RED), ephemeral=True)
    except discord.HTTPException:
        pass


if __name__ == "__main__":
    token = (os.environ.get("TOKEN") or "").strip()
    if not token or "YOUR" in token or "DEIN" in token:
        print("Kein Token – in config.env TOKEN=… eintragen. / No token – set TOKEN=… in config.env.")
        sys.exit(3)
    bot.run(token, log_handler=None)

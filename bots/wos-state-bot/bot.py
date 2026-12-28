"""
WOS State Bot – Discord bot for Whiteout Survival alliances and states.
by FGSeRaser – https://github.com/FGSeRaser

Start:  python bot.py      (the token comes from config.json)
"""
import asyncio
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

import discord
from discord.ext import commands, tasks

from core import db
from core.config import CONFIG, DATA_DIR, BOT_NAME, VERSION, AUTHOR, GITHUB
from core.i18n import UserError, T, use_user, englishize_tree
from core.wos_api import GiftClient

COGS = ["cogs.setup", "cogs.members", "cogs.giftcodes", "cogs.events", "cogs.bear",
        "cogs.attendance", "cogs.power", "cogs.minister", "cogs.panels", "cogs.guides",
        "cogs.alliances", "cogs.translate", "cogs.emoji_import", "cogs.staat", "cogs.svs"]


def setup_logging() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    handler = RotatingFileHandler(os.path.join(DATA_DIR, "bot.log"), maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[handler, logging.StreamHandler(sys.stdout)])
    logging.getLogger("discord.http").setLevel(logging.WARNING)


class Tree(discord.app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        # Answers in the language of the person who uses the command (their Discord language)
        use_user(interaction)
        return True


class WosBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True  # gift codes posted in the code channel
        intents.members = False
        super().__init__(command_prefix=commands.when_mentioned, intents=intents, tree_cls=Tree,
                         activity=discord.Game(name="Whiteout Survival · /help"))
        self.gift = GiftClient(float(CONFIG.get("gift_delay_seconds", 2.0)))

    async def setup_hook(self) -> None:
        db.db()
        for name in COGS:
            await self.load_extension(name)
        englishize_tree(self.tree)          # English edition: English command names for everyone
        synced = await self.tree.sync()
        logging.info("%d commands synced with Discord", len(synced))
        self.daily_backup.start()
        from core import emojis
        try:
            await emojis.sync(self)     # own icons (furnace, FC, ranks) as application emojis
        except Exception:
            logging.exception("Icons konnten nicht hochgeladen werden")

    async def on_ready(self) -> None:
        logging.info("%s %s online als %s · %d Server · von %s (%s)", BOT_NAME, VERSION, self.user, len(self.guilds), AUTHOR, GITHUB)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        db.settings(guild.id)

    @tasks.loop(hours=24)
    async def daily_backup(self) -> None:
        try:
            path = await asyncio.to_thread(db.backup)
            logging.info("Backup: %s", path)
        except Exception:
            logging.exception("Backup fehlgeschlagen")

    async def close(self) -> None:
        await self.gift.close()
        await super().close()


async def on_app_command_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    original = getattr(error, "original", error)
    use_user(interaction)
    if isinstance(original, UserError):
        text = f"⚠️ {original.text()}"           # wrong input – no stack trace needed
    elif isinstance(error, discord.app_commands.CheckFailure):
        text = T("⛔ Das ist hier nicht erlaubt.", "⛔ Not allowed here.")
    else:
        logging.error("Fehler in /%s", interaction.command.qualified_name if interaction.command else "?", exc_info=original)
        text = T(f"⚠️ Fehler: {original}", f"⚠️ Error: {original}")
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text[:1900], ephemeral=True)
        else:
            await interaction.response.send_message(text[:1900], ephemeral=True)
    except discord.HTTPException:
        pass


def main() -> None:
    setup_logging()
    token = CONFIG.get("token", "")
    if not token:
        print("Kein Bot-Token! Trage ihn in config.json bei \"token\" ein (siehe README).")
        sys.exit(1)
    bot = WosBot()
    bot.tree.on_error = on_app_command_error
    bot.run(token, log_handler=None)


if __name__ == "__main__":
    main()

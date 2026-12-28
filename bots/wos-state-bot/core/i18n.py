"""
German / English.

- Slash commands: German is the base, every other Discord language gets the English names
  (Discord shows /baer to German users and /bear to everyone else – it is the same command).
- Answers to a command: language of the person who used it (their Discord language).
- Automatic messages (reminders, polls, rallies, code channel, log): server language from /setup sprache.

T("Deutsch", "English") returns the text in the language that is active for the current task.
"""
import contextvars

import discord
from discord import app_commands

# English edition: every text, command and automatic message is English.
LANG = contextvars.ContextVar("wos_lang", default="en")
LANGUAGES = {"en": "English"}


def locale_lang(locale) -> str:
    return "en"


def use(lang: str) -> str:
    LANG.set("en")
    return "en"


def current() -> str:
    return LANG.get()


def guild_lang(guild_id) -> str:
    return "en"


def use_user(interaction: discord.Interaction) -> str:
    """Answers for the person who clicked/typed."""
    return use(locale_lang(interaction.locale))


def use_guild(guild_id) -> str:
    """Messages everyone sees (polls, reminders, rallies …)."""
    return use(guild_lang(guild_id))


def T(de: str, en: str) -> str:
    return pick(LANG.get(), de, en)


def pick(lang: str, de: str, en: str) -> str:
    return en
    if lang == "en":
        return en
    if lang == "both" and de != en:
        if len(de) + len(en) <= 90 and "\n" not in de + en:
            return f"{de} / {en}"
        return f"{de}\n\n{en}"
    return de


class UserError(Exception):
    """Wrong input – shown to the user in their language (no stack trace in the log)."""

    def __init__(self, de: str, en: str):
        super().__init__(de)
        self.de, self.en = de, en

    def text(self) -> str:
        return T(self.de, self.en)


# ---------- Command names and descriptions ----------

class BotTranslator(app_commands.Translator):
    """German texts in the code are the base; all other languages get the English version."""

    async def translate(self, string: app_commands.locale_str, locale: discord.Locale, context) -> str | None:
        if locale_lang(locale) == "de":
            return None
        from .i18n_commands import EN, EN_CONTEXT
        where = context.location.name if context is not None else ""
        return EN_CONTEXT.get((string.message, where)) or EN.get(string.message)


def englishize_tree(tree: app_commands.CommandTree) -> int:
    """English edition: makes the English names/descriptions the BASE of every slash command,
    so everybody sees /bear, /svs next … no matter which Discord language they use."""
    from .i18n_commands import EN, EN_CONTEXT

    def en(text, where=""):
        if isinstance(text, app_commands.locale_str):
            text = text.message
        if not isinstance(text, str):
            return text
        return EN_CONTEXT.get((text, where)) or EN.get(text) or text

    changed = 0

    def fix_params(cmd):
        nonlocal changed
        for p in getattr(cmd, "_params", {}).values():
            new = en(p.display_name, "parameter_name")
            if new != p.display_name:
                p._rename = new
                changed += 1
            if p.description:
                p.description = en(p.description)
            for c in p.choices or []:
                c.name = en(c.name)

    def fix(cmd):
        nonlocal changed
        old = cmd.name
        cmd.name = en(cmd.name, "command_name")
        if cmd.name != old:
            changed += 1
        if getattr(cmd, "description", None):
            cmd.description = en(cmd.description)
        if isinstance(cmd, app_commands.Group):
            kids = list(cmd._children.values())
            cmd._children.clear()
            for k in kids:
                fix(k)
                cmd._children[k.name] = k
        else:
            fix_params(cmd)

    for ctype in (discord.AppCommandType.chat_input, discord.AppCommandType.message, discord.AppCommandType.user):
        for cmd in list(tree.get_commands(type=ctype)):
            tree.remove_command(cmd.name, type=ctype)
            if ctype == discord.AppCommandType.chat_input:
                fix(cmd)
            else:
                cmd.name = {"Übersetzen": "Translate"}.get(cmd.name, en(cmd.name))
            tree.add_command(cmd)
    return changed

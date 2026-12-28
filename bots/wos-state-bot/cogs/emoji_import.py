"""
/emojis importieren – copies emojis (e.g. your real hero pictures) from another server the bot is on
into the bot's own emojis. After that they work on EVERY server with the bot (guides, menus …),
without using emoji slots. The pictures are saved in data/icons/ and survive updates.
"""
import os
import re

import discord
from discord import app_commands
from discord.ext import commands

from core import emojis, guides
from core.guides import HEROES
from core.i18n import T, use_user
from core.util import embed, require_admin, GOOD


def hero_key(name: str):
    """'Jeronimo', 'wos_jeronimo', 'JeronimoHero' -> 'jeronimo'. Longest hero name wins (Molly before …)."""
    n = re.sub(r"[^a-z]", "", name.lower())
    for hero in sorted(HEROES, key=len, reverse=True):
        if n == hero or n.startswith(hero) or n.endswith(hero):
            return hero
    return None


def plain_key(name: str):
    key = re.sub(r"[^a-z0-9_]", "", name.lower())[:28]
    return key if len(key) >= 2 else None


async def server_autocomplete(interaction: discord.Interaction, current: str):
    return [app_commands.Choice(name=g.name[:100], value=str(g.id))
            for g in interaction.client.guilds if g.id != interaction.guild_id and current.lower() in g.name.lower()][:25]


async def can_manage(guild: discord.Guild, user_id: int) -> bool:
    if guild.owner_id == user_id:
        return True
    try:
        member = guild.get_member(user_id) or await guild.fetch_member(user_id)
    except discord.HTTPException:
        return False
    p = member.guild_permissions
    return p.administrator or getattr(p, "manage_expressions", False) or getattr(p, "manage_emojis", False)


class EmojiImport(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    group = app_commands.Group(name="emojis", description="Emojis (z. B. Helden-Bilder) von einem anderen Server übernehmen",
                               guild_only=True)

    @group.command(name="importieren", description="Emojis von einem anderen Server übernehmen, z. B. eure Helden-Bilder (Leiter)")
    @app_commands.describe(server="Der Server mit den Bildern (der Bot muss dort auch sein)",
                           auswahl="Nur Helden (Jeronimo, Natalia …) oder alle Emojis",
                           guides_neu="Guides danach mit den neuen Bildern neu posten")
    @app_commands.choices(auswahl=[app_commands.Choice(name="Nur Helden / heroes only", value="heroes"),
                                   app_commands.Choice(name="Alle Emojis / all emojis", value="all")])
    @app_commands.autocomplete(server=server_autocomplete)
    async def import_(self, interaction: discord.Interaction, server: str, auswahl: app_commands.Choice[str] = None,
                      guides_neu: bool = True):
        if not await require_admin(interaction):
            return
        source = self.bot.get_guild(int(server)) if server.isdigit() else None
        if source is None:
            await interaction.response.send_message(T(
                "Den Server kenne ich nicht. Lade den Bot zuerst auf den Server mit den Bildern ein (gleicher Einladungslink).",
                "I don't know that server. Invite the bot to the server with the pictures first (same invite link)."), ephemeral=True)
            return
        if not await can_manage(source, interaction.user.id):
            await interaction.response.send_message(T(
                f"Du brauchst auf **{source.name}** das Recht „Ausdrücke verwalten“ oder Admin.",
                f"You need \"Manage Expressions\" or admin on **{source.name}**."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        only_heroes = (auswahl.value if auswahl else "heroes") == "heroes"
        os.makedirs(emojis.CUSTOM_DIR, exist_ok=True)
        done, skipped = [], []
        for emoji in source.emojis:
            key = hero_key(emoji.name) if only_heroes else (hero_key(emoji.name) or plain_key(emoji.name))
            if key is None or key in done:
                if key in done:
                    skipped.append(emoji.name)
                continue
            try:
                data = await emoji.read()
            except discord.HTTPException:
                skipped.append(emoji.name)
                continue
            ext = ".gif" if emoji.animated else ".png"
            for old in emojis.EXTS:                      # only one picture per name
                try:
                    os.remove(os.path.join(emojis.CUSTOM_DIR, key + old))
                except OSError:
                    pass
            with open(os.path.join(emojis.CUSTOM_DIR, key + ext), "wb") as f:
                f.write(data)
            done.append(key)
        if not done:
            await interaction.followup.send(T(
                f"Auf **{source.name}** habe ich keine passenden Emojis gefunden. Die Namen müssen den Heldennamen enthalten "
                f"(z. B. `:jeronimo:`, `:Natalia:`). Oder nimm **Alle Emojis**.",
                f"No matching emojis on **{source.name}**. The names must contain the hero name (e.g. `:jeronimo:`, `:Natalia:`). "
                f"Or choose **all emojis**."), ephemeral=True)
            return
        await emojis.sync(self.bot)
        text = T(f"**{len(done)}** Bilder von **{source.name}** übernommen:\n",
                 f"Imported **{len(done)}** pictures from **{source.name}**:\n")
        text += " ".join(f"{emojis.text(k, '')}`{k}`" for k in sorted(done))
        if skipped:
            text += T(f"\n\nDoppelt/übersprungen: {', '.join(skipped[:20])}", f"\n\nDuplicate/skipped: {', '.join(skipped[:20])}")
        missing = sorted(HEROES - set(done)) if only_heroes else []
        if missing:
            text += T(f"\n\nNoch ohne echtes Bild: {', '.join(missing)}", f"\n\nStill without a real picture: {', '.join(missing)}")
        if guides_neu:
            count = 0
            for key in guides.GUIDES:
                channel = interaction.guild.get_channel(guides.channel_of(interaction.guild.id, key) or 0)
                if channel is not None:
                    try:
                        await guides.post(interaction.guild, key, channel)
                        count += 1
                    except discord.HTTPException:
                        pass
            if count:
                text += T(f"\n\n📚 {count} Guides neu gepostet.", f"\n\n📚 Reposted {count} guides.")
        text += T("\n\nIn Guides schreibst du einfach `:jeronimo:` – der Bot setzt das Bild ein.",
                  "\n\nIn guides just write `:jeronimo:` – the bot puts in the picture.")
        await interaction.followup.send(embed=embed(T("🖼️ Emojis übernommen", "🖼️ Emojis imported"), text[:4000], GOOD), ephemeral=True)

    @group.command(name="liste", description="Alle Bilder, die der Bot hat (für Guides: :name:)")
    async def list_(self, interaction: discord.Interaction):
        use_user(interaction)
        names = sorted(emojis.EMOJIS)
        lines = " ".join(f"{emojis.text(n)}`{n}`" for n in names) or T("Noch keine.", "None yet.")
        await interaction.response.send_message(embed=embed(T("🖼️ Bot-Bilder", "🖼️ Bot pictures"), lines[:4000]), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(EmojiImport(bot))

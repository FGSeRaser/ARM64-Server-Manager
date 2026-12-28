"""Guides: show privately, post into the guide channels, upload your own version."""
import discord
from discord import app_commands
from discord.ext import commands

from core import guides
from core.i18n import T, use_user, use_guild
from core.util import require_admin, embed, GOOD

GUIDE_CHOICES = [app_commands.Choice(name=f"{v[0]} {v[1]}", value=k) for k, v in guides.GUIDES.items()]


def title(key: str) -> str:
    emoji, de, en, *_ = guides.GUIDES[key]
    return f"{emoji} {T(de, en)}"


class GuideSelect(discord.ui.Select):
    def __init__(self):
        options = [discord.SelectOption(label=T(v[1], v[2]), value=k, emoji=v[0]) for k, v in guides.GUIDES.items()]
        super().__init__(placeholder=T("Welchen Guide?", "Which guide?"), options=options)

    async def callback(self, interaction: discord.Interaction):
        use_user(interaction)
        parts = guides.embeds(interaction.guild, self.values[0])
        if not parts:
            await interaction.response.send_message(T("Dieser Guide ist leer.", "This guide is empty."), ephemeral=True)
            return
        await interaction.response.send_message(embeds=parts[:10], ephemeral=True)


class GuideView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=600)
        self.add_item(GuideSelect())


class Guides(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    group = app_commands.Group(name="guide", description="Guides: Bärenfalle, Crazy Joe, Foundry, Canyon, SvS …", guild_only=True)

    @group.command(name="zeigen", description="Einen Guide anzeigen (nur für dich)")
    @app_commands.describe(guide="Welcher Guide")
    @app_commands.choices(guide=GUIDE_CHOICES)
    async def show(self, interaction: discord.Interaction, guide: app_commands.Choice[str] = None):
        if guide is None:
            await interaction.response.send_message(T("Welchen Guide möchtest du sehen?", "Which guide do you want to see?"),
                                                    view=GuideView(), ephemeral=True)
            return
        parts = guides.embeds(interaction.guild, guide.value)
        await interaction.response.send_message(embeds=parts[:10] or [embed(title(guide.value), "—")], ephemeral=True)

    @group.command(name="senden", description="Guides in ihre Kanäle posten bzw. aktualisieren (Leiter)")
    @app_commands.describe(guide="Nur dieser Guide (leer = alle)", kanal="In diesen Kanal (sonst der Guide-Kanal)")
    @app_commands.choices(guide=GUIDE_CHOICES)
    async def post(self, interaction: discord.Interaction, guide: app_commands.Choice[str] = None, kanal: discord.TextChannel = None):
        if not await require_admin(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        keys = [guide.value] if guide else list(guides.GUIDES)
        done, missing = [], []
        for key in keys:
            channel = kanal or interaction.guild.get_channel(guides.channel_of(interaction.guild.id, key) or 0)
            if channel is None:
                missing.append(title(key))
                continue
            await guides.post(interaction.guild, key, channel)
            done.append(f"{title(key)} → {channel.mention}")
        text = "\n".join(done) or "—"
        if missing:
            text += T("\n\nOhne Kanal (mit `kanal:` angeben oder `/setup server` ausführen): ",
                      "\n\nNo channel (give `channel:` or run `/setup server`): ") + ", ".join(missing)
        await interaction.followup.send(embed=embed(T("📚 Guides gepostet", "📚 Guides posted"), text, GOOD), ephemeral=True)

    @group.command(name="hochladen", description="Eigene Version eines Guides hochladen (.txt oder .md, Leiter)")
    @app_commands.describe(guide="Welcher Guide", datei="Textdatei mit dem neuen Inhalt (:emoji_namen: gehen)")
    @app_commands.choices(guide=GUIDE_CHOICES)
    async def upload(self, interaction: discord.Interaction, guide: app_commands.Choice[str], datei: discord.Attachment):
        if not await require_admin(interaction):
            return
        if not datei.filename.lower().endswith((".txt", ".md")) or datei.size > 30_000:
            await interaction.response.send_message(T("Bitte eine .txt- oder .md-Datei (max. 30 KB).",
                                                      "Please a .txt or .md file (max 30 KB)."), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        text = (await datei.read()).decode("utf-8", errors="replace")
        guides.save_custom(interaction.guild.id, guide.value, text)
        note = ""
        channel = interaction.guild.get_channel(guides.channel_of(interaction.guild.id, guide.value) or 0)
        if channel is not None:
            await guides.post(interaction.guild, guide.value, channel)
            note = T(f"\nIm Kanal {channel.mention} aktualisiert.", f"\nUpdated in {channel.mention}.")
        await interaction.followup.send(T(f"✅ {title(guide.value)}: neue Version gespeichert.", f"✅ {title(guide.value)}: new version saved.")
                                        + note, ephemeral=True)

    @group.command(name="original", description="Eigene Version löschen und wieder den mitgelieferten Guide nutzen (Leiter)")
    @app_commands.describe(guide="Welcher Guide")
    @app_commands.choices(guide=GUIDE_CHOICES)
    async def original(self, interaction: discord.Interaction, guide: app_commands.Choice[str]):
        if not await require_admin(interaction):
            return
        guides.reset_custom(interaction.guild.id, guide.value)
        await interaction.response.send_message(T("✅ Wieder der Original-Guide. Mit `/guide senden` im Kanal aktualisieren.",
                                                  "✅ Back to the original guide. Update the channel with `/guide post`."), ephemeral=True)

    @group.command(name="datei", description="Aktuellen Text eines Guides als Datei holen (zum Bearbeiten)")
    @app_commands.describe(guide="Welcher Guide")
    @app_commands.choices(guide=GUIDE_CHOICES)
    async def file(self, interaction: discord.Interaction, guide: app_commands.Choice[str]):
        import io
        data = guides.load(interaction.guild.id, guide.value).encode("utf-8")
        await interaction.response.send_message(T("Bearbeiten und mit `/guide hochladen` zurückschicken.",
                                                  "Edit it and send it back with `/guide upload`."),
                                                file=discord.File(io.BytesIO(data), f"{guide.value}.md"), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Guides(bot))

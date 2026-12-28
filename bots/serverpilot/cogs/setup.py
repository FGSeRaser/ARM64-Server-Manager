"""/setup – Log-Kanäle anlegen wie im Admin-Bereich, Sprache, Mod-Rolle. von FGSeRaser"""
import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.util import T, embed, GREEN, ORANGE

# Typ -> (Kanalname, deutsch, englisch)
LOG_TYPES = {
    "status": ("🔴》server-status", "Server-Status (Live-Statistik)", "Server status (live stats)"),
    "messages": ("🔴》nachricht-deleted", "Gelöschte & bearbeitete Nachrichten", "Deleted & edited messages"),
    "voice": ("🔴》channel-switches", "Sprachkanal: beitreten, wechseln, verlassen", "Voice: join, switch, leave"),
    "channels": ("🔴》channel-changes", "Kanäle erstellt, gelöscht, geändert", "Channels created, deleted, changed"),
    "roles": ("🔴》role-changes", "Rollen erstellt/geändert + Rollen von Mitgliedern", "Roles created/changed + member roles"),
    "members": ("🔴》member-log", "Beitritte, Austritte, Namen, Bans", "Joins, leaves, nicknames, bans"),
    "mod": ("🔴》mod-log", "Moderation & AutoMod", "Moderation & AutoMod"),
    "commands": ("🔴》commands", "Benutzte Befehle", "Used commands"),
}
EN_NAMES = {"messages": "🔴》message-deleted", "members": "🔴》member-log", "mod": "🔴》mod-log"}


class Setup(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    setup = app_commands.Group(name="setup", description="Set up ServerPilot",
                               default_permissions=discord.Permissions(manage_guild=True), guild_only=True)

    @setup.command(name="logs", description="Create the admin area with all log channels automatically")
    @app_commands.describe(category="Category name (default: Admin Bereich 🔴)")
    async def logs(self, interaction: discord.Interaction, category: str = "── Admin Bereich 🔴 ──"):
        g = interaction.guild
        await interaction.response.defer(ephemeral=True, thinking=True)
        s = db.settings(g.id)
        over = {g.default_role: discord.PermissionOverwrite(view_channel=False),
                g.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True, read_message_history=True)}
        cat = discord.utils.get(g.categories, name=category) or await g.create_category(category, overwrites=over,
                                                                                          reason="ServerPilot Logs")
        made, kept = [], []
        en = T(g, "de", "en") == "en"
        for key, (name, de_desc, en_desc) in LOG_TYPES.items():
            ch = g.get_channel(s["logs"].get(key) or 0)
            if ch is None:
                ch = await g.create_text_channel(EN_NAMES.get(key, name) if en else name, category=cat,
                                                 topic=T(g, de_desc, en_desc) + " · ServerPilot", reason="ServerPilot Logs")
                made.append(ch.mention)
            else:
                kept.append(ch.mention)
            s["logs"][key] = ch.id
        s["status_channel"] = s["logs"]["status"]
        db.save(g.id, s)
        status = self.bot.get_cog("Status")
        if status:
            await status.update_guild(g, force_new=True)
        await interaction.followup.send(embed=embed(
            T(g, "✅ Admin-Bereich fertig", "✅ Admin area ready"),
            T(g, f"**Neu:** {' '.join(made) or '–'}\n**Schon da:** {' '.join(kept) or '–'}\n\n"
                 "Nur Admins sehen die Kategorie. Einzelne Kanäle änderst du mit `/setup logchannel`.",
                 f"**New:** {' '.join(made) or '–'}\n**Already there:** {' '.join(kept) or '–'}\n\n"
                 "Only admins can see the category. Change single channels with `/setup logchannel`."), GREEN), ephemeral=True)

    @setup.command(name="logchannel", description="Put one log type into its own channel (or turn it off)")
    @app_commands.describe(type="Which log", channel="Channel (empty = turn this log off)")
    @app_commands.choices(type=[app_commands.Choice(name=v[2], value=k) for k, v in LOG_TYPES.items()])
    async def logchannel(self, interaction: discord.Interaction, type: app_commands.Choice[str], channel: discord.TextChannel = None):
        s = db.settings(interaction.guild.id)
        if channel:
            s["logs"][type.value] = channel.id
        else:
            s["logs"].pop(type.value, None)
        if type.value == "status":
            s["status_channel"], s["status_message"] = (channel.id if channel else None), None
        db.save(interaction.guild.id, s)
        await interaction.response.send_message(embed=embed(None, f"✅ **{type.name}** → {channel.mention if channel else T(interaction.guild, 'aus', 'off')}", GREEN),
                                                ephemeral=True)

    @setup.command(name="language", description="Bot language: German or English")
    @app_commands.choices(language=[app_commands.Choice(name="Deutsch", value="de"), app_commands.Choice(name="English", value="en")])
    async def set_language(self, interaction: discord.Interaction, language: app_commands.Choice[str]):
        db.update(interaction.guild.id, lang=language.value)
        await interaction.response.send_message(embed=embed(None, f"✅ {language.name}", GREEN), ephemeral=True)

    @setup.command(name="modrole", description="Role that may use moderation commands")
    async def modrole(self, interaction: discord.Interaction, role: discord.Role):
        db.update(interaction.guild.id, mod_role=role.id)
        await interaction.response.send_message(embed=embed(None, f"✅ {role.mention}", GREEN), ephemeral=True)

    @setup.command(name="show", description="Show all settings")
    async def show(self, interaction: discord.Interaction):
        g = interaction.guild
        s = db.settings(g.id)
        logs = "\n".join(f"• {LOG_TYPES[k][1] if T(g,'de','en')=='de' else LOG_TYPES[k][2]}: <#{v}>"
                         for k, v in s["logs"].items() if k in LOG_TYPES) or "–"
        w = s["welcome"]
        e = embed(T(g, "⚙️ Einstellungen", "⚙️ Settings"), None, ORANGE)
        e.add_field(name="📜 Logs", value=logs[:1024], inline=False)
        e.add_field(name="👋 " + T(g, "Willkommen", "Welcome"), value=(f"<#{w['channel']}>" if w["channel"] else "–"))
        e.add_field(name="🎭 " + T(g, "Autorollen", "Auto roles"), value=" ".join(f"<@&{r}>" for r in s["autoroles"]) or "–")
        e.add_field(name="⭐ Level", value=T(g, "an", "on") if s["levels"]["on"] else T(g, "aus", "off"))
        am = s["automod"]
        e.add_field(name="🛡️ AutoMod", value=", ".join(k for k in ("invites", "links", "spam", "caps") if am.get(k)) or "–")
        e.add_field(name="🛠️ Mod-" + T(g, "Rolle", "role"), value=f"<@&{s['mod_role']}>" if s["mod_role"] else "–")
        await interaction.response.send_message(embed=e, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Setup(bot))

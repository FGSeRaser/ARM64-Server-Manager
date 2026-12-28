"""Tickets wie FlaviBot/Ticket Tool: Knopf -> privater Kanal, Schließen mit Verlauf ins Log. von FGSeRaser"""
import io
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.util import T, embed, ts, GREEN, RED, BLUE
from cogs.logs import send_log


class OpenTicket(discord.ui.DynamicItem[discord.ui.Button], template=r"sp:ticket:open"):
    def __init__(self, label: str = "Ticket"):
        super().__init__(discord.ui.Button(label=label, emoji="🎫", style=discord.ButtonStyle.primary, custom_id="sp:ticket:open"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        g, u = interaction.guild, interaction.user
        open_row = db.one("SELECT channel_id FROM tickets WHERE guild_id = ? AND user_id = ?", g.id, u.id)
        if open_row and g.get_channel(open_row["channel_id"]):
            return await interaction.response.send_message(T(g, f"Du hast schon ein Ticket: <#{open_row['channel_id']}>",
                                                             f"You already have a ticket: <#{open_row['channel_id']}>"), ephemeral=True)
        s = db.settings(g.id)
        t = s["tickets"]
        t["count"] = t.get("count", 0) + 1
        db.save(g.id, s)
        cat = g.get_channel(t.get("category") or 0)
        over = {g.default_role: discord.PermissionOverwrite(view_channel=False),
                u: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, read_message_history=True),
                g.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True)}
        support = g.get_role(t.get("support_role") or 0)
        if support:
            over[support] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        ch = await g.create_text_channel(f"🎫-{t['count']:04d}-{u.name}"[:90], category=cat if isinstance(cat, discord.CategoryChannel) else None,
                                         overwrites=over, reason="ServerPilot Ticket")
        db.run("INSERT INTO tickets (channel_id, guild_id, user_id, opened) VALUES (?, ?, ?, ?)", ch.id, g.id, u.id, time.time())
        view = discord.ui.View(timeout=None)
        view.add_item(CloseTicket())
        await ch.send(content=f"{u.mention}" + (f" {support.mention}" if support else ""),
                      embed=embed(f"🎫 Ticket #{t['count']:04d}", T(g, "Beschreib dein Anliegen – das Team meldet sich gleich.\nMit dem Knopf unten schließt du das Ticket.",
                                                                   "Describe your issue – the team will be with you shortly.\nClose the ticket with the button below."), BLUE),
                      view=view, allowed_mentions=discord.AllowedMentions(users=True, roles=True))
        await interaction.response.send_message(f"✅ {ch.mention}", ephemeral=True)


class CloseTicket(discord.ui.DynamicItem[discord.ui.Button], template=r"sp:ticket:close"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Close", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="sp:ticket:close"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        g, ch = interaction.guild, interaction.channel
        row = db.one("SELECT * FROM tickets WHERE channel_id = ?", ch.id)
        if not row:
            return await interaction.response.send_message("❌", ephemeral=True)
        await interaction.response.send_message(T(g, "🔒 Ticket wird geschlossen…", "🔒 Closing ticket…"))
        lines = [f"[{m.created_at:%d.%m.%Y %H:%M}] {m.author}: {m.content}" + "".join(f" [{a.url}]" for a in m.attachments)
                 async for m in ch.history(limit=1000, oldest_first=True)]
        f = discord.File(io.BytesIO("\n".join(lines).encode()), filename=f"{ch.name}.txt")
        e = embed(None, T(g, f"🎫 **{ch.name}** geschlossen von {interaction.user.mention}\n👤 <@{row['user_id']}> · geöffnet {ts(row['opened'], 'R')}",
                          f"🎫 **{ch.name}** closed by {interaction.user.mention}\n👤 <@{row['user_id']}> · opened {ts(row['opened'], 'R')}"), RED)
        t = db.settings(g.id)["tickets"]
        log_ch = g.get_channel(t.get("log") or 0)
        if log_ch:
            try:
                await log_ch.send(embed=e, file=f)
            except discord.HTTPException:
                pass
        else:
            await send_log(g, "mod", e, f)
        db.run("DELETE FROM tickets WHERE channel_id = ?", ch.id)
        await ch.delete(reason="ServerPilot Ticket geschlossen")


class Tickets(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        bot.add_dynamic_items(OpenTicket, CloseTicket)

    ticket = app_commands.Group(name="ticket", description="Ticket system",
                                default_permissions=discord.Permissions(manage_guild=True), guild_only=True)

    @ticket.command(name="panel", description="Post the ticket button in this channel")
    @app_commands.describe(title="Headline", text="Text", support_role="Team role that sees tickets",
                           category="Category for new tickets", log="Channel for closed-ticket transcripts")
    async def panel(self, interaction: discord.Interaction, title: str = "🎫 Support", text: str = None,
                    support_role: discord.Role = None, category: discord.CategoryChannel = None, log: discord.TextChannel = None):
        g = interaction.guild
        s = db.settings(g.id)
        s["tickets"].update(support_role=support_role.id if support_role else s["tickets"].get("support_role"),
                            category=category.id if category else s["tickets"].get("category"),
                            log=log.id if log else s["tickets"].get("log"))
        db.save(g.id, s)
        view = discord.ui.View(timeout=None)
        view.add_item(OpenTicket(T(g, "Ticket öffnen", "Open ticket")))
        await interaction.channel.send(embed=embed(title, text or T(g, "Brauchst du Hilfe? Klick auf den Knopf – es öffnet sich ein privater Kanal nur für dich und das Team.",
                                                                    "Need help? Click the button – a private channel opens just for you and the team."), BLUE), view=view)
        await interaction.response.send_message("✅", ephemeral=True)

    @ticket.command(name="add", description="Add someone to this ticket")
    async def add(self, interaction: discord.Interaction, member: discord.Member):
        if not db.one("SELECT 1 FROM tickets WHERE channel_id = ?", interaction.channel.id):
            return await interaction.response.send_message("❌", ephemeral=True)
        await interaction.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
        await interaction.response.send_message(embed=embed(None, f"➕ {member.mention}", GREEN))


async def setup(bot):
    await bot.add_cog(Tickets(bot))

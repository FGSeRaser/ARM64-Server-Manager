"""Server-Backup & Klonen (wie Xenon): Rollen, Kategorien, Kanäle, Rechte, Einstellungen – optional die letzten
Nachrichten. Auf demselben oder einem anderen Server wieder einspielen. von FGSeRaser – https://github.com/FGSeRaser"""
import asyncio
import base64
import io
import json
import logging
import os
import secrets
import time

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from core import db
from core.util import T, embed, ts, GREEN, RED, ORANGE, BLUE

log = logging.getLogger("backup")
DIR = os.path.join(db.DATA_DIR, "backups")
os.makedirs(DIR, exist_ok=True)
FORMAT = 1


def ow_dump(overwrites: dict) -> list:
    out = []
    for target, ow in overwrites.items():
        allow, deny = ow.pair()
        if isinstance(target, discord.Role):
            key = "everyone" if target.is_default() else f"role:{target.name}"
        else:
            key = f"member:{target.id}"
        out.append({"target": key, "allow": allow.value, "deny": deny.value})
    return out


async def snapshot(g: discord.Guild, messages: int = 0) -> dict:
    data = {
        "format": FORMAT, "created": time.time(), "source_id": g.id, "name": g.name,
        "settings": {
            "verification_level": g.verification_level.value,
            "default_notifications": g.default_notifications.value,
            "explicit_content_filter": g.explicit_content_filter.value,
            "afk_timeout": g.afk_timeout,
            "afk_channel": g.afk_channel.name if g.afk_channel else None,
            "system_channel": g.system_channel.name if g.system_channel else None,
        },
        "icon": None,
        "everyone": g.default_role.permissions.value,
        "roles": [],
        "categories": [],
        "orphans": [],
    }
    if g.icon:
        try:
            data["icon"] = base64.b64encode(await g.icon.read()).decode()
        except discord.HTTPException:
            pass
    for r in sorted(g.roles, key=lambda r: r.position):
        if r.is_default() or r.managed:
            continue
        data["roles"].append({"name": r.name, "color": r.color.value, "hoist": r.hoist, "mentionable": r.mentionable,
                              "permissions": r.permissions.value, "position": r.position})

    async def chan(c):
        d = {"name": c.name, "type": str(c.type), "position": c.position, "overwrites": ow_dump(c.overwrites)}
        if isinstance(c, (discord.TextChannel, discord.ForumChannel)):
            d.update(topic=c.topic, nsfw=c.nsfw, slowmode=c.slowmode_delay)
        if isinstance(c, (discord.VoiceChannel, discord.StageChannel)):
            d.update(bitrate=c.bitrate, user_limit=c.user_limit)
        if messages and isinstance(c, discord.TextChannel):
            msgs = []
            try:
                async for m in c.history(limit=messages, oldest_first=False):
                    if m.content or m.embeds or m.attachments:
                        msgs.append({"author": m.author.display_name, "avatar": m.author.display_avatar.url,
                                     "content": m.content[:2000],
                                     "embeds": [e.to_dict() for e in m.embeds[:3] if e.type == "rich"],
                                     "files": [a.url for a in m.attachments[:3]],
                                     "pinned": m.pinned, "ts": m.created_at.timestamp()})
            except discord.HTTPException:
                pass
            d["messages"] = list(reversed(msgs))
        return d

    for cat in g.categories:
        data["categories"].append({"name": cat.name, "position": cat.position, "overwrites": ow_dump(cat.overwrites),
                                   "channels": [await chan(c) for c in cat.channels]})
    data["orphans"] = [await chan(c) for c in g.channels if c.category is None and not isinstance(c, discord.CategoryChannel)]
    return data


def store(owner_id: int, g_id: int, g_name: str, name: str, data: dict) -> str:
    bid = secrets.token_hex(4)
    raw = json.dumps(data, ensure_ascii=False)
    with open(os.path.join(DIR, f"{bid}.json"), "w", encoding="utf-8") as f:
        f.write(raw)
    db.run("INSERT INTO backups (id, owner_id, guild_id, guild_name, name, created, size) VALUES (?, ?, ?, ?, ?, ?, ?)",
           bid, owner_id, g_id, g_name, name, data.get("created", time.time()), len(raw))
    return bid


def load_data(bid: str) -> dict | None:
    try:
        with open(os.path.join(DIR, f"{bid}.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def summary(data: dict) -> str:
    chans = sum(len(c["channels"]) for c in data["categories"]) + len(data["orphans"])
    msgs = sum(len(ch.get("messages", [])) for c in data["categories"] for ch in c["channels"]) + \
        sum(len(ch.get("messages", [])) for ch in data["orphans"])
    return f"🎭 {len(data['roles'])} · 📁 {len(data['categories'])} · 💬 {chans}" + (f" · ✉️ {msgs}" if msgs else "")


async def restore(g: discord.Guild, data: dict, replace: bool, progress, keep_channel_id: int = None, copy_name: bool = False):
    """Spielt ein Backup ein. replace=True löscht vorher Kanäle und Rollen (außer dem Befehls-Kanal)."""
    me = g.me
    if replace:
        await progress("🧹 1/5")
        for c in list(g.channels):
            if c.id != keep_channel_id:
                try:
                    await c.delete(reason="ServerPilot Backup laden")
                except discord.HTTPException:
                    pass
        for r in sorted(g.roles, key=lambda r: -r.position):
            if not r.is_default() and not r.managed and r < me.top_role:
                try:
                    await r.delete(reason="ServerPilot Backup laden")
                except discord.HTTPException:
                    pass
    await progress("🎭 2/5")
    roles = {}
    existing = {r.name: r for r in g.roles}
    for rd in data["roles"]:                       # von unten nach oben
        r = existing.get(rd["name"]) if not replace else None
        try:
            if r is None:
                r = await g.create_role(name=rd["name"], colour=discord.Colour(rd["color"]), hoist=rd["hoist"],
                                        mentionable=rd["mentionable"], permissions=discord.Permissions(rd["permissions"] & me.guild_permissions.value),
                                        reason="ServerPilot Backup")
            roles[rd["name"]] = r
        except discord.HTTPException as e:
            log.warning("Rolle %s: %s", rd["name"], e)
    try:
        await g.default_role.edit(permissions=discord.Permissions(data["everyone"] & me.guild_permissions.value))
    except discord.HTTPException:
        pass
    try:                                            # Reihenfolge der Rollen (unter der Bot-Rolle)
        top = me.top_role.position
        order = [r for r in roles.values() if r < me.top_role]
        await g.edit_role_positions({r: max(1, min(top - 1, i + 1)) for i, r in enumerate(order)})
    except discord.HTTPException:
        pass

    def ows(lst):
        out = {}
        for o in lst:
            t = o["target"]
            target = g.default_role if t == "everyone" else roles.get(t[5:]) if t.startswith("role:") else g.get_member(int(t[7:]))
            if target is not None:
                out[target] = discord.PermissionOverwrite.from_pair(discord.Permissions(o["allow"]), discord.Permissions(o["deny"]))
        return out

    created = {}

    async def make(cd, category=None):
        kind = cd["type"]
        try:
            if kind in ("voice",):
                c = await g.create_voice_channel(cd["name"], category=category, overwrites=ows(cd["overwrites"]),
                                                 bitrate=min(cd.get("bitrate") or 64000, int(g.bitrate_limit)),
                                                 user_limit=cd.get("user_limit") or 0)
            elif kind == "stage_voice":
                c = await g.create_stage_channel(cd["name"], category=category, overwrites=ows(cd["overwrites"]))
            elif kind == "forum":
                c = await g.create_forum(cd["name"], category=category, overwrites=ows(cd["overwrites"]), topic=cd.get("topic"))
            else:
                c = await g.create_text_channel(cd["name"], category=category, overwrites=ows(cd["overwrites"]),
                                                topic=cd.get("topic"), nsfw=cd.get("nsfw", False),
                                                slowmode_delay=cd.get("slowmode") or 0,
                                                news=(kind == "news" and "COMMUNITY" in g.features))
            created[cd["name"]] = c
            return c
        except discord.HTTPException as e:
            log.warning("Kanal %s: %s", cd["name"], e)

    await progress("📁 3/5")
    for cat in sorted(data["categories"], key=lambda c: c["position"]):
        try:
            category = await g.create_category(cat["name"], overwrites=ows(cat["overwrites"]))
        except discord.HTTPException:
            continue
        for cd in sorted(cat["channels"], key=lambda c: c["position"]):
            await make(cd, category)
    for cd in sorted(data["orphans"], key=lambda c: c["position"]):
        await make(cd)

    await progress("⚙️ 4/5")
    s = data.get("settings", {})
    edit = {}
    try:
        edit["verification_level"] = discord.VerificationLevel(s["verification_level"])
        edit["default_notifications"] = discord.NotificationLevel(s["default_notifications"])
        edit["explicit_content_filter"] = discord.ContentFilter(s["explicit_content_filter"])
        edit["afk_timeout"] = s["afk_timeout"]
    except (KeyError, ValueError):
        pass
    if s.get("afk_channel") in created and isinstance(created[s["afk_channel"]], discord.VoiceChannel):
        edit["afk_channel"] = created[s["afk_channel"]]
    if s.get("system_channel") in created and isinstance(created[s["system_channel"]], discord.TextChannel):
        edit["system_channel"] = created[s["system_channel"]]
    if data.get("icon"):
        edit["icon"] = base64.b64decode(data["icon"])
    if copy_name:
        edit["name"] = data["name"]
    try:
        await g.edit(**edit, reason="ServerPilot Backup")
    except discord.HTTPException as e:
        log.warning("Server-Einstellungen: %s", e)

    await progress("✉️ 5/5")
    all_ch = [cd for cat in data["categories"] for cd in cat["channels"]] + data["orphans"]
    for cd in all_ch:
        msgs = cd.get("messages") or []
        ch = created.get(cd["name"])
        if not msgs or not isinstance(ch, discord.TextChannel):
            continue
        try:
            hook = await ch.create_webhook(name="ServerPilot Backup")
        except discord.HTTPException:
            continue
        for m in msgs:
            try:
                content = m["content"] + ("\n" + "\n".join(m["files"]) if m.get("files") else "")
                await hook.send(content=content[:2000] or None, username=m["author"][:80], avatar_url=m["avatar"],
                                embeds=[discord.Embed.from_dict(e) for e in m.get("embeds", [])][:3],
                                allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass
        try:
            await hook.delete()
        except discord.HTTPException:
            pass
    return len(roles), len(created)


class Confirm(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=60)
        self.user_id, self.ok = user_id, None

    async def interaction_check(self, interaction):
        return interaction.user.id == self.user_id

    @discord.ui.button(label="Yes, load it", style=discord.ButtonStyle.danger, emoji="⚠️")
    async def yes(self, interaction, button):
        self.ok = True
        await interaction.response.edit_message(view=None)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def no(self, interaction, button):
        self.ok = False
        await interaction.response.edit_message(content="❌", embed=None, view=None)
        self.stop()


async def backup_choices(interaction: discord.Interaction, current: str):
    rows = db.q("SELECT id, name, guild_name, created FROM backups WHERE owner_id = ? ORDER BY created DESC LIMIT 25", interaction.user.id)
    return [app_commands.Choice(name=f"{r['id']} · {r['name']} · {r['guild_name']}"[:100], value=r["id"])
            for r in rows if current.lower() in f"{r['id']} {r['name']} {r['guild_name']}".lower()]


class Backup(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.auto.start()

    def cog_unload(self):
        self.auto.cancel()

    backup = app_commands.Group(name="backup", description="Save, clone and restore the server",
                                default_permissions=discord.Permissions(administrator=True), guild_only=True)

    @backup.command(name="create", description="Save roles, channels, permissions and settings (optionally recent messages)")
    @app_commands.describe(name="Name of the backup", messages="Also save the last X messages per channel (0–50)")
    async def create(self, interaction: discord.Interaction, name: str = None, messages: app_commands.Range[int, 0, 50] = 0):
        g = interaction.guild
        await interaction.response.defer(ephemeral=True, thinking=True)
        data = await snapshot(g, messages)
        bid = store(interaction.user.id, g.id, g.name, name or time.strftime("%d.%m.%Y %H:%M"), data)
        await interaction.followup.send(embed=embed(T(g, "💾 Backup gespeichert", "💾 Backup saved"),
                                                    T(g, f"**ID:** `{bid}`\n{summary(data)}\n\nAuf einem anderen Server klonen: dort `/backup load id:{bid}`",
                                                         f"**ID:** `{bid}`\n{summary(data)}\n\nClone to another server: run `/backup load id:{bid}` there"), GREEN), ephemeral=True)

    @backup.command(name="list", description="Your backups")
    async def list_(self, interaction: discord.Interaction):
        rows = db.q("SELECT * FROM backups WHERE owner_id = ? ORDER BY created DESC LIMIT 20", interaction.user.id)
        text = "\n".join(f"`{r['id']}` · **{r['name']}** · {r['guild_name']} · {ts(r['created'], 'd')} · {r['size'] // 1024} KB" for r in rows)
        await interaction.response.send_message(embed=embed("💾 Backups", text or "–", BLUE), ephemeral=True)

    @backup.command(name="info", description="What is inside a backup")
    @app_commands.autocomplete(id=backup_choices)
    async def info(self, interaction: discord.Interaction, id: str):
        data = self._own(interaction, id)
        if data is None:
            return await interaction.response.send_message("❌", ephemeral=True)
        cats = "\n".join(f"📁 **{c['name']}** – " + ", ".join(ch["name"] for ch in c["channels"])[:180] for c in data["categories"][:15])
        e = embed(f"💾 {data['name']}", f"{summary(data)}\n{ts(data['created'])}\n\n{cats}"[:4000], BLUE)
        e.add_field(name=T(interaction.guild, "Rollen", "Roles"), value=", ".join(r["name"] for r in reversed(data["roles"]))[:1024] or "–")
        await interaction.response.send_message(embed=e, ephemeral=True)

    def _own(self, interaction, bid: str):
        row = db.one("SELECT * FROM backups WHERE id = ? AND owner_id = ?", bid.strip(), interaction.user.id)
        return load_data(row["id"]) if row else None

    @backup.command(name="load", description="Load a backup into THIS server (clone)")
    @app_commands.autocomplete(id=backup_choices)
    @app_commands.describe(mode="replace = delete all channels & roles first · add = only add",
                           copy_name="Also take over the server name and icon")
    @app_commands.choices(mode=[app_commands.Choice(name="replace – exact copy (deletes everything first!)", value="replace"),
                                app_commands.Choice(name="add – only add channels & roles", value="add")])
    async def load(self, interaction: discord.Interaction, id: str, mode: app_commands.Choice[str], copy_name: bool = False):
        g = interaction.guild
        if interaction.user.id != g.owner_id and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("⛔", ephemeral=True)
        data = self._own(interaction, id)
        if data is None:
            return await interaction.response.send_message(embed=embed(None, T(g, "Backup nicht gefunden (nur eigene Backups).",
                                                                               "Backup not found (only your own backups)."), RED), ephemeral=True)
        view = Confirm(interaction.user.id)
        warn = T(g, f"**{data['name']}** ({summary(data)}) auf **{g.name}** laden?",
                 f"Load **{data['name']}** ({summary(data)}) into **{g.name}**?")
        if mode.value == "replace":
            warn += T(g, "\n\n⚠️ **Alle Kanäle und Rollen dieses Servers werden vorher gelöscht!**",
                      "\n\n⚠️ **All channels and roles of this server will be deleted first!**")
        await interaction.response.send_message(embed=embed("⚠️ Backup", warn, ORANGE), view=view, ephemeral=True)
        await view.wait()
        if not view.ok:
            return
        user = interaction.user

        async def progress(step):
            try:
                await user.send(f"⏳ **{g.name}**: {step}")
            except discord.HTTPException:
                pass

        await progress(T(g, "Backup wird geladen – das dauert ein paar Minuten.", "Loading backup – this takes a few minutes."))
        try:
            r, c = await restore(g, data, mode.value == "replace", progress, interaction.channel_id, copy_name)
            await progress(T(g, f"✅ Fertig: {r} Rollen, {c} Kanäle.", f"✅ Done: {r} roles, {c} channels."))
        except Exception as e:
            log.exception("restore")
            await progress(f"❌ {e}")

    @backup.command(name="delete", description="Delete one of your backups")
    @app_commands.autocomplete(id=backup_choices)
    async def delete(self, interaction: discord.Interaction, id: str):
        row = db.one("SELECT id FROM backups WHERE id = ? AND owner_id = ?", id, interaction.user.id)
        if not row:
            return await interaction.response.send_message("❌", ephemeral=True)
        db.run("DELETE FROM backups WHERE id = ?", id)
        try:
            os.remove(os.path.join(DIR, f"{id}.json"))
        except OSError:
            pass
        await interaction.response.send_message(embed=embed(None, f"🗑️ `{id}`", GREEN), ephemeral=True)

    @backup.command(name="export", description="Download a backup as file")
    @app_commands.autocomplete(id=backup_choices)
    async def export(self, interaction: discord.Interaction, id: str):
        row = db.one("SELECT * FROM backups WHERE id = ? AND owner_id = ?", id, interaction.user.id)
        if not row:
            return await interaction.response.send_message("❌", ephemeral=True)
        await interaction.response.send_message(file=discord.File(os.path.join(DIR, f"{id}.json"),
                                                                  filename=f"serverpilot-backup-{id}.json"), ephemeral=True)

    @backup.command(name="import", description="Import a backup file")
    async def import_(self, interaction: discord.Interaction, file: discord.Attachment):
        if file.size > 8_000_000:
            return await interaction.response.send_message("❌ > 8 MB", ephemeral=True)
        try:
            data = json.loads(await file.read())
            assert data.get("format") == FORMAT and "roles" in data and "categories" in data
        except Exception:
            return await interaction.response.send_message(embed=embed(None, T(interaction.guild, "Keine gültige ServerPilot-Backup-Datei.",
                                                                               "Not a valid ServerPilot backup file."), RED), ephemeral=True)
        bid = store(interaction.user.id, data.get("source_id", 0), data.get("name", "?"), f"Import {file.filename}"[:60], data)
        await interaction.response.send_message(embed=embed(None, f"✅ `{bid}` · {summary(data)}", GREEN), ephemeral=True)

    @backup.command(name="auto", description="Automatic daily backup of this server (keeps the last 3)")
    async def auto_cmd(self, interaction: discord.Interaction, on: bool):
        db.update(interaction.guild.id, auto_backup=interaction.user.id if on else None)
        await interaction.response.send_message(embed=embed(None, ("✅ " + T(interaction.guild, "Tägliches Backup an", "Daily backup on")) if on else "❌", GREEN), ephemeral=True)

    @tasks.loop(hours=24)
    async def auto(self):
        for g in self.bot.guilds:
            owner = db.settings(g.id).get("auto_backup")
            if not owner:
                continue
            try:
                data = await snapshot(g)
                store(owner, g.id, g.name, "Auto " + time.strftime("%d.%m.%Y"), data)
                old = db.q("SELECT id FROM backups WHERE guild_id = ? AND owner_id = ? AND name LIKE 'Auto %' ORDER BY created DESC LIMIT -1 OFFSET 3", g.id, owner)
                for r in old:
                    db.run("DELETE FROM backups WHERE id = ?", r["id"])
                    try:
                        os.remove(os.path.join(DIR, f"{r['id']}.json"))
                    except OSError:
                        pass
            except Exception:
                log.exception("Auto-Backup %s", g.id)

    @auto.before_loop
    async def before(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(300)


async def setup(bot):
    await bot.add_cog(Backup(bot))

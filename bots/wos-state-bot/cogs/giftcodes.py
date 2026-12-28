"""Gift codes: redeem automatically for every member (also new ones later)."""
import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

from core import db
from core.i18n import T, use_guild, pick, guild_lang
from core.util import embed, require_admin, table, log, utcnow, to_iso, from_iso, ts, GOOD, WARN, BAD
from core.wos_api import RESULTS, CODE_DEAD, result_text

DONE = {"SUCCESS", "RECEIVED", "SAME_TYPE", "STOVE_LV", "VIP_LV"}
CODE_RE = re.compile(r"^[A-Za-z0-9]{5,24}$")
DEAD_STATUS = {"CDK_NOT_FOUND": "ungueltig", "TIME_ERROR": "abgelaufen", "USAGE_LIMIT": "aufgebraucht"}

log_ = logging.getLogger("gift")


def status_text(status: str) -> str:
    """Status of a code (stored as German key)."""
    texts = {"aktiv": ("🟢 aktiv", "🟢 active"), "abgelaufen": ("⚪ abgelaufen", "⚪ expired"),
             "ungueltig": ("🔴 ungültig", "🔴 invalid"), "aufgebraucht": ("⚪ aufgebraucht", "⚪ used up")}
    de, en = texts.get(status, (status, status))
    return T(de, en)


@dataclass
class Job:
    guild_id: int
    code: str
    fids: list = None            # None = all active members
    channel_id: int = None
    message_id: int = None
    requested_by: str = ""
    quiet: bool = False          # catch-up for one new member: no progress message
    created: float = field(default_factory=time.time)


def looks_like_code(text: str) -> bool:
    return bool(CODE_RE.match(text)) and not text.isdigit() and any(c.isalpha() for c in text)


class GiftCodes(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.queue: asyncio.Queue = asyncio.Queue()
        self.worker_task = None
        self.current = None

    async def cog_load(self):
        self.worker_task = asyncio.create_task(self.worker())
        db.run("CREATE TABLE IF NOT EXISTS code_feed (code TEXT PRIMARY KEY, first_seen TEXT, last_seen TEXT)")
        self.last_check = None
        self.last_report = {}
        self.code_search.start()

    async def cog_unload(self):
        if self.worker_task:
            self.worker_task.cancel()
        self.code_search.cancel()

    # ---------- Automatic code search (no one has to post anything) ----------

    @tasks.loop(minutes=15)
    async def code_search(self):
        from core import code_quellen
        codes, self.last_report = await code_quellen.fetch_active()
        self.last_check = utcnow()
        now = db.now_iso()
        for code in codes:
            if db.one("SELECT 1 FROM code_feed WHERE code = ?", code):
                db.run("UPDATE code_feed SET last_seen = ? WHERE code = ?", now, code)
            else:
                db.run("INSERT INTO code_feed (code, first_seen, last_seen) VALUES (?, ?, ?)", code, now, now)
        if not codes:
            return
        for guild in self.bot.guilds:
            s = db.settings(guild.id)
            if not s["auto_fetch"] or not s["state"] or not s["code_channel_id"]:
                continue
            if not db.one("SELECT 1 FROM members WHERE guild_id = ? AND active = 1", guild.id):
                continue
            channel = self.bot.get_channel(s["code_channel_id"])
            if channel is None:
                continue
            for code in sorted(codes):
                if not self.add_code(guild.id, code, self.bot.user.id):
                    continue
                use_guild(guild.id)
                try:
                    await channel.send(embed=embed(T("🆕 Neuer Geschenkcode gefunden", "🆕 New gift code found"),
                                                   T(f"**{code}** – wird jetzt automatisch für alle eingelöst.",
                                                     f"**{code}** – is now being redeemed for everyone automatically."), GOOD))
                    await self.start_job(channel, guild.id, code, T("automatische Suche", "automatic search"))
                except discord.HTTPException:
                    log_.warning("Code-Kanal in %s nicht erreichbar", guild.id)
                await log(self.bot, guild.id, f"🆕 Code {code} automatisch gefunden und eingeplant",
                          f"🆕 Code {code} found automatically and queued")

    @code_search.before_loop
    async def _before_search(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(30)

    # ---------- Queue ----------

    def add_code(self, guild_id: int, code: str, user_id: int) -> bool:
        """Saves the code. Returns False if it was known already."""
        if db.one("SELECT 1 FROM gift_codes WHERE guild_id = ? AND code = ?", guild_id, code):
            return False
        db.run("INSERT INTO gift_codes (guild_id, code, added_by, added_at, status) VALUES (?, ?, ?, ?, 'aktiv')",
               guild_id, code, user_id, db.now_iso())
        return True

    def catch_up(self, guild_id: int, fid: str) -> None:
        """New member: redeem the active codes of the last 30 days for them."""
        since = to_iso(utcnow() - timedelta(days=30))
        for row in db.q("SELECT code FROM gift_codes WHERE guild_id = ? AND status = 'aktiv' AND added_at >= ?", guild_id, since):
            self.queue.put_nowait(Job(guild_id, row["code"], fids=[fid], quiet=True, requested_by="catch-up"))

    async def start_job(self, channel: discord.abc.Messageable, guild_id: int, code: str, requested_by: str,
                        fids=None, reply_to: discord.Message = None) -> None:
        """Public progress message (server language) + job in the queue."""
        lang = guild_lang(guild_id)
        position = self.queue.qsize() + (1 if self.current else 0)
        text = pick(lang, f"⏳ Code **{code}** steht in der Warteschlange", f"⏳ Code **{code}** is queued")
        if position:
            text += pick(lang, f" (Position {position + 1})", f" (position {position + 1})")
        use_guild(guild_id)
        title = T("🎁 Geschenkcode", "🎁 Gift code")
        if reply_to is not None:
            message = await reply_to.reply(embed=embed(title, text + " …"), mention_author=False)
        else:
            message = await channel.send(embed=embed(title, text + " …"))
        await self.queue.put(Job(guild_id, code, fids, message.channel.id, message.id, requested_by))

    async def worker(self):
        await self.bot.wait_until_ready()
        while True:
            job = await self.queue.get()
            self.current = job
            try:
                use_guild(job.guild_id)
                await self.process(job)
            except Exception:
                log_.exception("Fehler beim Einlösen von %s", job.code)
            finally:
                self.current = None
                self.queue.task_done()

    async def _message(self, job: Job):
        if not job.channel_id:
            return None
        channel = self.bot.get_channel(job.channel_id)
        if channel is None:
            return None
        try:
            return await channel.fetch_message(job.message_id)
        except discord.HTTPException:
            return None

    async def process(self, job: Job) -> None:
        gid = job.guild_id
        default_state = db.settings(gid)["state"]
        code_row = db.one("SELECT * FROM gift_codes WHERE guild_id = ? AND code = ?", gid, job.code)
        if code_row is None or (code_row["status"] != "aktiv" and job.quiet):
            return
        if job.fids:
            members = [m for f in job.fids for m in db.q("SELECT * FROM members WHERE guild_id = ? AND fid = ?", gid, f)]
        else:
            members = list(db.q("SELECT * FROM members WHERE guild_id = ? AND active = 1 ORDER BY name COLLATE NOCASE", gid))
        done = {r["fid"]: r["status"] for r in db.q("SELECT fid, status FROM code_redemptions WHERE guild_id = ? AND code = ?", gid, job.code)}
        todo = [m for m in members if done.get(m["fid"]) not in DONE]
        message = None if job.quiet else await self._message(job)
        counts, problems = {}, []
        started = time.monotonic()
        last_edit = 0.0
        dead = None

        async def show(final: bool = False, force: bool = False):
            nonlocal last_edit
            if message is None or (not final and not force and time.monotonic() - last_edit < 6):
                return
            last_edit = time.monotonic()
            processed = sum(counts.values())
            skipped = len(members) - len(todo)
            lines = [T(f"**Code:** `{job.code}` · angefordert von {job.requested_by}",
                       f"**Code:** `{job.code}` · requested by {job.requested_by}"),
                     T(f"**Fortschritt:** {processed}/{len(todo)}", f"**Progress:** {processed}/{len(todo)}")]
            if skipped:
                lines.append(T(f"Übersprungen (haben ihn schon): {skipped}", f"Skipped (already have it): {skipped}"))
            for status, n in sorted(counts.items(), key=lambda x: -x[1]):
                lines.append(f"• {result_text(status)}: **{n}**")
            if dead:
                lines.append(T(f"\n🔴 Der Code ist ungültig: **{result_text(dead)}** – abgebrochen.",
                               f"\n🔴 The code is not usable: **{result_text(dead)}** – stopped."))
            if problems and final:
                lines.append(T("\n**Bitte prüfen:**\n", "\n**Please check:**\n") + "\n".join(problems[:15]))
            if final and not dead:
                seconds = int(time.monotonic() - started)
                lines.append(T(f"\n✅ Fertig in {seconds} s.", f"\n✅ Done in {seconds} s."))
            color = BAD if dead else (GOOD if final else WARN)
            try:
                await message.edit(embed=embed(T("🎁 Geschenkcode", "🎁 Gift code"), "\n".join(lines)[:4000], color))
            except discord.HTTPException:
                pass

        if not todo:
            await show(final=True)
            return
        await show(force=True)
        any_success = any(s in DONE for s in done.values())
        for m in todo:
            state = m["state"] or default_state
            if not state:
                counts["NO_STATE"] = counts.get("NO_STATE", 0) + 1
                problems.append(f"{m['name']}: {result_text('NO_STATE')}")
                continue
            result = await self.bot.gift.redeem(m["fid"], state, job.code)
            counts[result] = counts.get(result, 0) + 1
            db.run("INSERT OR REPLACE INTO code_redemptions (guild_id, code, fid, status, at) VALUES (?, ?, ?, ?, ?)",
                   gid, job.code, m["fid"], result, db.now_iso())
            if result in DONE:
                any_success = True
            elif result in CODE_DEAD and not any_success:
                dead = result
                db.run("UPDATE gift_codes SET status = ? WHERE guild_id = ? AND code = ?", DEAD_STATUS[result], gid, job.code)
                break
            elif result in ("STATE_MISMATCH", "NO_PLAYER", "RETRY"):
                problems.append(f"{m['name']} (`{m['fid']}`): {result_text(result)}")
            await show()
        db.run("UPDATE gift_codes SET last_run = ? WHERE guild_id = ? AND code = ?", db.now_iso(), gid, job.code)
        await show(final=True)
        if not job.quiet:
            ok = sum(n for s, n in counts.items() if s in DONE)
            await log(self.bot, gid, f"🎁 Code {job.code}: {ok}/{len(todo)} erfolgreich" + (f" · {RESULTS[dead][0]}" if dead else ""),
                      f"🎁 Code {job.code}: {ok}/{len(todo)} successful" + (f" · {RESULTS[dead][1]}" if dead else ""))

    # ---------- Code channel ----------

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None:
            return
        s = db.settings(message.guild.id)
        if not s["code_channel_id"] or message.channel.id != s["code_channel_id"] or not s["auto_redeem"]:
            return
        words = re.findall(r"[A-Za-z0-9]+", message.content)
        candidates = [w for w in words if looks_like_code(w)]
        # Only short messages: "Code: ABC123" or just the code
        if not candidates or len(words) > 6:
            return
        code = max(candidates, key=len)
        if not self.add_code(message.guild.id, code, message.author.id):
            await message.add_reaction("🔁")
            return
        await message.add_reaction("🎁")
        await self.start_job(message.channel, message.guild.id, code, message.author.display_name, reply_to=message)

    # ---------- Commands ----------

    group = app_commands.Group(name="code", description="Geschenkcodes", guild_only=True)

    @group.command(name="einloesen", description="Code für alle Mitglieder einlösen")
    @app_commands.describe(code="Der Geschenkcode, z. B. WOSHAPPY2026")
    async def redeem(self, interaction: discord.Interaction, code: str):
        code = code.strip()
        if not looks_like_code(code):
            await interaction.response.send_message(T("Das sieht nicht wie ein Geschenkcode aus (nur Buchstaben und Zahlen).",
                                                      "That does not look like a gift code (letters and numbers only)."), ephemeral=True)
            return
        gid = interaction.guild.id
        if not db.settings(gid)["state"]:
            await interaction.response.send_message(T("Bitte zuerst `/setup grundlagen` (Staatsnummer).",
                                                      "Please run `/setup basics` first (state number)."), ephemeral=True)
            return
        new = self.add_code(gid, code, interaction.user.id)
        if not new:
            row = db.one("SELECT status FROM gift_codes WHERE guild_id = ? AND code = ?", gid, code)
            if row["status"] != "aktiv":
                await interaction.response.send_message(T(f"Der Code ist bereits {status_text(row['status'])}.",
                                                          f"The code is already {status_text(row['status'])}."), ephemeral=True)
                return
        await interaction.response.send_message(
            T(f"🎁 `{code}` wird eingelöst …", f"🎁 Redeeming `{code}` …") if new else
            T(f"🎁 `{code}` wird für alle Fehlenden erneut eingelöst …", f"🎁 Redeeming `{code}` again for everyone still missing …"),
            ephemeral=True)
        await self.start_job(interaction.channel, gid, code, interaction.user.display_name)

    @group.command(name="liste", description="Alle Codes mit Ergebnis")
    async def list_(self, interaction: discord.Interaction):
        gid = interaction.guild.id
        rows = db.q("SELECT * FROM gift_codes WHERE guild_id = ? ORDER BY added_at DESC LIMIT 25", gid)
        if not rows:
            await interaction.response.send_message(T("Noch keine Codes.", "No codes yet."), ephemeral=True)
            return
        members = db.one("SELECT COUNT(*) AS n FROM members WHERE guild_id = ? AND active = 1", gid)["n"]
        lines = []
        for r in rows:
            ok = db.one("SELECT COUNT(*) AS n FROM code_redemptions WHERE guild_id = ? AND code = ? "
                        "AND status IN ('SUCCESS','RECEIVED','SAME_TYPE')", gid, r["code"])["n"]
            lines.append(f"`{r['code']}` · {status_text(r['status'])} · {ok}/{members} · {ts(from_iso(r['added_at']), 'R')}")
        await interaction.response.send_message(embed=embed(T("🎁 Geschenkcodes", "🎁 Gift codes"), "\n".join(lines)), ephemeral=True)

    @group.command(name="status", description="Wer hat einen Code schon bekommen?")
    @app_commands.describe(code="Der Geschenkcode")
    async def status(self, interaction: discord.Interaction, code: str):
        gid = interaction.guild.id
        results = {r["fid"]: r["status"] for r in db.q("SELECT fid, status FROM code_redemptions WHERE guild_id = ? AND code = ?",
                                                        gid, code.strip())}
        members = db.q("SELECT * FROM members WHERE guild_id = ? AND active = 1 ORDER BY name COLLATE NOCASE", gid)
        row = db.one("SELECT status FROM gift_codes WHERE guild_id = ? AND code = ?", gid, code.strip())
        dead = row is not None and row["status"] != "aktiv"
        lines = []
        for m in members:
            status = results.get(m["fid"])
            text = result_text(status) if status or not dead else "–"
            lines.append((m["name"], m["fid"], text))
        if not lines:
            await interaction.response.send_message(T("Keine Mitglieder.", "No members."), ephemeral=True)
            return
        head = T("Status des Codes: ", "Code status: ") + (status_text(row["status"]) if row else T("unbekannt", "unknown"))
        if dead:
            head += T("\nDer Code funktioniert nicht mehr – für die übrigen wurde er deshalb nicht mehr versucht (–).",
                      "\nThe code no longer works – so it was not tried for the rest (–).")
        names = [m["name"].lower() for m in members]
        twice = sorted({m["name"] for m in members if names.count(m["name"].lower()) > 1})
        if twice:
            head += T(f"\n⚠️ Doppelte Namen: {', '.join(twice)} – an der ID erkennst du, welcher Eintrag falsch ist (`/mitglied entfernen`).",
                      f"\n⚠️ Duplicate names: {', '.join(twice)} – the ID tells you which entry is wrong (`/member remove`).")
        if any(results.get(m["fid"]) == "STATE_MISMATCH" for m in members):
            head += T("\n„ID passt nicht zum Staat“: Spieler-ID oder Staat falsch → `/mitglied bearbeiten` (Feld staat) oder Eintrag löschen.",
                      "\n\"ID does not match the state\": player ID or state wrong → `/member edit` (field state) or delete the entry.")
        await interaction.response.send_message(embed=embed(f"🎁 {code}", head + "\n" + table(lines[:60], [16, 10, 24])), ephemeral=True)

    @status.autocomplete("code")
    async def code_autocomplete(self, interaction: discord.Interaction, current: str):
        rows = db.q("SELECT code FROM gift_codes WHERE guild_id = ? AND code LIKE ? ORDER BY added_at DESC LIMIT 25",
                    interaction.guild.id, f"%{current}%")
        return [app_commands.Choice(name=r["code"], value=r["code"]) for r in rows]

    @group.command(name="automatisch", description="Codes aus dem Code-Kanal automatisch einlösen (an/aus)")
    @app_commands.describe(an="An oder aus")
    async def auto(self, interaction: discord.Interaction, an: bool):
        if not await require_admin(interaction):
            return
        db.set_setting(interaction.guild.id, "auto_redeem", 1 if an else 0)
        await interaction.response.send_message(T("Automatisches Einlösen: ", "Automatic redeeming: ")
                                                + (T("**an**", "**on**") if an else T("**aus**", "**off**")), ephemeral=True)


    @group.command(name="suche", description="Neue Codes automatisch im Netz suchen und für alle einlösen (an/aus, Leiter)")
    @app_commands.describe(an="An oder aus (leer lassen = nur Status anzeigen)")
    async def search(self, interaction: discord.Interaction, an: bool = None):
        gid = interaction.guild.id
        if an is not None:
            if not await require_admin(interaction):
                return
            db.set_setting(gid, "auto_fetch", 1 if an else 0)
        s = db.settings(gid)
        state = T("**an**", "**on**") if s["auto_fetch"] else T("**aus**", "**off**")
        lines = [T(f"Automatische Code-Suche: {state} · alle 15 Minuten", f"Automatic code search: {state} · every 15 minutes")]
        if self.last_check:
            lines.append(T("Zuletzt gesucht: ", "Last search: ") + ts(self.last_check, "R"))
        for name, result in self.last_report.items():
            lines.append(f"• {name}: " + (T(f"{result} aktive Codes", f"{result} active codes") if isinstance(result, int) else str(result)))
        recent = db.q("SELECT code, first_seen FROM code_feed ORDER BY first_seen DESC LIMIT 8")
        if recent:
            lines.append(T("\n**Zuletzt gefunden:** ", "\n**Found recently:** ") + " · ".join(f"`{r['code']}`" for r in recent))
        if not s["code_channel_id"]:
            lines.append(T("\n⚠️ Kein Code-Kanal gesetzt (`/setup kanal`).", "\n⚠️ No code channel set (`/setup channel`)."))
        await interaction.response.send_message(embed=embed(T("🔎 Code-Suche", "🔎 Code search"), "\n".join(lines),
                                                            GOOD if s["auto_fetch"] else WARN), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(GiftCodes(bot))

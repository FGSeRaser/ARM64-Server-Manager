"""
Zeitplan des Staats: Server-Tag, aktuelle und nächste Helden-Generation (mit Resttagen), Meilensteine und SvS-Termine.
- Leiter tragen die echte Generation ein (/zeitplan generation) – der Bot rechnet von dort weiter (alle ~80 Tage).
- Status-Kanal: eine Nachricht, die sich von selbst aktualisiert (Tag, Gen, Resttage bis zur nächsten Gen, nächstes SvS).
- Ankündigungen: neue Generation (auch 3 Tage vorher), SvS-Vorbereitung, Tag vor dem Kampf, Kampftag.
by FGSeRaser – https://github.com/FGSeRaser
"""
import logging
from datetime import datetime, timedelta, timezone, date

import discord
from discord import app_commands
from discord.ext import commands, tasks

from core import db
from core.i18n import T, use_guild, use, current, guild_lang
from core.util import embed, require_admin, parse_day, ts, day_text, COLOR

log_ = logging.getLogger("staat")

# Helden je Generation
GEN_HELDEN = {
    1: "Jeronimo, Natalia, Molly, Zinman, Sergey, Jessie, Bahiti, Patrick …",
    2: "Flint, Philly, Alonso",
    3: "Logan, Mia, Greg",
    4: "Ahmose, Reina, Lynn",
    5: "Hector, Norah, Gwen",
    6: "Wu Ming, Renee, Wayne",
    7: "Edith, Gordon, Bradley",
    8: "Gatot, Sonya, Hendrik",
    9: "Magnus, Fred, Xura",
    10: "Gregory, Freya, Blanchette",
    11: "Eleonora, Lloyd, Rufus",
    12: "Hervor, Karol, Ligeia",
    13: "Gisela, Flora, Vulcanus",
}

# Richtwerte (Server-Tag) – nur solange keine echte Generation eingetragen ist.
# Die Quellen widersprechen sich; ab Gen 3 kommt ungefähr alle 80 Tage eine neue Generation.
GEN_TAG = {1: 0, 2: 40, 3: 120, 4: 195, 5: 270, 6: 360, 7: 440, 8: 520, 9: 600}
GEN_ABSTAND = 80


def gen_richttag(nr: int) -> int:
    if nr in GEN_TAG:
        return GEN_TAG[nr]
    return GEN_TAG[9] + (nr - 9) * GEN_ABSTAND


def gen_helden(nr: int) -> str:
    return GEN_HELDEN.get(nr, T("Helden noch nicht bekannt", "heroes not known yet"))


# weitere Meilensteine: (Tag, Deutsch, Englisch)
MEILENSTEINE = [
    (53, "Haustiere 1–3 (Höhlenhyäne, Polarwolf, Moschusochse)", "Pets 1–3 (Cave Hyena, Arctic Wolf, Musk Ox)"),
    (54, "Sonnenfeuer-Burg (erste Burgschlacht)", "Sunfire Castle (first castle battle)"),
    (60, "Feuerkristall-Zeitalter 1–3", "Fire Crystal era 1–3"),
    (85, "SvS (State of Power) und König des Eisfelds", "SvS (State of Power) and King of Icefield"),
    (91, "Haustiere 4–5 (Titan-Roc, Riesentapir)", "Pets 4–5 (Titan Roc, Giant Tapir)"),
    (143, "Haustiere 6–7 (Riesenhirsch, Schneeleopard)", "Pets 6–7 (Giant Elk, Snow Leopard)"),
    (150, "Kristall-Labor", "Crystal Laboratory"),
    (180, "Legendäre Häuptlingsausrüstung", "Legendary Chief Gear"),
    (200, "Haustiere 8–9 (Schneeaffe, Höhlenlöwe)", "Pets 8–9 (Snow Ape, Cave Lion)"),
    (220, "Kriegsakademie / T11", "War Academy / T11"),
    (280, "Haustiere 10–11 (Eisennashorn, Säbelzahntiger)", "Pets 10–11 (Iron Rhino, Saber-tooth Tiger)"),
    (315, "Feuerkristall 6–8", "Fire Crystal 6–8"),
    (370, "Haustiere 12–13 (Mammut, Frostgorilla)", "Pets 12–13 (Mammoth, Frost Gorilla)"),
    (500, "Feuerkristall 9–10", "Fire Crystal 9–10"),
]

SVS_AB_TAG = 85           # erstes SvS ungefähr ab diesem Server-Tag
SVS_ABSTAND = 28          # SvS alle 4 Wochen
VORANKUENDIGUNG_TAGE = 3  # so viele Tage vor einer neuen Generation wird angekündigt

# bekannte Eröffnungsdaten (UTC) – greifen automatisch, wenn im Setup diese Staatsnummer eingetragen ist
BEKANNTE_STAATEN = {
    1865: "2024-10-08",   # 08.10.2024 09:45 UTC (laut State-Tracker)
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS state_info (
    guild_id INTEGER PRIMARY KEY,
    open_date TEXT,
    svs_anchor TEXT,
    svs_interval INTEGER DEFAULT 28,
    channel_id INTEGER,
    role_id INTEGER
);
CREATE TABLE IF NOT EXISTS state_announced (
    guild_id INTEGER, key TEXT, at TEXT,
    PRIMARY KEY (guild_id, key)
);
"""
SPALTEN = [("gen_now", "INTEGER"), ("gen_since", "TEXT"), ("next_gen_date", "TEXT"),
           ("status_channel_id", "INTEGER"), ("status_message_id", "INTEGER")]


def tabellen_anlegen() -> None:
    conn = db.db()
    conn.executescript(SCHEMA)
    vorhanden = {r[1] for r in conn.execute("PRAGMA table_info(state_info)")}
    for name, typ in SPALTEN:
        if name not in vorhanden:
            conn.execute(f"ALTER TABLE state_info ADD COLUMN {name} {typ}")
    conn.commit()


def heute() -> date:
    return datetime.now(timezone.utc).date()


def mitternacht(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)


def setze(gid: int, spalte: str, wert) -> None:
    db.run(f"UPDATE state_info SET {spalte} = ? WHERE guild_id = ?", wert, gid)


def info_row(guild_id: int):
    row = db.one("SELECT * FROM state_info WHERE guild_id = ?", guild_id)
    if row is None or not row["open_date"]:
        try:
            nr = db.settings(guild_id)["state"]
        except Exception:
            nr = None
        bekannt = BEKANNTE_STAATEN.get(int(nr)) if nr else None
        if bekannt:
            if row is None:
                db.run("INSERT INTO state_info (guild_id, open_date) VALUES (?, ?)", guild_id, bekannt)
            else:
                setze(guild_id, "open_date", bekannt)
            row = db.one("SELECT * FROM state_info WHERE guild_id = ?", guild_id)
    return row


def server_tag(open_date: date, an: date = None) -> int:
    return ((an or heute()) - open_date).days


def gen_stand(row, od: date) -> dict:
    """Aktuelle und nächste Generation.
    nr, seit (Datum|None), naechste, am (Datum|None), geschaetzt (True = nur Richtwert)."""
    h = heute()
    if row["gen_now"]:
        nr = int(row["gen_now"])
        seit = date.fromisoformat(row["gen_since"]) if row["gen_since"] else None
        if row["next_gen_date"]:
            am, geschaetzt = date.fromisoformat(row["next_gen_date"]), False
        elif seit:
            am, geschaetzt = seit + timedelta(days=GEN_ABSTAND), True
        else:
            am, geschaetzt = None, True
        # eingetragener Termin vorbei -> die nächste Gen ist da, danach wieder ~80 Tage
        while am is not None and am <= h:
            nr, seit = nr + 1, am
            am, geschaetzt = seit + timedelta(days=GEN_ABSTAND), True
        return {"nr": nr, "seit": seit, "naechste": nr + 1, "am": am, "geschaetzt": geschaetzt, "manuell": True}
    tag = server_tag(od)
    nr = 1
    while gen_richttag(nr + 1) <= tag:
        nr += 1
    return {"nr": nr, "seit": od + timedelta(days=gen_richttag(nr)), "naechste": nr + 1,
            "am": od + timedelta(days=gen_richttag(nr + 1)), "geschaetzt": True, "manuell": False}


def svs_termine(row, open_date: date, anzahl: int = 3):
    """Die nächsten SvS-Kampftage (Samstage). geschaetzt=True, wenn kein Termin eingetragen ist."""
    abstand = int(row["svs_interval"] or SVS_ABSTAND)
    h = heute()
    if row["svs_anchor"]:
        anker, geschaetzt = date.fromisoformat(row["svs_anchor"]), False
    else:
        anker = open_date + timedelta(days=SVS_AB_TAG)
        anker += timedelta(days=(5 - anker.weekday()) % 7)
        geschaetzt = True
    if anker < h:
        anker += timedelta(days=-(-((h - anker).days) // abstand) * abstand)
    elif not geschaetzt:
        while anker - timedelta(days=abstand) >= h:
            anker -= timedelta(days=abstand)
    return [anker + timedelta(days=i * abstand) for i in range(anzahl)], geschaetzt


def tage_text(n: int) -> str:
    if n == 0:
        return T("heute", "today")
    if n == 1:
        return T("morgen", "tomorrow")
    return T(f"in {n} Tagen", f"in {n} days")


def rest_text(n: int) -> str:
    if n <= 0:
        return T("**heute**", "**today**")
    return T(f"noch **{n} Tag{'e' if n != 1 else ''}**", f"**{n} day{'s' if n != 1 else ''}** remaining")


class Staat(commands.Cog):
    zeitplan_gruppe = app_commands.Group(name="zeitplan", description="Staat: Server-Tag, Helden-Generationen und SvS-Termine", guild_only=True)

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        tabellen_anlegen()
        self.schleife.start()

    def cog_unload(self):
        self.schleife.cancel()

    def _zeile_sicher(self, gid: int):
        if db.one("SELECT 1 FROM state_info WHERE guild_id = ?", gid) is None:
            db.run("INSERT INTO state_info (guild_id) VALUES (?)", gid)

    async def _nicht_eingerichtet(self, interaction: discord.Interaction) -> bool:
        row = info_row(interaction.guild.id)
        if row is None or not row["open_date"]:
            await interaction.response.send_message(T(
                "Noch nicht eingerichtet. Ein Leiter trägt mit `/zeitplan einrichten` das Eröffnungsdatum oder den heutigen Server-Tag ein.",
                "Not set up yet. A leader enters the opening date or today's server day with `/zeitplan einrichten`."), ephemeral=True)
            return True
        return False

    # ---------------------------------------------------------------- einrichten
    @zeitplan_gruppe.command(name="einrichten", description="Eröffnungsdatum, SvS-Termin und Ankündigungskanal festlegen (nur Leiter)")
    @app_commands.describe(eroeffnung="Eröffnungsdatum des Staats (UTC), z. B. 14.03.2025",
                           servertag="Oder: der heutige Server-Tag (z. B. 312) – dann wird das Datum berechnet",
                           svs_kampftag="Datum eines SvS-Kampftags (letzter oder nächster Samstag), z. B. 22.11.2026",
                           svs_abstand="Tage zwischen zwei SvS (Standard 28)",
                           kanal="Kanal für automatische Ankündigungen (neue Generation, SvS)",
                           rolle="Rolle, die bei Ankündigungen erwähnt wird")
    async def einrichten(self, interaction: discord.Interaction, eroeffnung: str = None,
                         servertag: app_commands.Range[int, 0, 5000] = None, svs_kampftag: str = None,
                         svs_abstand: app_commands.Range[int, 7, 60] = None, kanal: discord.TextChannel = None,
                         rolle: discord.Role = None):
        if not await require_admin(interaction):
            return
        gid = interaction.guild.id
        self._zeile_sicher(gid)
        if eroeffnung:
            setze(gid, "open_date", parse_day(eroeffnung).isoformat())
        elif servertag is not None:
            setze(gid, "open_date", (heute() - timedelta(days=servertag)).isoformat())
        if svs_kampftag:
            setze(gid, "svs_anchor", parse_day(svs_kampftag).isoformat())
        if svs_abstand:
            setze(gid, "svs_interval", int(svs_abstand))
        if kanal:
            setze(gid, "channel_id", kanal.id)
        if rolle:
            setze(gid, "role_id", rolle.id)
        if await self._nicht_eingerichtet(interaction):
            return
        await interaction.response.send_message(embed=self._info_embed(interaction.guild), ephemeral=True)
        await self._status_aktualisieren(info_row(gid))

    # ---------------------------------------------------------------- generation
    @zeitplan_gruppe.command(name="generation", description="Echte Helden-Generation eintragen – der Bot rechnet von dort weiter (nur Leiter)")
    @app_commands.describe(aktuell="Welche Generation habt ihr gerade? (0 = wieder nur Richtwerte nutzen)",
                           seit="Seit wann gibt es diese Generation? z. B. 05.09.2026",
                           naechste="Wann kommt die nächste Generation? (wenn im Spiel schon angekündigt) z. B. 02.12.2026")
    async def generation_cmd(self, interaction: discord.Interaction, aktuell: app_commands.Range[int, 0, 40],
                             seit: str = None, naechste: str = None):
        if not await require_admin(interaction):
            return
        gid = interaction.guild.id
        self._zeile_sicher(gid)
        if aktuell == 0:
            for sp in ("gen_now", "gen_since", "next_gen_date"):
                setze(gid, sp, None)
        else:
            setze(gid, "gen_now", int(aktuell))
            setze(gid, "gen_since", parse_day(seit).isoformat() if seit else None)
            setze(gid, "next_gen_date", parse_day(naechste).isoformat() if naechste else None)
        if await self._nicht_eingerichtet(interaction):
            return
        row = info_row(gid)
        hinweis = ""
        if aktuell and not seit and not naechste:
            hinweis = T("\nTipp: Mit `seit:` oder `naechste:` kann ich die Resttage bis zur nächsten Generation ausrechnen.",
                        "\nTip: With `seit:` or `naechste:` I can calculate the days until the next generation.")
        await interaction.response.send_message(T("✅ Gespeichert.", "✅ Saved.") + hinweis,
                                                embed=self._info_embed(interaction.guild), ephemeral=True)
        await self._status_aktualisieren(row)

    # ---------------------------------------------------------------- status-kanal
    @zeitplan_gruppe.command(name="statuskanal", description="Kanal mit einer Nachricht, die sich selbst aktualisiert (Tag, Gen, Resttage, SvS) (nur Leiter)")
    @app_commands.describe(kanal="Der Kanal für die Status-Nachricht")
    async def statuskanal(self, interaction: discord.Interaction, kanal: discord.TextChannel):
        if not await require_admin(interaction):
            return
        gid = interaction.guild.id
        self._zeile_sicher(gid)
        if await self._nicht_eingerichtet(interaction):
            return
        alt = info_row(gid)
        if alt["status_channel_id"] and alt["status_message_id"]:
            try:
                ch = self.bot.get_channel(alt["status_channel_id"])
                if ch:
                    await (await ch.fetch_message(alt["status_message_id"])).delete()
            except Exception:
                pass
        setze(gid, "status_channel_id", kanal.id)
        setze(gid, "status_message_id", None)
        await interaction.response.send_message(T(f"✅ Status-Nachricht kommt in {kanal.mention} und aktualisiert sich alle 15 Minuten.",
                                                  f"✅ Status message goes to {kanal.mention} and updates every 15 minutes."), ephemeral=True)
        await self._status_aktualisieren(info_row(gid))

    # ---------------------------------------------------------------- info
    @zeitplan_gruppe.command(name="info", description="Server-Tag, Generation, nächste Generation und nächstes SvS")
    async def info(self, interaction: discord.Interaction):
        if await self._nicht_eingerichtet(interaction):
            return
        await interaction.response.send_message(embeds=self._embeds(interaction.guild.id, lambda: self._info_embed(interaction.guild)))

    def _embeds(self, guild_id: int, bauen) -> list:
        """Öffentliche Embeds in der Server-Sprache – bei Deutsch + English je ein Embed pro Sprache."""
        vorher = current()
        sprache = guild_lang(guild_id)
        try:
            if sprache == "both":
                ergebnis = []
                for l in ("de", "en"):
                    use(l)
                    ergebnis.append(bauen())
                return ergebnis
            use(sprache)
            return [bauen()]
        finally:
            use(vorher)

    def _staatsname(self, guild_id: int) -> str:
        nr = db.settings(guild_id)["state"]
        return T(f"Staat {nr}", f"State {nr}") if nr else T("Unser Staat", "Our state")

    def _gen_felder(self, e: discord.Embed, g: dict) -> None:
        akt = f"**Gen {g['nr']}** – {gen_helden(g['nr'])}"
        if g["seit"] and g["manuell"]:
            akt += T(f"\nseit {day_text(g['seit'])}", f"\nsince {day_text(g['seit'])}")
        e.add_field(name=T("🦸 Aktuelle Generation", "🦸 Current generation"), value=akt, inline=False)
        n = f"**Gen {g['naechste']}** – {gen_helden(g['naechste'])}\n"
        if g["am"]:
            ca = T("ca. ", "approx. ") if g["geschaetzt"] else ""
            n += f"{rest_text((g['am'] - heute()).days)} · {ca}{day_text(g['am'])} · {ts(mitternacht(g['am']), 'R')}"
        else:
            n += T("Datum noch unbekannt – ein Leiter kann es mit `/zeitplan generation naechste:` eintragen.",
                   "Date unknown yet – a leader can set it with `/zeitplan generation naechste:`.")
        if not g["manuell"]:
            n += T("\n_Richtwert – die echte Gen mit `/zeitplan generation` eintragen._",
                   "\n_Guide value – set the real gen with `/zeitplan generation`._")
        e.add_field(name=T("⏭️ Nächste Generation", "⏭️ Next generation"), value=n, inline=False)

    def _svs_feld(self, e: discord.Embed, row, od: date, kurz: bool = False) -> None:
        if server_tag(od) < SVS_AB_TAG - 7 and not row["svs_anchor"]:
            sd = od + timedelta(days=SVS_AB_TAG)
            e.add_field(name="⚔️ SvS", value=T(f"Das erste SvS kommt ungefähr ab **{day_text(sd)}**.",
                                               f"The first SvS comes around **{day_text(sd)}**."), inline=False)
            return
        termine, geschaetzt = svs_termine(row, od)
        k = termine[0]
        vorb = k - timedelta(days=5)
        z = []
        if vorb <= heute() <= k:
            z.append(T("🔥 **Die SvS-Woche läuft!**", "🔥 **SvS week is on!**"))
        z.append(T(f"Vorbereitung ab **Mo {day_text(vorb)}** – Kampftag **Sa {day_text(k)}** ({rest_text((k - heute()).days)})",
                   f"Preparation from **Mon {day_text(vorb)}** – battle day **Sat {day_text(k)}** ({rest_text((k - heute()).days)})"))
        if not kurz:
            z.append(T("Danach: ", "After that: ") + ", ".join(day_text(d) for d in termine[1:]))
        if geschaetzt:
            z.append(T("_Geschätzt – mit `/zeitplan einrichten svs_kampftag:` wird es genau._",
                       "_Estimated – set `/zeitplan einrichten svs_kampftag:` for exact dates._"))
        e.add_field(name="⚔️ SvS", value="\n".join(z), inline=False)

    def _info_embed(self, guild: discord.Guild) -> discord.Embed:
        row = info_row(guild.id)
        od = date.fromisoformat(row["open_date"])
        tag = server_tag(od)
        e = embed(f"❄️ {self._staatsname(guild.id)} · " + T(f"Tag {tag}", f"Day {tag}"),
                  T(f"Eröffnet am **{day_text(od)}** (UTC).", f"Opened on **{day_text(od)}** (UTC)."), COLOR)
        self._gen_felder(e, gen_stand(row, od))
        self._svs_feld(e, row, od)
        kommend = []
        for d, de, en in MEILENSTEINE:
            if d > tag:
                md = od + timedelta(days=d)
                kommend.append(f"• {T(de, en)} – {day_text(md)} ({tage_text((md - heute()).days)})")
            if len(kommend) >= 3:
                break
        if kommend:
            e.add_field(name=T("📅 Als Nächstes", "📅 Coming up"), value="\n".join(kommend), inline=False)
        return e

    def _status_embed(self, row) -> discord.Embed:
        od = date.fromisoformat(row["open_date"])
        e = embed(f"📌 {self._staatsname(row['guild_id'])} · " + T(f"Tag {server_tag(od)}", f"Day {server_tag(od)}"),
                  T("Aktualisiert sich automatisch.", "Updates automatically."), COLOR)
        self._gen_felder(e, gen_stand(row, od))
        self._svs_feld(e, row, od, kurz=True)
        e.timestamp = datetime.now(timezone.utc)
        return e

    # ---------------------------------------------------------------- liste
    @zeitplan_gruppe.command(name="liste", description="Kompletter Zeitplan mit Datum für unseren Staat")
    async def liste(self, interaction: discord.Interaction):
        if await self._nicht_eingerichtet(interaction):
            return
        await interaction.response.send_message(embeds=self._embeds(interaction.guild.id, lambda: self._liste_embed(interaction.guild.id)))

    def _liste_embed(self, gid: int) -> discord.Embed:
        row = info_row(gid)
        od = date.fromisoformat(row["open_date"])
        tag = server_tag(od)
        g = gen_stand(row, od)
        eintraege = [(d, T(de, en)) for d, de, en in MEILENSTEINE]
        zeilen = []
        for d, text in sorted(eintraege):
            zeilen.append(f"{'✅' if d <= tag else '⏳'} `{T('Tag', 'Day')} {d:>3}` {day_text(od + timedelta(days=d))} – {text}")
        zeilen.append("")
        zeilen.append(T(f"🦸 Aktuell **Gen {g['nr']}**", f"🦸 Currently **Gen {g['nr']}**"))
        am = g["am"]
        for i in range(3):
            if am is None:
                zeilen.append(f"⏳ Gen {g['naechste'] + i} – " + T("Datum unbekannt", "date unknown"))
                break
            zeilen.append(f"⏳ Gen {g['naechste'] + i} – {T('ca. ', 'approx. ') if (g['geschaetzt'] or i) else ''}{day_text(am)} – {gen_helden(g['naechste'] + i)}")
            am = am + timedelta(days=GEN_ABSTAND)
        return embed(f"📅 {self._staatsname(gid)} – " + T(f"Zeitplan (heute Tag {tag})", f"Timeline (today day {tag})"),
                     "\n".join(zeilen)[:4000])

    # ---------------------------------------------------------------- Hintergrund: Status + Ankündigungen
    @tasks.loop(minutes=15)
    async def schleife(self):
        for row in db.q("SELECT * FROM state_info WHERE open_date IS NOT NULL"):
            try:
                use_guild(row["guild_id"])
                await self._status_aktualisieren(row)
                if row["channel_id"]:
                    await self._ankuendigen_fuer(row)
            except Exception:
                log_.exception("Zeitplan fehlgeschlagen (Server %s)", row["guild_id"])

    @schleife.before_loop
    async def _warten(self):
        await self.bot.wait_until_ready()

    async def _status_aktualisieren(self, row) -> None:
        if row is None or not row["status_channel_id"] or not row["open_date"]:
            return
        kanal = self.bot.get_channel(row["status_channel_id"])
        if kanal is None:
            return
        e = self._embeds(row["guild_id"], lambda: self._status_embed(row))
        if row["status_message_id"]:
            try:
                msg = await kanal.fetch_message(row["status_message_id"])
                await msg.edit(embeds=e)
                return
            except discord.NotFound:
                pass
        msg = await kanal.send(embeds=e)
        setze(row["guild_id"], "status_message_id", msg.id)

    def _schon(self, gid: int, key: str) -> bool:
        if db.one("SELECT 1 FROM state_announced WHERE guild_id = ? AND key = ?", gid, key):
            return True
        db.run("INSERT INTO state_announced (guild_id, key, at) VALUES (?, ?, ?)", gid, key, db.now_iso())
        return False

    async def _ankuendigen_fuer(self, row) -> None:
        gid = row["guild_id"]
        kanal = self.bot.get_channel(row["channel_id"])
        if kanal is None:
            return
        od = date.fromisoformat(row["open_date"])
        tag = server_tag(od)
        h = heute()
        ping = f"<@&{row['role_id']}> " if row["role_id"] else ""
        meldungen = []
        g = gen_stand(row, od)
        if g["seit"] == h and g["nr"] > 1 and not self._schon(gid, f"gen{g['nr']}"):
            meldungen.append(T(f"🦸 **Gen {g['nr']} ist da**: {gen_helden(g['nr'])}!", f"🦸 **Gen {g['nr']} is here**: {gen_helden(g['nr'])}!"))
        if g["am"] and 0 < (g["am"] - h).days <= VORANKUENDIGUNG_TAGE and not self._schon(gid, f"vor{g['naechste']}"):
            n = (g["am"] - h).days
            meldungen.append(T(f"⏭️ In {'etwa ' if g['geschaetzt'] else ''}{n} Tagen kommt **Gen {g['naechste']}**: {gen_helden(g['naechste'])}. Ressourcen und Helden-Splitter sparen!",
                               f"⏭️ **Gen {g['naechste']}** arrives in {'about ' if g['geschaetzt'] else ''}{n} days: {gen_helden(g['naechste'])}. Save resources and hero shards!"))
        for d, de, en in MEILENSTEINE:
            if d == tag and not self._schon(gid, f"m{d}"):
                meldungen.append(T(f"📅 Heute (ungefähr): **{de}**", f"📅 Today (approx.): **{en}**"))
        if tag >= SVS_AB_TAG - 7 or row["svs_anchor"]:
            k = svs_termine(row, od, 1)[0][0]
            rest = (k - h).days
            if rest == 5 and not self._schon(gid, f"svsvor{k}"):
                meldungen.append(T(f"⚔️ **SvS-Vorbereitung startet heute!** Kampftag ist Samstag, {day_text(k)}. Speedups und Ressourcen für die Tagesaufgaben nutzen.",
                                   f"⚔️ **SvS preparation starts today!** Battle day is Saturday, {day_text(k)}. Use speedups and resources for the daily tasks."))
            if rest == 1 and not self._schon(gid, f"svsmorgen{k}"):
                meldungen.append(T("⚔️ **Morgen ist SvS-Kampftag!** Schilde bereit, Truppen heilen, Ressourcen schützen.",
                                   "⚔️ **SvS battle day is tomorrow!** Shields ready, heal troops, protect resources."))
            if rest == 0 and not self._schon(gid, f"svs{k}"):
                meldungen.append(T("🔥 **Heute ist SvS-Kampftag!** Alle online sein – viel Erfolg!",
                                   "🔥 **Today is SvS battle day!** Everybody be online – good luck!"))
        for m in meldungen:
            await kanal.send(ping + m, allowed_mentions=discord.AllowedMentions(roles=True))


async def setup(bot: commands.Bot):
    await bot.add_cog(Staat(bot))

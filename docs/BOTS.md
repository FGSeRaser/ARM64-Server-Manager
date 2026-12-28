# 🤖 Discord-Bots hosten

[🇬🇧 English](BOTS.en.md) · 🇩🇪 Deutsch

Mit dem **Bot-Image** läuft dein Discord-Bot rund um die Uhr auf einem alten Handy – ohne Termux, ohne Server-Miete.
Du bringst deinen Bot als **.zip** mit dieser Ordnerstruktur mit, die App erledigt den Rest
(Python-/Node-Pakete installieren, starten, nach Abstürzen neu starten, Backups).

## 📁 Ordnerstruktur

```
MeinBot/
├── bot.json          ← Pflicht: Name, Sprache, Startdatei
├── config.env        ← Token und Einstellungen (in der App bearbeitbar, Token verdeckt)
├── requirements.txt  ← Python-Pakete   (oder package.json bei Node)
├── bot.py            ← Startdatei      (oder index.js bei Node)
├── data/             ← ALLE Daten des Bots (Datenbank, JSON …) – wird gesichert und bei Updates behalten
├── tools/            ← eigene Hilfsskripte (optional)
└── logs/             ← legt die App an (bot.log)
```

### bot.json
```json
{
  "name": "Mein Bot",
  "id": "mein-bot",
  "language": "python",
  "main": "bot.py",
  "version": "1.0.0",
  "description": "Was der Bot macht – steht in der App unter dem Namen.",
  "author": "Dein Name"
}
```
| Feld | Pflicht | Bedeutung |
|---|---|---|
| `language` | ✅ | `python` oder `node` |
| `main` | – | Startdatei (Standard: `bot.py` bzw. `index.js`) |
| `name` | – | Anzeigename (Standard: Ordnername) |
| `id` | – | Ordnername im Image; gleiche `id` = Update statt neuer Bot |

### config.env
```
TOKEN=DEIN_TOKEN_HIER
PREFIX=!
```
- Jede Zeile `NAME=Wert` wird für den Bot zur **Umgebungsvariable** (`os.environ["TOKEN"]` bzw. `process.env.TOKEN`).
- Felder mit `TOKEN`, `SECRET`, `PASSWORD` oder `API_KEY` im Namen zeigt die App **verdeckt** an.
- Steht beim Token noch `DEIN_…`/`YOUR_…` oder nichts, startet der Bot nicht und die App zeigt „🔑 Noch kein Token“.
- **Niemals deinen echten Token in GitHub hochladen** – in die .zip gehört nur der Platzhalter.

### Regeln für deinen Code
1. **Token aus der Umgebung lesen**, nicht in den Code schreiben.
2. **Dauerhafte Daten nur nach `DATA_DIR`** (= `data/`) schreiben – nur dieser Ordner wird gesichert und bei Updates behalten.
3. Ausgaben mit `print`/`console.log` erscheinen live in der App-Konsole und in `logs/bot.log`.
4. Diese Umgebungsvariablen gibt es immer: `DATA_DIR`, `BOT_ID`, `BOT_NAME`, `APP_LANG` (`de`/`en`).

## ▶️ In der App
1. Bot-Image installieren: **Image hinzufügen → 🤖 Discord-Bots** (Schnellwahl) → **Installieren**.
2. **Eigener Bot (.zip)** → deine .zip wählen – oder **Fertige Bots** → aus dem Katalog laden.
3. **Token** antippen → Token eintragen → speichern.
4. **Starten**. Beim ersten Start werden die Pakete installiert (ein paar Minuten).
5. Im ⋮-Menü: **Beim App-Start automatisch starten** und **Bot löschen**.

**Update:** dieselbe .zip (gleiche `id`) einfach nochmal hochladen – `data/`, `config.env`, `.venv` und `node_modules` bleiben.
**Backup:** sichert `data/`, `bot.json` und `config.env` in einen Ordner deiner Wahl.
Mehrere Bots laufen gleichzeitig; nach einem Absturz startet der Bot automatisch neu (mit wachsender Pause, nach 10 Abstürzen in Folge gibt er auf).

## 🔑 Bot-Token besorgen
1. [Discord Developer Portal](https://discord.com/developers/applications) öffnen → **New Application**.
2. **Bot → Reset Token** → Token kopieren.
3. Die **Privileged Gateway Intents** einschalten, die dein Bot braucht (meistens *Server Members* und *Message Content*).
4. Bot einladen: **OAuth2 → URL Generator** → Scopes `bot` + `applications.commands` → Rechte wählen → Link öffnen.

## 🧭 Fertige Bots
- [`bots/serverpilot`](../bots/serverpilot) – **ServerPilot**: Logs, Server-Status, Backup & Klonen, Willkommen, Level, Moderation, AutoMod, Rollen-Knöpfe, Tickets, Giveaways, Temp-Voice
- [`bots/wos-state-bot`](../bots/wos-state-bot) – **WOS State Bot (English)** für Whiteout Survival

## 🧪 Vorlagen
- [`bots/beispiel-python`](../bots/beispiel-python) – discord.py, `/ping` mit Zähler in `data/`
- [`bots/beispiel-node`](../bots/beispiel-node) – discord.js, gleiches Beispiel

Ordner kopieren, umbenennen, `bot.json` anpassen, loslegen. Zum Hochladen den **Ordner** zippen (die .zip darf den Ordner enthalten oder direkt die Dateien).

## 🛒 Eigene Bots im Katalog
Jeder Ordner in [`bots/`](../bots) wird beim Release automatisch als `<ordner>.zip` angehängt und über
[`bots/catalog.json`](../bots/catalog.json) in der App unter **Fertige Bots** angezeigt.

## 🛠️ Bot-Image bauen (Termux)
```
proot-distro install --name bots ubuntu
bash tools/make-image.sh bots bots
```
Installiert Python 3 (mit venv/pip) und Node.js LTS samt npm im Ubuntu, kopiert `Bot-Run`, `Bot-Add`, `Bot-Backup`, `Bot-Info`
aus `image-template/bots/` nach `/usr/local/bin` und packt `bots-full.tar.gz` (~108 MB). Node.js kommt als offizielles Paket von nodejs.org (schlanker als apt), ohne Compiler und Doku; identische Dateien werden beim Packen zusammengelegt.

---

Von **[FGSeRaser](https://github.com/FGSeRaser)** · Teil des [ARM64 Server Manager](https://github.com/FGSeRaser/ARM64-Server-Manager)

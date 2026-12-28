# 🤖 Hosting Discord bots

🇬🇧 English · [🇩🇪 Deutsch](BOTS.md)

With the **bot image**, your Discord bot runs 24/7 on an old phone – no Termux, no paid hosting.
You bring your bot as a **.zip** using the folder layout below, and the app does the rest:
it installs the Python/Node packages, starts the bot, restarts it after crashes and makes backups.

## 📁 Folder layout

```
MyBot/
├── bot.json          ← required: name, language, start file
├── config.env        ← token and settings (editable in the app, token is masked)
├── requirements.txt  ← Python packages   (or package.json for Node)
├── bot.py            ← start file        (or index.js for Node)
├── data/             ← ALL of the bot's data (database, JSON …) – backed up and kept on updates
├── tools/            ← your own helper scripts (optional)
└── logs/             ← created by the app (bot.log)
```

### bot.json
```json
{
  "name": "My Bot",
  "id": "my-bot",
  "language": "python",
  "main": "bot.py",
  "version": "1.0.0",
  "description": "What the bot does – shown in the app below the name.",
  "author": "Your name"
}
```
| Field | Required | Meaning |
|---|---|---|
| `language` | ✅ | `python` or `node` |
| `main` | – | Start file (default: `bot.py` or `index.js`) |
| `name` | – | Display name (default: folder name) |
| `id` | – | Folder name inside the image; same `id` = update instead of a new bot |

### config.env
```
TOKEN=YOUR_TOKEN_HERE
PREFIX=!
```
- Every line `NAME=value` becomes an **environment variable** for your bot (`os.environ["TOKEN"]` or `process.env.TOKEN`).
- Fields with `TOKEN`, `SECRET`, `PASSWORD` or `API_KEY` in their name are **masked** in the app.
- If the token is still `YOUR_…`/`DEIN_…` or empty, the bot won't start and the app shows "🔑 No token yet".
- **Never upload your real token to GitHub** – the .zip should only contain the placeholder.

### Rules for your code
1. **Read the token from the environment**, don't write it into your code.
2. **Write persistent data only to `DATA_DIR`** (= `data/`) – only this folder is backed up and kept on updates.
3. Output from `print`/`console.log` shows up live in the app console and in `logs/bot.log`.
4. These environment variables are always set: `DATA_DIR`, `BOT_ID`, `BOT_NAME`, `APP_LANG` (`de`/`en`).

## ▶️ In the app
1. Install the bot image: **Add image → 🤖 Discord bots** (quick pick) → **Install**.
2. **Own bot (.zip)** → choose your .zip – or **Ready bots** → install one from the catalog.
3. Tap **Token** → paste your token → save.
4. Tap **Start**. On the first start the packages are installed (takes a few minutes).
5. In the ⋮ menu: **Start automatically with the app** and **Delete bot**.

**Update:** just upload the same .zip again (same `id`) – `data/`, `config.env`, `.venv` and `node_modules` are kept.
**Backup:** saves `data/`, `bot.json` and `config.env` to a folder of your choice.
Several bots can run at the same time. After a crash the bot restarts automatically (with a growing pause; after 10 crashes in a row it gives up).

## 🔑 Getting a bot token
1. Open the [Discord Developer Portal](https://discord.com/developers/applications) → **New Application**.
2. **Bot → Reset Token** → copy the token.
3. Enable the **Privileged Gateway Intents** your bot needs (most bots: *Server Members* and *Message Content*).
4. Invite the bot: **OAuth2 → URL Generator** → scopes `bot` + `applications.commands` → choose permissions → open the link.

## 🧭 Ready-made bots
- [`bots/serverpilot`](../bots/serverpilot) – **ServerPilot**: logs, live server status, backup & clone, welcome cards, levels, moderation, AutoMod, role buttons, tickets, giveaways, temp voice
- [`bots/wos-state-bot`](../bots/wos-state-bot) – **WOS State Bot (English)** for Whiteout Survival

## 🧪 Templates
- [`bots/beispiel-python`](../bots/beispiel-python) – discord.py, `/ping` with a counter in `data/`
- [`bots/beispiel-node`](../bots/beispiel-node) – discord.js, same example

Copy a folder, rename it, edit `bot.json`, start coding. To upload, zip the **folder** (the .zip may contain the folder or the files directly).

## 🛒 Getting your bot into the catalog
Every folder in [`bots/`](../bots) is automatically attached to the release as `<folder>.zip` and listed in the app under
**Ready bots** via [`bots/catalog.json`](../bots/catalog.json). Pull requests with new bots are welcome!

## 🛠️ Building the bot image (Termux)
```
proot-distro install --name bots ubuntu
bash tools/make-image.sh bots bots
```
Installs Python 3 (with venv/pip) and Node.js LTS including npm in Ubuntu, copies `Bot-Run`, `Bot-Add`, `Bot-Backup`, `Bot-Info`
from `image-template/bots/` to `/usr/local/bin` and packs `bots-full.tar.gz` (~108 MB).
Node.js comes as the official package from nodejs.org (leaner than apt), without compilers and docs; identical files are merged while packing.

---

Made by **[FGSeRaser](https://github.com/FGSeRaser)** · part of the [ARM64 Server Manager](https://github.com/FGSeRaser/ARM64-Server-Manager)

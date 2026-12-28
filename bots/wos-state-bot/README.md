# ❄️ WOS State Bot

🇬🇧 **English Edition** – every command, panel and automatic message is in English.

**Discord bot for Whiteout Survival – for your state and your alliance.**
It redeems gift codes for everyone automatically and keeps a member list. Events run by themselves: reminder with a poll, start ping, "it's over" message, and the bear trap screenshot is read automatically. It also tracks power and state rankings and minister slots, with charts and screenshot text recognition.

It runs 24/7 on an **old Android phone** with the **[ARM64 Server Manager](https://github.com/FGSeRaser/ARM64-Server-Manager)** – no PC, no Termux, no paid hosting.

## 🚀 Quick start (ARM64 Server Manager)
1. In the app: **Add image → 🤖 Discord bots → Install**.
2. **Ready bots → WOS State Bot** (or upload this folder as .zip with **Own bot (.zip)**).
3. Tap **Token**, paste your bot token ([Developer Portal](https://discord.com/developers/applications) → Bot → Reset Token; also enable **Message Content Intent**).
4. Tap **Start** – packages install on first start. In Discord run **`/setup server`** and the bot builds channels, roles and panels for you.

All data lives in `data/` (database, backups, log) – the app backs it up and keeps it on updates.

> Made by **[FGSeRaser](https://github.com/FGSeRaser)** · Unofficial fan project, not affiliated with Century Games.

---

## ✨ Features

| Area | What the bot does |
|---|---|
| 🖱️ **Click panels** | A **registration channel** with buttons: register (player ID + name), then just click your furnace level (with icons), done. New members get the member role automatically. A **leader control panel**: codes, events, polls, members, rankings, backup, all with buttons. |
| 📚 **Guides** | Bear trap line-ups (gen 1–12), Crazy Joe, Foundry, Canyon Clash, Labyrinth, SvS points, F2P guide – in their own channels, via a panel button and linked in the event reminders. Upload your own versions with `/guide upload`. |
| 🤝 **Friends & community** | Guests click "I'm a friend/guest" and see chat and guides, but not the alliance area. |
| 🏳️ **Other alliances** | State server: `/alliances add tags:BBQ, HOT, ARD` creates a role and a private diplomacy channel per alliance (that alliance + your leaders). Guests pick their alliance with **🏳️ Other alliance**. |
| 📅 **Event calendar** | A channel that always shows what starts when for the next 14 days (e.g. Snow clearing 3 days → SvS → Foundry), updated by itself. |
| 🌐 **Translation** | In chosen channels every message gets 🇩🇪 German and 🇬🇧 English below it (Spanish, French … too) via DeepL. Plus right-click → Apps → **Translate**: a private translation into your own Discord language. |
| 🖼️ **Hero pictures** | `/emojis import` copies your real hero emojis from another server (e.g. your alliance server) into the bot. They then work on every server. |
| 🍌 **BNN fun** | `/bnn target:@someone` throws bananas with random (slightly cheeky) lines, `/bananas` shows the ranking. |
| 🎁 **Gift codes** | Post a code in the code channel and it is redeemed **for every member**. Live progress, status per player, expired codes are detected. New members automatically get the active codes too. |
| 👥 **Members** | Self-registration with `/register`, furnace level (incl. FC), rank R1–R5, power, Discord link, history (name, furnace, power), bulk import, former members |
| ⏰ **Events** | Run **by themselves**: reminders (e.g. 30/10/0 min before) with a built-in "who is going?" poll, a start ping and an "over" message. They repeat daily, every 2 days, weekly and more. Presets for Bear Trap, Foundry, Canyon Clash, Crazy Joe, SvS and the daily reset. |
| 🐻 **Bear trap** | After the trap a leader just posts the damage ranking screenshot in the channel and it is **read automatically**, no command needed. Shows who said "going" but did no damage. Ranking, statistics with chart, history per player. |
| ✅ **Attendance** | Automatic poll with every event (going / not going / maybe), closes at the end. Participant lists from screenshots, report with a rate per member. |
| 💪 **Power** | Alliance power ranking from screenshots, ranking with growth, history chart (alliance or player) |
| 🏰 **State** | State alliance ranking from screenshots, ranks ▲▼ and power growth, own alliance highlighted |
| 🏛️ **SvS ministers** | Apply with a button (position, day, wish time, speed-ups), leaders assign with one click or plan the whole day automatically, live plan in the channel, reminder 5 min before, optionally straight into a **Google Sheet** |
| 📦 **Server move** | New Discord server? `/setup move` takes over everything from the old one: members, history, codes, events, stats, alliances |
| 🌍 **Languages** | German + English. Every command exists in both languages, and answers come in each person's Discord language. |
| 🛟 **Safety** | Automatic daily backup, `/backup` as a file, `/restore` |

### 🌍 How the languages work

- **Command names** follow the Discord language of each person. With Discord in English you see `/bear`, `/member`, `/attendance`. With Discord in German you see `/baer`, `/mitglied`, `/teilnahme`. **It is the same command**, so both groups can use the bot side by side.
- **Answers** to a command come in the language of the person who used it.
- **Automatic messages** that everyone sees use the **server language** from `/setup language`: German, English or **both** (e.g. `Dabei / Going`). These are reminders, polls, gift code progress and the log.
- **Times:** you always type **game time (UTC)**, the time the game itself shows. Every message shows the game time plus the time in the reader's own time zone, which Discord converts automatically. Nobody has to set or convert anything.

### Honest note: what works and what doesn't

Whiteout Survival has **no official interface** for alliance power, rallies or rankings. That's why:
- **Automatic:** only redeeming gift codes, through the official gift code website.
- **From screenshots:** power, bear damage, state ranking and participants. The bot reads the numbers with text recognition (Tesseract) and **always shows a preview before saving**. You can check and correct it there.
- **With buttons:** polls and minister slots.
- Looking up a player by ID (name/furnace) was switched off by the game in 2026. That's why everyone enters their name and furnace themselves with `/register`.
- No reading game traffic, no in-game bots, nothing that breaks Century Games' rules.

---

## 🚀 Setup

### 1. Create the bot at Discord

1. Go to <https://discord.com/developers/applications>, click **New Application** and give it a name (e.g. `WOS State Bot`).
2. On the left click **Bot**, then **Reset Token** and copy the token. It goes into `config.json` in a moment. **Never share it!**
3. On the same page under *Privileged Gateway Intents*, switch on **MESSAGE CONTENT INTENT** (needed for the code channel) and save.
4. On the left go to **OAuth2 → URL Generator**:
   - Scopes: `bot` and `applications.commands`
   - Bot permissions: *View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Add Reactions, Manage Roles* (for the member role), *Mention Everyone* (only for role pings)
5. Open the generated link and invite the bot to your server.

### 2. Install it on the phone (Termux, recommended)

This setup is meant for a Galaxy S8+ (Android 9). Install Termux **from F-Droid**, not from the Play Store (that version is outdated).

```bash
# In Termux:
pkg install -y git
git clone https://github.com/FGSeRaser/WOS-State-Bot
cd WOS-State-Bot
bash install_termux.sh
nano config.json        # paste the token at "token", save: Ctrl+O, Enter, Ctrl+X
./start.sh
```

When it runs, you see `WOS State Bot 1.0.0 online als …`.

**To keep it running 24/7:**
- Install **Termux:Boot** (F-Droid) and open it once. After that the bot starts by itself after every phone restart (`install_termux.sh` creates the script for this).
- Android settings → Apps → Termux → Battery → **Not optimised**.
  On Samsung also: Device care → Battery → *Never sleeping apps* → add Termux.
- Leave the phone on the charger and keep Wi-Fi on during sleep. Samsung tip: *Battery → Protect battery* limits charging to 85 %.
- `start.sh` keeps the phone awake (`termux-wake-lock`) and restarts the bot automatically after errors.

**Update:** `cd WOS-State-Bot && git pull && ./start.sh`

### 2b. Alternative: on a small VPS

Plenty: **1 vCPU, 1 GB RAM, about 5 GB disk, Debian 12 or Ubuntu 24.04, with IPv4**. Upload the ZIP to the server (e.g. with WinSCP), then over SSH:

```bash
sudo apt install -y unzip
unzip WOS-State-Bot.zip && cd WOS-State-Bot
sudo bash install_vps.sh
sudo nano /opt/wos-state-bot/config.json     # paste the token
sudo systemctl start wos-bot
sudo journalctl -u wos-bot -f               # watch the log (Ctrl+C only stops watching)
```

The bot then runs as a service around the clock and restarts by itself after a crash or server reboot. Update: unzip the new ZIP and run `sudo bash install_vps.sh` again, data and config.json are kept.

### 3. Test on a PC (optional)

Install Python 3.10+ and [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki), then run `start_windows.bat`. On Windows, put the full path in `config.json` at `tesseract_cmd`, e.g. `C:\\Program Files\\Tesseract-OCR\\tesseract.exe`.

### 4. Set it up in Discord

**Easiest – everything with one command:**

```
/setup server state:1234 alliance_tag:FGS alliance_name:Frost Guardians language:Deutsch + English (both)
```

The bot creates the roles **Leitung** (leaders), **Mitglied** (member) and **Freunde** (friends) – English names if the server language is English – plus the categories *Start* (#👋-registration), *Community* (#📅-event-calendar, #💬-general, #🌍-english, #🎮-offtopic), *Guides* (one channel per guide), *Alliance* (#⏰-events, #🎁-codes, #💬-alliance-chat, #📸-screenshots), *Diplomacy* (one channel per other alliance) and *Leadership* (#🛠️-controls, #📜-bot-log). Channels and categories always get English names; old German names from earlier versions are renamed automatically. It sets every permission, fills in the settings and posts both panels. New people only see #👋-registration, after registering they see everything else. Running it again is fine, it only adds what is missing. The bot needs "Manage Roles" and "Manage Channels" (or Administrator).

**Or step by step by hand:**

```
/setup basics state:1234 alliance_tag:FGS alliance_name:Frost Guardians
/setup language language:Deutsch + English (both)
/setup channel type:Gift codes channel:#codes
/setup channel type:Event reminders channel:#events
/setup channel type:Log channel:#bot-log
/setup leaderrole role:@R4
/setup eventrole role:@Alliance
/event preset event:Bear Trap 1 start:20:30
```

`start` is game time (UTC). From then on the bear trap runs by itself every 2 days.

### 5. Click panels (recommended)

```
/setup memberrole role:@Member
/setup panel type:Registration & members channel:#registration
/setup panel type:Leader controls channel:#leader-controls
```

Tip: let `@everyone` only see `#registration` and give the `@Member` role access to all other channels. New people then register with two clicks and automatically see everything. In the role list, the bot's role must be **above** the member role.

**Real hero pictures:** invite the bot to the server that has your hero emojis too, then run `/emojis import server:<that server>` there or on your new server. The pictures land in `data/icons/` and replace the bot's placeholder badges.

**Icons:** the bot uploads its own icons for furnace levels (25–30, FC1–FC10) and ranks (R1–R5) as its own emojis at start. They use none of your server's emoji slots. Want different pictures? Replace the PNG in `assets/icons/` (same name, square, max 256 KB) and restart, the bot uploads it again.

![Icons](docs/icons.png)

Then every member registers with `/register player_id:… name:… furnace:…`. Leaders can add many at once with `/member import`.

---

## 🏛️ SvS ministers & Google Sheet

**#🏛️-svs-minister** holds one message with the **live plan for the next 7 days** and three buttons: 🏛️ **Apply** (position, day, name, ID, alliance, wish time like `14-18` or `any`, speed-ups in days), 👤 **My slots** (with your local time, withdraw) and 📋 **Day plan**.
Every application goes to **#🗳️-minister-review** (leaders only): **✅ Assign automatically**, **🕒 Pick time** or **❌ Decline** – or plan a whole day with `/minister autoplan day:tomorrow` (most speed-ups get their wish time first). Players are mentioned when assigned and **reminded 5 minutes before** their slot.

**Google Sheet** (optional): paste [`docs/minister_sheet.gs`](docs/minister_sheet.gs) into *Extensions → Apps Script*, deploy as *Web app* (execute as **me**, access **anyone**), then `/minister sheet url:…/exec`. The bot writes straight into the SvS layout (👑 MONDAY - CONSTRUCTION · TUESDAY - RESEARCH · THURSDAY - TROOPS with NAME · ID · UTC · HK&TW TIME · DAYS) for the current week, plus a "Bot – Bewerbungen" tab with all applications. Positions are bound to their day (construction → Monday, research → Tuesday, troops → Thursday): `/minister positions list:Construction,Research,Troops minutes:30`.

## 📦 New server? Take everything with you

The data lives with the bot, not with Discord: invite the bot to the new server, run `/setup move`, pick the old server, **📦 Start move**. Settings, members, history, codes, events, stats, ministers and alliances are taken over, channels/roles/panels are rebuilt, a backup is made first. Old members just press **📝 Register** and get their role back.

## 📖 Commands

English name / German name. Both work, and Discord shows the one that matches your language.

| Command | Who | What it does |
|---|---|---|
| `/help` · `/hilfe` | everyone | Overview of all commands |
| `/register` · `/registrieren`, `/me` · `/ich` | everyone | Register yourself / your own profile |
| `/member add · import · list · info · edit · remove` | leaders | Manage the member list |
| `/code redeem · list · status · auto` | leaders | Gift codes (or just post the code in the code channel) |
| `/event new · preset · list · move · pause · delete` | leaders | Events that run by themselves |
| `/gametime` · `/spielzeit` | everyone | Game time (UTC) and next reset |
| `/bear import · enter · last · stats · player · delete` | leaders/everyone | Bear trap |
| `/attendance poll · import · report` | leaders/everyone | Attendance |
| `/alliance` · `/allianz` | everyone | Alliance overview |
| `/power import · set · ranking · history` | leaders/everyone | Member power |
| `/state import · ranking` | leaders/everyone | Alliance ranking in the state |
| `/minister book · plan · release · clear · positions` | everyone/leaders | Minister times (UTC) |
| `/minister autoplan · applications · panel · sheet` | leaders | Plan a day automatically, application list, post plan, connect Google Sheet |
| `/setup move` | server admin | Take over everything from the old (deleted) server |
| `/guide show · post · upload · file · original` | everyone/leaders | Show, post, upload your own guide version |
| `/event calendar` | everyone | What starts when (next 14 days) |
| `/alliances add · list · remove` | leaders | Other alliances: role + diplomacy channel |
| `/translation channel · list`, right-click → **Translate** | leaders/everyone | Automatic DE/EN translation |
| `/emojis import · list` | leaders | Take over hero pictures from another server |
| `/bnn`, `/bananas` | everyone | 🍌 |
| `/setup panel`, `/setup memberrole` | leaders | Post click panels, role after registration |
| `/backup`, `/restore`, `/info` | leaders/admin | Backup and info |

**Leaders** are server admins, users with "Manage Server" and the role from `/setup leaderrole`.

📘 Full explanation of every feature: see the manual (**Handbuch / Manual**) that comes with the bot.

### 📸 Tips for good screenshots
- Take screenshots straight on the phone. Don't photograph the screen and don't crop.
- Show only the list. You can send up to 3 or 5 images at once, and the bot removes duplicates.
- In the preview, names marked **✓** were matched to a member. For **?**, fix the name with ✏️.

---

## ⚙️ config.json

| Key | Default | Meaning |
|---|---|---|
| `token` | – | Bot token (or the environment variable `WOS_BOT_TOKEN`) |
| `tesseract_cmd` | `tesseract` | Path to Tesseract |
| `ocr_languages` | `eng` | Text recognition languages, e.g. `eng+deu` |
| `gift_delay_seconds` | `2.0` | Pause between two redemptions (not too small, or the website blocks for a short time) |
| `backup_keep_days` | `14` | How long backups are kept |
| `deepl_key` | – | Free DeepL API key for translation (deepl.com/pro-api → "DeepL API Free", 500,000 characters/month) |

All data is in `data/bot.db` (SQLite), backups in `data/backups/`, the log in `data/bot.log`.

---

## ❤️ Credits

Made by **FGSeRaser** – <https://github.com/FGSeRaser>
Whiteout Survival is a trademark of Century Games. This project is an unofficial fan tool.

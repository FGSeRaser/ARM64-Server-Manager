<div align="center">

# 🧭 ServerPilot

**Der kostenlose All-in-One-Management-Bot für Discord – läuft 24/7 auf deinem alten Handy.**
Alles, was MEE6, ProBot und FlaviBot können: Logs, Live-Status, Server-Backup & Klonen, Willkommens-Karten, Level, Moderation, AutoMod, Rollen-Knöpfe, Tickets, Giveaways und Temp-Voice.

Von **[FGSeRaser](https://github.com/FGSeRaser)** · für den **[ARM64 Server Manager](https://github.com/FGSeRaser/ARM64-Server-Manager)**

</div>

---

## ✨ Funktionen

| | Funktion | Befehle |
|---|---|---|
| 📜 | **Logs wie ProBot** – eigener Admin-Bereich mit Kanälen für gelöschte/bearbeitete Nachrichten, Sprachkanal-Wechsel, Kanal- und Rollen-Änderungen, Beitritte/Austritte/Bans, Moderation und benutzte Befehle | `/setup logs` · `/setup logchannel` |
| 📊 | **Server-Status** – Live-Statistik (Mitglieder, Sprachchat, Boosts, Ping, Uptime, RAM/Temperatur des Handys), alle 5 Minuten aktualisiert | automatisch nach `/setup logs` |
| 💾 | **Backup & Klonen wie Xenon** – Rollen, Kategorien, Kanäle, Rechte, Einstellungen, Server-Icon und auf Wunsch die letzten Nachrichten speichern und auf **diesem oder einem anderen Server** wieder einspielen. Täglich automatisch, Export/Import als Datei | `/backup create` `load` `list` `info` `export` `import` `delete` `auto` |
| 👋 | **Willkommen** – schöne Bild-Karte mit Avatar, eigener Text mit `{user}` `{name}` `{server}` `{count}`, Abschieds-Nachricht, Autorollen | `/welcome set` `test` `off` · `/autorole add` `remove` |
| ⭐ | **Level wie MEE6** – XP pro Nachricht, Rang-Karte als Bild, Bestenliste, Level-Rollen, Kanäle ohne XP | `/rank` `/leaderboard` `/levels role` `channel` `noxp` `toggle` `setxp` |
| 🔨 | **Moderation** – Ban, Kick, Timeout, Verwarnungen (3 = 1 h Timeout, 5 = 1 Tag), Purge, Slowmode, Lock, Userinfo – alles im Mod-Log | `/ban` `/kick` `/timeout` `/warn` `/warnings` `/purge` `/lock` … |
| 🛡️ | **AutoMod** – Einladungen, Links, Spam (5 Min. Timeout), CAPS, verbotene Wörter, Rollen ausnehmen | `/automod set` `word` `ignore` |
| 🎭 | **Rollen-Knöpfe** – Rolle per Klick holen/abgeben | `/rolepanel create` `add` |
| 🎫 | **Tickets wie FlaviBot** – Knopf öffnet privaten Kanal, Schließen speichert den Verlauf ins Log | `/ticket panel` `add` |
| 🎁 | **Giveaways** – Knopf zum Mitmachen, automatische Auslosung, Reroll | `/giveaway start` `end` `reroll` |
| 🔊 | **Temp-Voice** – „➕ Kanal erstellen“ betreten = eigener Sprachkanal, leer = weg | `/tempvoice` |
| 🌍 | Deutsch & Englisch (automatisch nach Serversprache) | `/setup language` |

## 🚀 In 2 Minuten startklar (ARM64 Server Manager)
1. App: **Image hinzufügen → 🤖 Discord-Bots → Installieren**.
2. **Fertige Bots → ServerPilot** installieren.
3. [Discord Developer Portal](https://discord.com/developers/applications) → **New Application → Bot → Reset Token**.
   Dort **Server Members Intent** und **Message Content Intent** einschalten.
4. Bot einladen: *OAuth2 → URL Generator* → `bot` + `applications.commands`, Recht **Administrator** (für Backup/Klonen nötig).
5. In der App **Token** antippen, Token einfügen, **Starten**.
6. In Discord: **`/setup logs`** – fertig, der Admin-Bereich steht.

## 📁 Daten
Alles liegt in `data/` (`serverpilot.db`, `backups/`, Log). Die App sichert den Ordner und behält ihn bei Updates.

## ❓ Warum kein Musik-Bot?
Musik von YouTube & Co. verstößt gegen deren Nutzungsbedingungen – deshalb ist das bewusst nicht eingebaut.

---
🇬🇧 **English:** Free all-in-one management bot (logs, live status, server backup & clone, welcome cards, levels, moderation, AutoMod, role buttons, tickets, giveaways, temp voice). Install it from **Ready bots** in the ARM64 Server Manager, enable *Server Members* and *Message Content* intents, paste the token, start, run `/setup logs`. Language follows your server (or `/setup language`).

<div align="center">Made with ❤️ by <a href="https://github.com/FGSeRaser">FGSeRaser</a></div>

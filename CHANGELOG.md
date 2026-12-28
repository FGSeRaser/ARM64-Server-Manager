# Changelog

## v1.3.1
- Catalog bots: ServerPilot (management bot: logs, status, backup & clone, welcome, levels, moderation, AutoMod, role buttons, tickets, giveaways, temp voice) and WOS State Bot English edition.

## v1.3.0
- Discord bot hosting: bot image (Python + Node.js LTS), bring-your-own-bot .zip with fixed folder layout (docs/BOTS.md), in-app bot catalog, masked token entry, auto package install, crash restart, autostart, backup, update by re-upload.
- Quick pick of the ready images when adding an image.
- make-image.sh: proot-distro 5.x, profile `bots`, dedupe identical files (618 MB → 108 MB).

## v1.2.0
- One-tap setup wizard (download, EULA, first start, Bedrock/Geyser) with a checklist; Start is enabled once the server is ready.
- In-app auto update: checks GitHub releases on start, shows patch notes, downloads and installs the APK.
- New server card: big Start/Stop + Console, explained tiles for update/settings/RAM/backup/restore; "Reinstall image" moved to the ⋮ menu with confirmation.
- Backup to a folder of your choice (remembered); secret fields (token/password) masked in the editor.
- APK built and released by GitHub Actions (tag `v*`), signature checked against the published app.

## v1.1.0
- New *Restore backup* button: restores the world (optionally settings) from a backup .tar.gz into an installed image; old world is moved to before_restore_<time>. Works with existing images.

## Paper image
- New image `paper-full.tar.gz`: Paper + Geyser + Floodgate (Java and Bedrock together), Java 25, NetherNet setup button.

## v1.0.0
- First release: Flutter app with image install (local file or GitHub URL), start/stop, interactive console, foreground service for 24/7 operation, DE/EN UI.
- Image format: Ubuntu rootfs + proot + box64 + start scripts + `actions.json` buttons.
- Minecraft Bedrock image without Mojang's server: *Download / Update server* asks for the minecraft.net link.
- *Backup* exports to Download/ARM64-Server-Manager; *Settings* edits server.properties in-app.

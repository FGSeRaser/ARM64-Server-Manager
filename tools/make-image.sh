#!/data/data/com.termux/files/usr/bin/bash
# Baut aus deinem laufenden Termux-Ubuntu ein KOMPLETTES Image für den
# ARM64 Server Manager (Ubuntu + box64 + Bedrock + proot + Start-Skripte).
#
# Aufruf in Termux:   bash make-image.sh [distro-name] [profil]
#   profil: bedrock (Standard), paper (Java + Bedrock über Geyser) oder bots (Discord-Bots, Python + Node)
# Ergebnis:           ~/storage/downloads/<profil>-full.tar.gz
set -e

DISTRO="${1:-ubuntu}"
PROFILE="${2:-bedrock}"
# proot-distro 5.x: containers/<name>/rootfs – ältere Versionen: installed-rootfs/<name>
PD="$PREFIX/var/lib/proot-distro"
if [ -d "$PD/containers/$DISTRO/rootfs" ]; then
  ROOTFS="$PD/containers/$DISTRO/rootfs"
else
  ROOTFS="$PD/installed-rootfs/$DISTRO"
fi
[ -d "$ROOTFS" ] || {
  echo "Rootfs nicht gefunden: $ROOTFS"
  echo "Installierte Container:"; proot-distro list 2>/dev/null | head -n 40
  echo "Tipp: proot-distro install --name $DISTRO ubuntu"
  exit 1
}
RNAME="$(basename "$ROOTFS")"
case "$PROFILE" in
  bedrock)
    PKGS="wget unzip ca-certificates"; CHECK='command -v wget >/dev/null && command -v unzip >/dev/null'
    START_CMD=/usr/local/bin/Minecraft; UPDATE_CMD=/usr/local/bin/Minecraft-Update; BACKUP_CMD=/usr/local/bin/Minecraft-Backup
    SERVER_DIR_NAME=minecraft-server ;;
  paper)
    PKGS="openjdk-25-jre-headless curl jq ca-certificates"; CHECK='command -v java >/dev/null && command -v curl >/dev/null && command -v jq >/dev/null'
    START_CMD=/usr/local/bin/Paper-Run; UPDATE_CMD=/usr/local/bin/Paper-Update; BACKUP_CMD=/usr/local/bin/Paper-Backup
    SERVER_DIR_NAME=paper-server ;;
  bots)
    PKGS="python3 python3-venv + Node.js LTS (nodejs.org)"
    CHECK='command -v python3 >/dev/null && python3 -c "import venv,ensurepip" 2>/dev/null && node --version >/dev/null 2>&1 && npm --version >/dev/null 2>&1'
    START_CMD=/usr/local/bin/Bot-Info; UPDATE_CMD=/usr/local/bin/Bot-Add; BACKUP_CMD=/usr/local/bin/Bot-Backup
    SERVER_DIR_NAME=bots
    # Bot-Skripte aus dem Repo-Ordner image-template/bots ins Ubuntu legen (falls daneben vorhanden)
    SRC="$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)/image-template/bots"
    if [ -d "$SRC" ]; then
      mkdir -p "$ROOTFS/usr/local/bin"
      for f in Bot-Run Bot-Add Bot-Backup Bot-Info install-runtime.sh; do
        cp "$SRC/$f" "$ROOTFS/usr/local/bin/$f" && chmod 755 "$ROOTFS/usr/local/bin/$f" || { echo "Kopieren fehlgeschlagen: $f"; exit 1; }
      done
      echo "Bot-Skripte nach /usr/local/bin kopiert."
    fi ;;
  *) echo "Unbekanntes Profil: $PROFILE (bedrock, paper oder bots)"; exit 1 ;;
esac
OUT="$HOME/image-build"
if [ -d "$HOME/storage/downloads" ]; then
  RESULT="$HOME/storage/downloads/$PROFILE-full.tar.gz"
else
  RESULT="$HOME/$PROFILE-full.tar.gz"
  echo "Hinweis: ~/storage/downloads fehlt (einmal 'termux-setup-storage' ausführen)."
  echo "Das Image landet vorerst in ~"
fi

[ -x "$PREFIX/bin/proot" ] || { echo "proot fehlt (pkg install proot)"; exit 1; }
[ -f "$PREFIX/lib/libtalloc.so.2" ] || { echo "libtalloc.so.2 fehlt (pkg install libtalloc)"; exit 1; }
[ -f "$PREFIX/libexec/proot/loader" ] || { echo "proot-loader fehlt"; exit 1; }

echo "[0/4] Prüfe/installiere: $PKGS ..."
if [ "$PROFILE" = "bots" ]; then
  proot-distro login "$DISTRO" -- bash -c "($CHECK) || bash /usr/local/bin/install-runtime.sh" || { echo "Installation fehlgeschlagen"; exit 1; }
  rm -f "$ROOTFS/usr/local/bin/install-runtime.sh"
else
  proot-distro login "$DISTRO" -- bash -c "($CHECK) && [ -d /etc/ssl/certs ] || (apt-get update && DEBIAN_FRONTEND=noninteractive TZ=Etc/UTC apt-get install -y $PKGS)" || { echo "Installation fehlgeschlagen"; exit 1; }
fi
# Skripte des Profils müssen im Ubuntu liegen:
for c in "$START_CMD" "$UPDATE_CMD" "$BACKUP_CMD"; do
  [ -f "$ROOTFS$c" ] || { echo "Fehlt im Ubuntu: $c (Skript nach /usr/local/bin kopieren, chmod 755)"; exit 1; }
done

echo "[1/4] Aufräumen im Ubuntu (apt-Cache)..."
proot-distro login "$DISTRO" -- apt-get clean || true

echo "[2/4] Kopiere proot..."
rm -rf "$OUT"
mkdir -p "$OUT/proot/lib" "$OUT/proot/libexec"
cp "$PREFIX/bin/proot" "$OUT/proot/proot"
cp "$PREFIX/lib/libtalloc.so.2" "$OUT/proot/lib/"
cp "$PREFIX/libexec/proot/loader" "$OUT/proot/libexec/loader"
[ -f "$PREFIX/libexec/proot/loader32" ] && cp "$PREFIX/libexec/proot/loader32" "$OUT/proot/libexec/loader32"
chmod 755 "$OUT/proot/proot" "$OUT/proot/libexec/"*

echo "[3/4] Erzeuge Start-Skripte..."

# run.sh: führt einen beliebigen Befehl im Ubuntu (proot) aus
cat > "$OUT/run.sh" <<'EOF'
#!/system/bin/sh
# Aufruf: sh run.sh /usr/local/bin/Minecraft
D="$(cd "$(dirname "$0")" && pwd)"
R="$D/rootfs"

unset LD_PRELOAD
export LD_LIBRARY_PATH="$D/proot/lib"
export PROOT_LOADER="$D/proot/libexec/loader"
export PROOT_TMP_DIR="$D/tmp"
export PROOT_L2S_DIR="$R/.l2s"
mkdir -p "$PROOT_TMP_DIR" "$PROOT_L2S_DIR" "$R/tmp" "$R/root"

BINDS="--bind=/dev --bind=/proc --bind=/sys --bind=/dev/urandom:/dev/random"
BINDS="$BINDS --bind=/proc/self/fd:/dev/fd --bind=/proc/self/fd/0:/dev/stdin"
BINDS="$BINDS --bind=/proc/self/fd/1:/dev/stdout --bind=/proc/self/fd/2:/dev/stderr"
BINDS="$BINDS --bind=$R/tmp:/dev/shm"
for f in loadavg stat uptime version vmstat; do
  [ -f "$R/proc/.$f" ] && BINDS="$BINDS --bind=$R/proc/.$f:/proc/$f"
done
[ -f "$R/proc/.sysctl_inotify_max_user_watches" ] && BINDS="$BINDS --bind=$R/proc/.sysctl_inotify_max_user_watches:/proc/sys/fs/inotify/max_user_watches"
[ -f "$R/proc/.sysctl_entry_cap_last_cap" ] && BINDS="$BINDS --bind=$R/proc/.sysctl_entry_cap_last_cap:/proc/sys/kernel/cap_last_cap"
[ -e "$R/sys/.empty" ] && BINDS="$BINDS --bind=$R/sys/.empty:/sys/fs/selinux"

exec "$D/proot/proot" $BINDS \
  -L '--kernel-release=\Linux\localhost\6.17.0-PRoot-Distro\#1 SMP PREEMPT_DYNAMIC Fri, 10 Oct 2025 00:00:00 +0000\aarch64\localdomain\-1\' \
  --sysvipc --link2symlink --kill-on-exit --cwd=/root --rootfs="$R" --change-id=0:0 \
  /usr/bin/env -i HOME=/root USER=root TERM=xterm-256color LANG=C.UTF-8 TMPDIR=/tmp APP_LANG="${APP_LANG:-de}" \
  PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/games:/usr/games \
  "$@"
EOF

for pair in "start.sh:$START_CMD" "update.sh:$UPDATE_CMD" "backup.sh:$BACKUP_CMD"; do
  printf '#!/system/bin/sh\nD="$(cd "$(dirname "$0")" && pwd)"\nexec sh "$D/run.sh" %s "$@"\n' "${pair#*:}" > "$OUT/${pair%%:*}"
done
printf '#!/system/bin/sh\nD="$(cd "$(dirname "$0")" && pwd)"\nexec sh "$D/run.sh" /usr/local/bin/Paper-Eula\n' > "$OUT/eula.sh"
printf '#!/system/bin/sh\nD="$(cd "$(dirname "$0")" && pwd)"\nexec sh "$D/run.sh" /usr/local/bin/Paper-Floodgate\n' > "$OUT/floodgate.sh"

# Bot-Image: Bots werden in der App hinzugefügt, gestartet und gesichert
if [ "$PROFILE" = "bots" ]; then
  printf '#!/system/bin/sh\nD="$(cd "$(dirname "$0")" && pwd)"\nexec sh "$D/run.sh" /usr/local/bin/Bot-Run "$@"\n' > "$OUT/bot.sh"
cat > "$OUT/actions.json" <<'EOF'
[
  {"label": "Info", "cmd": "sh start.sh"}
]
EOF
# Knöpfe, die die App zusätzlich anzeigt
elif [ "$PROFILE" = "paper" ]; then
cat > "$OUT/actions.json" <<'EOF'
[
  {"label": "Download / Update server", "cmd": "sh update.sh \"$ACTION_INPUT\"", "prompt": "Minecraft version (latest = newest, or e.g. 1.21.8)"},
  {"label": "Accept EULA", "cmd": "sh eula.sh"},
  {"label": "Bedrock setup (Geyser)", "cmd": "sh floodgate.sh"},
  {"label": "Settings / Einstellungen", "edit": "rootfs/root/paper-server/server.properties"},
  {"label": "RAM", "edit": "rootfs/root/paper-server/launcher.properties"},
  {"label": "Backup", "cmd": "sh backup.sh", "export": "rootfs/root/backups"}
]
EOF
else
cat > "$OUT/actions.json" <<'EOF'
[
  {"label": "Download / Update server", "cmd": "sh update.sh \"$ACTION_INPUT\"", "prompt": "Direct download link of the Bedrock server for Linux (.zip) from minecraft.net"},
  {"label": "Settings / Einstellungen", "edit": "rootfs/root/minecraft-server/server.properties"},
  {"label": "Backup", "cmd": "sh backup.sh", "export": "rootfs/root/backups"}
]
EOF
fi
[ "$PROFILE" = "paper" ] || rm -f "$OUT/eula.sh" "$OUT/floodgate.sh"

chmod 755 "$OUT"/*.sh

echo
echo "Inhalt von /root im Ubuntu (Größe | Name):"
(cd "$ROOTFS/root" && du -sh -- * .[!.]* 2>/dev/null) || true
echo
echo "Was soll NICHT ins Image (z. B. Killing-Floor- oder Steam-Ordner)?"
read -r -p "Namen, Leerzeichen getrennt (Enter = nichts ausschließen): " -a EXCL
EXCLUDE_ARGS=()
# Always excluded: the Mojang server files and worlds, backups, private files
for n in minecraft-server paper-server bots backups .npm .cache/pip .bash_history .ssh .cache .wget-hsts .viminfo .lesshst; do
  EXCLUDE_ARGS+=(--exclude="$RNAME/root/$n")
done
for n in "${EXCL[@]}"; do
  EXCLUDE_ARGS+=(--exclude="$RNAME/root/$n")
done

echo "Mache Ordner im Ubuntu lesbar (sonst bricht tar ab)..."
chmod -R u+rwX "$ROOTFS" 2>/dev/null || true

echo "Wandle proot-Hardlink-Ersatz (.l2s-Symlinks) in echte Dateien um..."
# Mehrere Links auf dieselbe Datei (z. B. die Rust-coreutils, ~100 Namen für EIN Programm):
# nur der erste wird eine echte Kopie, alle weiteren werden Symlinks darauf –
# sonst wird das Image um Hunderte MB größer.
FIXED=0; LINKED=0; BROKEN=0
declare -A FIRST=()
while IFS= read -r l; do
  t=$(readlink "$l")
  if [ -f "$t" ]; then
    if [ -n "${FIRST[$t]}" ]; then
      rel=$(realpath --relative-to="$(dirname "$l")" "${FIRST[$t]}")
      rm -f "$l" && ln -s "$rel" "$l" && LINKED=$((LINKED+1))
    else
      rm -f "$l" && cp -p "$t" "$l" && FIRST[$t]="$l" && FIXED=$((FIXED+1))
    fi
  else
    echo "  defekt (Ziel fehlt): $l -> $t"; BROKEN=$((BROKEN+1))
  fi
done < <(find "$ROOTFS" -path "$ROOTFS/.l2s" -prune -o -type l -lname '*/.l2s/*' -print | sort)
echo "  echte Dateien: $FIXED, als Symlink: $LINKED, defekt: $BROKEN"

# Gleiche große Dateien nur einmal behalten (neue Ubuntus bringen z. B. die Rust-coreutils
# als ~100 identische Kopien à 10 MB mit) – die weiteren werden relative Symlinks.
echo "Suche doppelte Dateien (> 512 KB)..."
DUP=0; SAVED=0
declare -A SEEN=()
while read -r sum f; do
  if [ -n "${SEEN[$sum]}" ]; then
    sz=$(stat -c %s "$f")
    rel=$(realpath --relative-to="$(dirname "$f")" "${SEEN[$sum]}")
    rm -f "$f" && ln -s "$rel" "$f" && DUP=$((DUP+1)) && SAVED=$((SAVED+sz))
  else
    SEEN[$sum]="$f"
  fi
done < <(find "$ROOTFS" -path "$ROOTFS/.l2s" -prune -o -path "$ROOTFS/proc" -prune -o -path "$ROOTFS/sys" -prune -o \
           -type f -size +512k -print0 | sort -z | xargs -0 -r sha256sum)
echo "  ersetzt: $DUP Dateien, gespart: $((SAVED / 1048576)) MB"

echo "[4/4] Packe Image (das dauert und braucht viel Platz)..."
tar -czf "$RESULT" \
  "${EXCLUDE_ARGS[@]}" \
  --transform "s,^$RNAME,rootfs," \
  -C "$OUT" . \
  -C "$(dirname "$ROOTFS")" "$RNAME"

echo "=================================================="
echo " Fertig: $RESULT"
ls -lh "$RESULT"
echo " Hochladen z. B. als GitHub-Release und die URL in der App eintragen."
echo " Test in Termux:  mkdir ~/t && tar -xzf $RESULT -C ~/t && cd ~/t && sh start.sh"
echo "=================================================="

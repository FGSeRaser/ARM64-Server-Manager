#!/bin/bash
# Installiert die schlanke Laufzeit fürs Bot-Image (läuft IM Ubuntu, aufgerufen von make-image.sh):
#  - Python 3 + venv (pip kommt über ensurepip, keine Compiler/Doku)
#  - Node.js LTS als offizielles ARM64-Paket von nodejs.org (bringt npm mit; viel kleiner als apt-npm)
# von FGSeRaser – https://github.com/FGSeRaser/ARM64-Server-Manager
set -e
export DEBIAN_FRONTEND=noninteractive TZ=Etc/UTC
apt-get update
apt-get install -y --no-install-recommends python3 python3-venv ca-certificates curl xz-utils zip unzip tzdata libatomic1 libstdc++6
if ! command -v node >/dev/null; then
  VER=$(curl -fsSL https://nodejs.org/dist/index.json | python3 -c 'import json,sys; print(next(r["version"] for r in json.load(sys.stdin) if r["lts"]))')
  echo "Lade Node.js $VER (linux-arm64)..."
  curl -fL --progress-bar "https://nodejs.org/dist/$VER/node-$VER-linux-arm64.tar.xz" -o /tmp/node.tar.xz
  curl -fsSL "https://nodejs.org/dist/$VER/SHASUMS256.txt" | grep " node-$VER-linux-arm64.tar.xz\$" | sed "s#node-$VER-linux-arm64.tar.xz#/tmp/node.tar.xz#" | sha256sum -c -
  tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 --exclude='*/share/doc' --exclude='*/share/man' --exclude='*/include'
  rm -f /tmp/node.tar.xz /usr/local/CHANGELOG.md /usr/local/LICENSE /usr/local/README.md
fi
# Platz sparen: Paketlisten, Doku, Handbuchseiten, Sprachdateien
apt-get clean
rm -rf /var/lib/apt/lists/* /usr/share/doc/* /usr/share/man/* /usr/share/info/* /var/cache/apt/*
find /usr/share/locale -mindepth 1 -maxdepth 1 ! -name 'de*' ! -name 'en*' ! -name 'locale.alias' -exec rm -rf {} + 2>/dev/null || true
node --version >/dev/null || { echo "Node.js startet nicht – Installation abgebrochen."; exit 1; }
npm --version >/dev/null || { echo "npm startet nicht – Installation abgebrochen."; exit 1; }
echo "Python: $(python3 --version)  Node: $(node --version)  npm: $(npm --version)"

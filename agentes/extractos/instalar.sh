#!/bin/bash
# Copia el script al ordenador del Bot de banca o de extractos (volumen persistente de OpenBot).
#   uso: ./instalar.sh <id-del-bot>      p. ej. agent_ad910b08-...
set -euo pipefail
export PATH=/Applications/Docker.app/Contents/Resources/bin:$PATH
ID="${1:?falta el id del bot}"
C=openbot-computer-person-dev-local-user
DIR="/workspace/computers/$ID/extractos"
docker exec "$C" mkdir -p "$DIR"
for f in extractos.py banco.py; do docker cp "$(dirname "$0")/$f" "$C:$DIR/$f"; done
echo "✓ Script instalado en $DIR"

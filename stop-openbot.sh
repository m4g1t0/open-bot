#!/bin/bash
# Para OpenBot limpiamente antes de apagar el Mac. No borra datos (base de datos y archivos son volúmenes).
# No toca Docker Desktop, LM Studio, Tailscale ni los serve/Funnel de otros servicios.
export PATH=/Applications/Docker.app/Contents/Resources/bin:$HOME/.local/bin:/usr/local/bin:$PATH
HERE="$(cd "$(dirname "$0")" && pwd)"
( cd "$HERE/repo" && bash scripts/stop.sh ) || echo "! scripts/stop.sh devolvió error"
( cd "$HERE/repo" && npx --yes copilotkit@latest local stop ) || echo "! copilotkit local stop devolvió error"
pkill -f "model-router.ts" && echo "✓ Enrutador parado"
pkill -f "bun server.ts" && echo "✓ Agentes parados"
pkill -f "funnel-gate.ts" && echo "✓ Pasarela del Funnel parada"
echo "✓ OpenBot parado. Ya puedes apagar el Mac. Para volver a arrancar: $HERE/start-openbot.sh"

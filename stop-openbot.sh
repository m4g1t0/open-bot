#!/bin/bash
# Para OpenBot limpiamente. No borra datos (base de datos y archivos son volúmenes).
# No toca Docker, LM Studio, Tailscale ni los serve/Funnel de otros servicios.
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/lib.sh"
( cd "$REPO" && bash scripts/stop.sh ) || echo "! scripts/stop.sh devolvió error"
case "$(env_get INTELLIGENCE_API_URL)" in
  http://localhost*|http://127.0.0.1*) ( cd "$REPO" && npx --yes copilotkit@latest local stop ) || echo "! copilotkit local stop devolvió error" ;;
esac
pkill -f "model-router.ts" && ok "Enrutador parado"
pkill -f "bun server.ts" && ok "Agentes parados"
pkill -f "funnel-gate.ts" && ok "Pasarela del Funnel parada"
ok "OpenBot parado. Para volver a arrancar: $HERE/start-openbot.sh"

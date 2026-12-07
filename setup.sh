#!/bin/bash
# Instalación: clona OpenBot en repo/, aplica el parche y prepara la configuración.
# Se puede repetir: no pisa un config.env ni un repo/.env que ya existan.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/lib.sh"
VERSION=v1.2.12

echo "== Requisitos"
missing=""
for c in git docker bun node npx openssl curl; do command -v "$c" >/dev/null 2>&1 || missing="$missing $c"; done
[ "$OS" = mac ] || for c in lsof ip pgrep; do command -v "$c" >/dev/null 2>&1 || missing="$missing $c"; done
[ -z "$missing" ] || die "Faltan:$missing  (mira 'Requisitos' en README.md)"
ok "Herramientas presentes ($OS)"

echo "== Configuración"
if [ -f "$HERE/config.env" ]; then ok "config.env ya existe"; else cp "$HERE/config.env.example" "$HERE/config.env"; chmod 600 "$HERE/config.env"; ok "Creado config.env"; fi
load_config

echo "== OpenBot $VERSION"
if [ ! -d "$REPO/.git" ]; then
  git clone -c core.autocrlf=false https://github.com/CopilotKit/OpenBot "$REPO"
  git -C "$REPO" checkout -q "$VERSION"
fi
if git -C "$REPO" apply --reverse --check "$HERE/patches/openbot-local.patch" 2>/dev/null; then
  ok "Parche ya aplicado"
elif git -C "$REPO" apply "$HERE/patches/openbot-local.patch" 2>/dev/null; then
  ok "Parche aplicado"
else
  die "El parche no encaja en repo/ (¿otra versión de OpenBot, o un parche antiguo a medias? git -C repo diff)"
fi

echo "== repo/.env"
if [ ! -f "$REPO/.env" ]; then
  cp "$REPO/.env.example" "$REPO/.env"; chmod 600 "$REPO/.env"
  env_set OPENAI_API_KEY lm-studio
  env_set OPENAI_BASE_URL http://localhost:1235/v1
  env_set OPENAI_CONTAINER_BASE_URL http://host.docker.internal:1235/v1
  env_set COPILOTKIT_OPENAI_API chat
  env_set OPENBOT_SINGLE_USER true
  env_set AGENT_STALL_TIMEOUT_MS 300000
  env_set AGENT_ENDPOINT_ALLOWED_HOSTS host.docker.internal:4700
  env_set KEY_ENCRYPTION_KEY "$(openssl rand -base64 32)"
  if [ "$OS" != mac ]; then
    # La Intelligence local de CopilotKit es solo para macOS: fuera se usa su servicio gestionado.
    env_set INTELLIGENCE_API_URL https://api.intelligence.copilotkit.ai
    env_set INTELLIGENCE_GATEWAY_WS_URL wss://realtime.intelligence.copilotkit.ai
  fi
  ok "Creado repo/.env"
else
  ok "repo/.env ya existe (no lo cambio)"
fi
[ -z "${BOT_MODEL:-}" ] || env_set BOT_MODEL "$BOT_MODEL"
sync_tailscale_env

echo "== Dependencias"
[ -d "$REPO/node_modules" ] && ok "Ya instaladas" || (cd "$REPO" && bun install)

echo
echo "Falta, una sola vez:"
[ -n "$(env_get BOT_MODEL)" ] || echo "  - Poner BOT_MODEL en config.env (mira 'lms ls') y repetir ./setup.sh"
if [ -z "$(env_get CPK_INTELLIGENCE_API_KEY)" ]; then
  echo "  - Conectar CopilotKit (abre el navegador):"
  echo "      cd '$REPO'"
  echo "      npx --yes copilotkit@latest login"
  if [ "$OS" = mac ]; then
    echo "      npx --yes copilotkit@latest local setup --defer-model"
    echo "      npx --yes copilotkit@latest local connect --approve-connection"
  else
    echo "      npx --yes copilotkit@latest project select"
    echo "      bun scripts/setup-learning.ts"
  fi
fi
echo "  - Arrancar: '$HERE/start-openbot.sh'"

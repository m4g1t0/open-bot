#!/bin/bash
# Arranca OpenBot completo tras encender el Mac. Idempotente: se puede repetir sin romper nada.
#   1. Docker Desktop   2. LM Studio (servidor)   3. Intelligence local (CopilotKit)
#   4. Enrutador de modelos (LM Studio + Qwen Token Plan)   5. OpenBot   6. Comprobaciones
# Uso: ~/IA/open-bot/start-openbot.sh
set -u
export PATH=/Applications/Docker.app/Contents/Resources/bin:$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:$PATH
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$HERE/repo"
TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
ok()   { printf '\033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '\033[33m!\033[0m %s\n' "$*"; }
die()  { printf '\033[31m✗\033[0m %s\n' "$*" >&2; exit 1; }
wait_for() { # descripción, intentos (x2 s), comando...
  local what="$1" n="$2"; shift 2
  for ((i = 0; i < n; i++)); do "$@" >/dev/null 2>&1 && return 0; sleep 2; done
  die "Tiempo agotado esperando: $what"
}

echo "== 1/6 Docker Desktop"
if ! docker info >/dev/null 2>&1; then
  open -a Docker || die "No puedo abrir Docker Desktop"
  wait_for "Docker Desktop (motor)" 90 docker info
fi
ok "Docker listo"

echo "== 2/6 LM Studio"
if ! curl -s -m3 http://127.0.0.1:1234/v1/models >/dev/null; then
  open -a "LM Studio" >/dev/null 2>&1
  sleep 8
  lms server start >/dev/null 2>&1 || true
  wait_for "servidor de LM Studio (puerto 1234)" 45 curl -s -m3 http://127.0.0.1:1234/v1/models
fi
ok "LM Studio responde en :1234 (el modelo local se carga al primer uso)"

echo "== 3/6 Intelligence local (CopilotKit)"
( cd "$REPO" && npx --yes copilotkit@latest local start ) >"$HERE/intelligence.log" 2>&1 \
  && ok "Intelligence en marcha" \
  || warn "copilotkit local start falló (mira $HERE/intelligence.log). Si dice que la licencia caducó (dura 30 días): cd repo && npx copilotkit@latest local renew"

echo "== 4/6 Enrutador de modelos"
if pgrep -f "model-router.ts" >/dev/null; then
  ok "Enrutador ya en marcha"
else
  ( cd "$HERE" && nohup bun model-router.ts >"$HERE/router.log" 2>&1 </dev/null & )
  wait_for "enrutador (:1235)" 15 curl -s -m3 http://127.0.0.1:1235/v1/models
  ok "Enrutador en marcha en :1235"
fi

echo "== 4b/6 Pasarela de acceso por Funnel (Google)"
if pgrep -f "funnel-gate.ts" >/dev/null; then
  ok "Pasarela ya en marcha"
else
  ( cd "$HERE" && PATH="$HOME/.bun/bin:$PATH" nohup bun funnel-gate.ts >>"$HERE/funnel-gate.log" 2>&1 </dev/null & )
  wait_for "pasarela (:8810)" 15 curl -s -m3 http://127.0.0.1:8810/healthz -H "Host: 127.0.0.1:8810"
  ok "Pasarela en marcha en :8810 (el Funnel solo funciona si lo activas con tailscale funnel)"
fi

echo "== 4c/6 Agentes locales (panel, curador, proyectos)"
if pgrep -f "agentes/server.ts|bun server.ts" >/dev/null; then
  ok "Agentes ya en marcha"
else
  ( cd "$HERE/agentes" && PATH="$HOME/.bun/bin:$PATH" nohup bun server.ts >>"$HERE/agentes/agentes.log" 2>&1 </dev/null & )
  wait_for "agentes (:4700)" 15 curl -s -m3 http://127.0.0.1:4700/health
  ok "Agentes en marcha en :4700"
fi

echo "== 5/6 OpenBot (servidor, bots y app)"
( cd "$REPO" && bash scripts/start.sh ) >"$HERE/openbot-start.log" 2>&1 </dev/null \
  || { tail -15 "$HERE/openbot-start.log"; die "scripts/start.sh falló (log completo: $HERE/openbot-start.log)"; }
ok "OpenBot arrancado"

echo "== 6/6 Comprobaciones"
curl -s -m6 -o /dev/null -w '%{http_code}' http://127.0.0.1:3010/ | grep -q 200 && ok "App local :3010" || warn "La app no responde en :3010"
curl -s -m6 -o /dev/null -w '%{http_code}' http://127.0.0.1:3001/health | grep -q 200 && ok "API :3001" || warn "La API no responde en :3001"
if "$TS" serve status 2>/dev/null | grep -q 'macstudio-de-aaron:3010'; then
  ok "Tailscale sirve el puerto 3010 en la tailnet"
else
  warn "Falta el serve de Tailscale; lo restauro"
  "$TS" serve --bg --http=3010 http://127.0.0.1:3010
  "$TS" serve --bg --http=3001 http://127.0.0.1:3001
fi
curl -s -m8 -o /dev/null -w '%{http_code}' http://macstudio-de-aaron:3010/ | grep -q 200 && ok "Responde por la tailnet" || warn "No responde por http://macstudio-de-aaron:3010 (¿Tailscale conectado?)"

echo
echo "Listo. Desde el iPhone (Tailscale activo):  http://macstudio-de-aaron:3010"
echo "Si el iPhone pierde la cookie, vuelve a abrir la URL de $HERE/ACCESO-IPHONE.url.txt"

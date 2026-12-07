#!/bin/bash
# Arranca OpenBot completo (macOS o Windows con WSL 2). Idempotente: se puede repetir sin romper nada.
#   1. Docker   2. LM Studio (servidor)   3. Intelligence (CopilotKit)
#   4. Enrutador de modelos, pasarela del Funnel y agentes   5. OpenBot   6. Comprobaciones
# Configuración en config.env (ver config.env.example). La primera vez: ./setup.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/lib.sh"
load_config
[ -f "$REPO/.env" ] || die "Falta repo/.env: ejecuta antes $HERE/setup.sh"
LM="${LM_STUDIO_URL:-http://127.0.0.1:1234/v1}"
sync_tailscale_env
wait_for() { # descripción, intentos (x2 s), comando...
  local what="$1" n="$2"; shift 2
  for ((i = 0; i < n; i++)); do "$@" >/dev/null 2>&1 && return 0; sleep 2; done
  die "Tiempo agotado esperando: $what"
}

echo "== 1/6 Docker"
if ! docker info >/dev/null 2>&1; then
  case "$OS" in
    mac) open -a Docker || die "No puedo abrir Docker Desktop" ;;
    *) sudo -n service docker start >/dev/null 2>&1 || die "Docker no responde. Arráncalo (sudo service docker start, o abre Docker Desktop) y repite." ;;
  esac
  wait_for "Docker (motor)" 90 docker info
fi
ok "Docker listo"

echo "== 2/6 LM Studio"
if ! curl -sf -m3 "$LM/models" >/dev/null; then
  if [ "$OS" = mac ]; then open -a "LM Studio" >/dev/null 2>&1; sleep 8; fi
  LMS="${LMS_BIN:-$(command -v lms || ls /mnt/c/Users/*/.lmstudio/bin/lms.exe 2>/dev/null | head -1)}"
  [ -n "$LMS" ] && "$LMS" server start >/dev/null 2>&1
  wait_for "servidor de LM Studio ($LM). Ábrelo y activa su servidor local" 45 curl -sf -m3 "$LM/models"
fi
ok "LM Studio responde (el modelo local se carga al primer uso)"

echo "== 3/6 Intelligence (CopilotKit)"
case "$(env_get INTELLIGENCE_API_URL)" in
  http://localhost*|http://127.0.0.1*)
    ( cd "$REPO" && npx --yes copilotkit@latest local start ) >"$HERE/intelligence.log" 2>&1 \
      && ok "Intelligence local en marcha" \
      || warn "copilotkit local start falló (mira $HERE/intelligence.log). Si dice que la licencia caducó (dura 30 días): cd repo && npx copilotkit@latest local renew" ;;
  "") warn "Sin Intelligence configurada: mira los pasos que imprime ./setup.sh" ;;
  *) ok "Intelligence gestionada (no hay nada que arrancar)" ;;
esac

# Lanza en segundo plano un servidor de bun si no está ya.
daemon() { # nombre, patrón, carpeta, script, log, url de salud, cabeceras extra...
  local name="$1" pat="$2" dir="$3" script="$4" log="$5" url="$6"; shift 6
  if pgrep -f "$pat" >/dev/null; then ok "$name ya en marcha"; return; fi
  ( cd "$dir" && nohup bun "$script" >>"$log" 2>&1 </dev/null & )
  wait_for "$name (mira $log)" 15 curl -s -m3 "$url" "$@"
  ok "$name en marcha"
}

echo "== 4/6 Servicios locales"
daemon "Enrutador de modelos (:1235)" "model-router.ts" "$HERE" model-router.ts "$HERE/router.log" http://127.0.0.1:1235/v1/models
if [ -n "${FUNNEL_PUBLIC_URL:-}" ]; then
  daemon "Pasarela del Funnel (:8810)" "funnel-gate.ts" "$HERE" funnel-gate.ts "$HERE/funnel-gate.log" http://127.0.0.1:8810/healthz
else
  ok "Funnel desactivado (FUNNEL_PUBLIC_URL vacío)"
fi
daemon "Agentes locales (:4700)" "agentes/server.ts|bun server.ts" "$HERE/agentes" server.ts "$HERE/agentes/agentes.log" http://127.0.0.1:4700/health

echo "== 5/6 OpenBot (servidor, bots y app)"
( cd "$REPO" && bash scripts/start.sh ) >"$HERE/openbot-start.log" 2>&1 </dev/null \
  || { tail -15 "$HERE/openbot-start.log"; die "scripts/start.sh falló (log completo: $HERE/openbot-start.log)"; }
ok "OpenBot arrancado"

echo "== 6/6 Comprobaciones"
curl -s -m6 -o /dev/null -w '%{http_code}' http://127.0.0.1:3010/ | grep -q 200 && ok "App local :3010" || warn "La app no responde en :3010"
curl -s -m6 -o /dev/null -w '%{http_code}' http://127.0.0.1:3001/health | grep -q 200 && ok "API :3001" || warn "La API no responde en :3001"
if [ -n "${TAILSCALE_HOST:-}" ]; then
  TS="$(tailscale_bin)"
  if [ -z "$TS" ]; then
    warn "No encuentro el CLI de Tailscale (TAILSCALE_BIN en config.env)"
  else
    if "$TS" serve status 2>/dev/null | grep -q "$TAILSCALE_HOST:3010"; then
      ok "Tailscale sirve el puerto 3010 en la tailnet"
    else
      warn "Falta el serve de Tailscale; lo restauro"
      "$TS" serve --bg --http=3010 http://127.0.0.1:3010
      "$TS" serve --bg --http=3001 http://127.0.0.1:3001
    fi
    curl -s -m8 -o /dev/null -w '%{http_code}' "http://$TAILSCALE_HOST:3010/" | grep -q 200 && ok "Responde por la tailnet" || warn "No responde por http://$TAILSCALE_HOST:3010 (¿Tailscale conectado?)"
  fi
fi

echo
echo "Listo: http://localhost:3010"
[ -z "${TAILSCALE_HOST:-}" ] || echo "Desde el móvil (Tailscale activo): http://$TAILSCALE_HOST:3010"
[ "$OS" != wsl ] || echo "Deja una terminal de Ubuntu abierta: si se cierra la última, WSL se apaga y OpenBot con él."

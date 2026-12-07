# Funciones comunes de setup.sh, start-openbot.sh y stop-openbot.sh (macOS y Linux/WSL). Se incluye con ".".
HERE="${HERE:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
REPO="$HERE/repo"
export PATH="$HOME/.bun/bin:$HOME/.local/bin:$HOME/.lmstudio/bin:$PATH:/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin"

case "$(uname -s)" in
  Darwin) OS=mac ;;
  *) if grep -qi microsoft /proc/version 2>/dev/null; then OS=wsl; else OS=linux; fi ;;
esac

ok()   { printf '\033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '\033[33m!\033[0m %s\n' "$*"; }
die()  { printf '\033[31m✗\033[0m %s\n' "$*" >&2; exit 1; }

# Exporta las claves no vacías de config.env que no vengan ya del entorno. No ejecuta nada del archivo.
load_config() {
  local line k v tilde='~/'
  [ -f "$HERE/config.env" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    [[ "$line" =~ ^[[:space:]]*([A-Z0-9_]+)=(.*)$ ]] || continue
    k="${BASH_REMATCH[1]}"; v="${BASH_REMATCH[2]}"
    v="${v%\"}"; v="${v#\"}"
    [ "${v:0:2}" = "$tilde" ] && v="$HOME/${v:2}"
    v="${v//\$HOME/$HOME}"
    [ -n "$v" ] && [ -z "${!k:-}" ] && export "$k=$v"
  done < "$HERE/config.env"
  return 0
}

# Valor de una clave en repo/.env.
env_get() { grep -E "^$1=" "$REPO/.env" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '\r' | sed -e 's/^"\(.*\)"$/\1/' || true; }
# Escribe una clave en repo/.env (sustituye la que hubiera).
env_set() {
  local tmp; tmp="$(mktemp)"
  grep -vE "^$1=" "$REPO/.env" > "$tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$tmp"
  cat "$tmp" > "$REPO/.env"; rm -f "$tmp"
}

# CLI de Tailscale (en WSL, el de Windows). Vacío si no hay.
tailscale_bin() {
  local c
  for c in "${TAILSCALE_BIN:-}" /Applications/Tailscale.app/Contents/MacOS/Tailscale "$(command -v tailscale || true)" "/mnt/c/Program Files/Tailscale/tailscale.exe"; do
    [ -n "$c" ] && [ -x "$c" ] && { printf '%s' "$c"; return; }
  done
}

# Deja repo/.env coherente con TAILSCALE_HOST sin quitar lo que ya hubiera.
sync_tailscale_env() {
  [ -n "${TAILSCALE_HOST:-}" ] && [ -f "$REPO/.env" ] || return 0
  local url="http://$TAILSCALE_HOST:3010" origins; origins="$(env_get TRUSTED_ORIGINS)"
  case ",$origins," in *",$url,"*) ;; *) env_set TRUSTED_ORIGINS "${origins:-http://localhost:3010},$url" ;; esac
  [ -n "$(env_get OPENBOT_PUBLIC_URL)" ] || env_set OPENBOT_PUBLIC_URL "$url"
  [ "$(env_get OPENBOT_ALLOWED_HOSTS)" = "$TAILSCALE_HOST" ] || env_set OPENBOT_ALLOWED_HOSTS "$TAILSCALE_HOST"
}

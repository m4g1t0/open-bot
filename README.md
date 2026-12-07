# open-bot

[CopilotKit/OpenBot](https://github.com/CopilotKit/OpenBot) en tu propio equipo, con modelos locales de
LM Studio, tres agentes locales y un Bot para tus extractos bancarios. Funciona en **macOS** y en
**Windows con WSL 2**.

Este repo solo trae scripts, un parche y configuración de ejemplo. No incluye OpenBot (lo descarga
`setup.sh`), ni claves, ni datos, ni modelos.

> **Estado en Windows:** los scripts están preparados para WSL 2, pero todavía no se han probado en un
> Windows real. Si algo falla, copia el error.

## Requisitos

### Windows

1. En PowerShell como administrador: `wsl --install` y reinicia.
2. En `%UserProfile%\.wslconfig` (créalo si no existe) y luego `wsl --shutdown`.
   Hace falta Windows 11 22H2 o posterior; así WSL ve el LM Studio de Windows en `127.0.0.1`.

   ```ini
   [wsl2]
   networkingMode=mirrored
   ```

3. En Windows: [LM Studio](https://lmstudio.ai), ábrelo una vez y activa su servidor local (puerto 1234).
4. En la terminal de **Ubuntu**:

   ```bash
   sudo apt-get update && sudo apt-get install -y ca-certificates curl git lsof openssl unzip nodejs npm iproute2 procps
   curl -fsSL https://bun.sh/install | bash
   ```

5. [Docker Engine dentro de Ubuntu](https://docs.docker.com/engine/install/ubuntu/) y
   `sudo usermod -aG docker $USER`. Abre una terminal nueva.

Todo se clona y se ejecuta **dentro de Ubuntu** (en tu carpeta de Linux, no en `C:\`). Deja una terminal
abierta mientras lo uses: al cerrar la última, WSL se apaga y OpenBot con él.

### macOS

Docker Desktop, [Bun](https://bun.sh), Node y LM Studio.

### En los dos

Una cuenta gratuita de [CopilotKit](https://www.copilotkit.ai) y un modelo descargado en LM Studio que
sepa usar herramientas. Elígelo según tu RAM/VRAM y ten en cuenta que los mensajes de OpenBot rondan los
65.000 tokens: con poca memoria irá muy lento o no cargará.

## Instalación

```bash
git clone https://github.com/m4g1t0/open-bot.git
```

```bash
cd open-bot && ./setup.sh
```

La primera vez crea `config.env`. Pon en él `BOT_MODEL` (el nombre que da `lms ls`; desde Ubuntu,
`/mnt/c/Users/<tú>/.lmstudio/bin/lms.exe ls`), repite `./setup.sh`, haz los pasos de CopilotKit que
imprime y arranca:

```bash
./start-openbot.sh
```

Abre <http://localhost:3010>. Para parar: `./stop-openbot.sh`.

Las conversaciones se guardan en tu equipo (CopilotKit Intelligence, en Docker: en un Mac ocupa unos
1,6 GB de RAM y 3,3 GB de disco). Su licencia dura 30 días y se renueva con
`cd repo && npx copilotkit@latest local renew`.

**Alternativa en la nube.** CopilotKit solo da soporte a la instalación local en macOS; en Linux la admite
con Docker Engine pero no la ha verificado, y en WSL tampoco la hemos probado. Si falla, pon en `repo/.env`
lo siguiente y las conversaciones se guardarán en su servicio:

```bash
INTELLIGENCE_API_URL=https://api.intelligence.copilotkit.ai
INTELLIGENCE_GATEWAY_WS_URL=wss://realtime.intelligence.copilotkit.ai
```

Después, desde `repo/`: `npx --yes copilotkit@latest project select` y `bun scripts/setup-learning.ts`.

### Instalar con Claude Code

Abre Claude Code dentro de la carpeta (en Windows, dentro de Ubuntu) y pídele:
«Instala este proyecto siguiendo el README». Los inicios de sesión en el navegador los haces tú.

## Configuración (`config.env`)

Cada clave está explicada en [config.env.example](config.env.example). No se sube a git.

| Quiero | Claves |
|---|---|
| Elegir el modelo | `BOT_MODEL`, `MODEL_CONTEXT` |
| Entrar desde el móvil por Tailscale | `TAILSCALE_HOST` |
| Entrar desde internet con mi Google | `FUNNEL_PUBLIC_URL`, `GOOGLE_*` |
| Personalizar los agentes | `OWNER_NAME`, `PROJECTS_DIR`, `CURATOR_INTERESTS` |

Modelos en la nube (opcional): añade `QWEN_TOKEN_PLAN_API_KEY` y `QWEN_TOKEN_PLAN_BASE_URL` a `repo/.env`.

### Móvil (Tailscale)

Instala Tailscale (en Windows, la app de Windows), pon el nombre corto del equipo en `TAILSCALE_HOST`,
repite `./setup.sh` y arranca. La primera vez en cada dispositivo abre
`http://<equipo>:3010/api/install/enter?token=<OPENBOT_INSTALL_TOKEN>&to=/` (el token está en `repo/.env`
y es como una contraseña).

### Funnel (internet)

Crea un cliente OAuth en Google Cloud con redirect `<FUNNEL_PUBLIC_URL>/auth/google/callback`, rellena
las claves y activa tú el Funnel hacia la pasarela: `tailscale funnel --bg 8810`.

## Bots

- **Agentes locales** (panel de control, curador, proyectos): los sirve `agentes/server.ts` en `:4700`.
  Se dan de alta en OpenBot como Bots remotos con `http://host.docker.internal:4700/panel` (o `/curador`,
  `/proyectos`) y la cabecera `Authorization: Bearer <contenido de agentes/data/.token>`.
- **Mi banco**: crea un Bot normal, pega como descripción
  [instrucciones-banco.txt](agentes/extractos/instrucciones-banco.txt), escríbele un mensaje para que
  arranque su ordenador y copia los scripts con `agentes/extractos/instalar.sh <id-del-bot>` (el id sale
  en la dirección del navegador). Luego adjúntale tu extracto en CSV (UTF-8) o Excel.

## Archivos

| Archivo | Para qué |
|---|---|
| `setup.sh` | Descarga OpenBot, aplica el parche y prepara `repo/.env`. Repetible |
| `start-openbot.sh` / `stop-openbot.sh` | Arrancar y parar todo sin borrar datos |
| `model-router.ts` | Proxy en `:1235` hacia LM Studio (y la nube si hay clave) |
| `funnel-gate.ts` | Pasarela con login de Google para el Funnel |
| `patches/openbot-local.patch` | Cambios sobre OpenBot v1.2.12 |
| `agentes/` | Agentes locales y scripts bancarios |

No subas nunca `config.env`, `repo/.env` ni los logs.

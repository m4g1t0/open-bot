# open-bot (instalación personal)

Instalación independiente de [CopilotKit/OpenBot](https://github.com/CopilotKit/OpenBot) en un Mac Studio,
con modelos locales (LM Studio) y en la nube (Qwen Token Plan) y acceso desde el iPhone por Tailscale.

> Este repo solo contiene **scripts, parches y configuración de ejemplo**. No incluye el código de OpenBot
> (se clona aparte), ni secretos, ni datos, ni modelos.

## Qué hay

| Archivo | Para qué |
|---|---|
| `start-openbot.sh` | Arranca todo en orden: Docker Desktop → LM Studio → Intelligence local → enrutador → OpenBot → comprobaciones (idempotente) |
| `stop-openbot.sh` | Para OpenBot, Intelligence y el enrutador sin borrar datos (son volúmenes de Docker) |
| `model-router.ts` | Proxy OpenAI-compatible en `127.0.0.1:1235`: modelos Flash → Qwen Token Plan; el resto → LM Studio (`:1234`) |
| `patches/openbot-local.patch` | Parche local sobre OpenBot (Vite en loopback + `allowedHosts` para la tailnet) |
| `env.example` | Variables que se añaden al `.env` de OpenBot |
| `bench/` | Scripts de prueba usados para comparar Qwen4-35B-A3B y Qwen3.6 (`bench3.py` = agéntico) |

## Puesta en marcha

```bash
git clone https://github.com/CopilotKit/OpenBot repo
git -C repo checkout f68b136                 # commit sobre el que se probó
git -C repo apply ../patches/openbot-local.patch
cp env.example repo/.env                     # y rellena los valores
./start-openbot.sh
```

Requisitos: Docker Desktop, [Bun](https://bun.sh), LM Studio (con `lms`), Tailscale y Node (`npx copilotkit@latest local …`).
Además, `copilotkit local setup --defer-model` + `connect` (la licencia de Intelligence local dura 30 días: `npx copilotkit@latest local renew`).

## Acceso

- App: `http://localhost:3010` — desde el iPhone con Tailscale activo: `http://<host-tailscale>:3010`
- Primera visita en cada dispositivo: `http://<host-tailscale>:3010/api/install/enter?token=<OPENBOT_INSTALL_TOKEN>&to=/`
- Se publica solo en la tailnet con `tailscale serve --bg --http=3010 …` (y `3001` para la API); no se usa Funnel.

## Modelos

El modelo se elige con `BOT_MODEL` en `repo/.env` (reiniciar para aplicar). Con LM Studio, cargar antes
`qwen4-35b-a3b` (GGUF Q4_K_M, ~36 GB; requiere llama.cpp ≥ 2.86). Codex/Claude Code por suscripción **no** están integrados.

## Aviso

Repo privado. No subir `repo/.env`, `ACCESO-IPHONE.url.txt` ni logs.

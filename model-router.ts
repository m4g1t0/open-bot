// Enrutador OpenAI-compatible local para OpenBot (que solo admite un OPENAI_BASE_URL).
//   - Modelos Flash de la lista -> Qwen Token Plan (nube)
//   - Cualquier otro            -> LM Studio (local)
// Solo escucha en 127.0.0.1. La clave se lee del .env de OpenBot y nunca se muestra.
import { readFileSync } from "node:fs";

const ENV = new URL("./repo/.env", import.meta.url).pathname;
const env: Record<string, string> = {};
for (const line of readFileSync(ENV, "utf8").split("\n")) {
  const m = line.match(/^([A-Z0-9_]+)=(.*)$/);
  if (m) env[m[1]] = m[2].replace(/^["']|["']$/g, "");
}

const CLOUD_BASE = env.QWEN_TOKEN_PLAN_BASE_URL;
const CLOUD_KEY = env.QWEN_TOKEN_PLAN_API_KEY;
const LOCAL_BASE = "http://127.0.0.1:1234/v1";
const PORT = Number(process.env.MODEL_ROUTER_PORT ?? 1235);
// Solo los modelos baratos que el usuario ya tenía permitidos en el Token Plan.
const CLOUD_MODELS = ["qwen3.8-flash", "qwen3.6-flash", "deepseek-v4.1-flash", "deepseek-v4-flash"];

// LM Studio solo lista en /v1/models los modelos *cargados*; con carga JIT hay que ofrecer también los descargados.
const LMS = `${process.env.HOME}/.lmstudio/bin/lms`;
// Alias del .env (identificadores usados al cargar a mano) -> clave del modelo en LM Studio.
const ALIASES: Record<string, string> = {
  "qwen4-abl-gguf": "qwen4-35b-a3b-abliterated",
};
// Modelos que no quiero ver en la lista.
const HIDDEN = new Set(["qwen4-35b-a3b-abliterated-mlx-34gb"]);
// Contexto con el que se cargan (los prompts de OpenBot rondan los 65k tokens; el JIT por defecto usa 8192).
const CONTEXT = Number(process.env.MODEL_CONTEXT ?? 131072);
let loading: Promise<void> = Promise.resolve();
async function run(args: string[]): Promise<string> {
  return new Response(Bun.spawn([LMS, ...args], { stdout: "pipe", stderr: "pipe" }).stdout).text();
}
// Carga el modelo con el contexto grande si no está ya cargado (serializado para no cargar dos veces).
function ensureLoaded(key: string): Promise<void> {
  loading = loading.then(async () => {
    try {
      const ps = JSON.parse(await run(["ps", "--json"])) as { identifier: string; modelKey: string }[];
      if (ps.some((m) => m.identifier === key || m.modelKey === key)) return;
      console.log(`[load] ${key} ctx=${CONTEXT}`);
      await run(["load", key, "--context-length", String(CONTEXT), "--identifier", key, "-y"]);
    } catch (e) {
      console.log(`[load] error ${key}: ${e}`);
    }
  });
  return loading;
}
let downloaded: { at: number; ids: string[] } = { at: 0, ids: [] };
async function downloadedModels(): Promise<string[]> {
  if (Date.now() - downloaded.at < 60_000) return downloaded.ids;
  try {
    const out = await new Response(Bun.spawn([LMS, "ls", "--json"], { stdout: "pipe", stderr: "ignore" }).stdout).text();
    const ids = (JSON.parse(out) as { modelKey: string; type: string }[]).filter((m) => m.type === "llm" && !HIDDEN.has(m.modelKey)).map((m) => m.modelKey);
    downloaded = { at: Date.now(), ids };
  } catch {
    downloaded.at = Date.now();
  }
  return downloaded.ids;
}

if (!CLOUD_BASE || !CLOUD_KEY) throw new Error("Faltan QWEN_TOKEN_PLAN_* en repo/.env");

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

Bun.serve({
  hostname: "127.0.0.1",
  port: PORT,
  idleTimeout: 255,
  async fetch(req) {
    const path = new URL(req.url).pathname.replace(/^\/v1/, "");
    if (path === "/models") {
      let local: unknown[] = [];
      try {
        local = ((await (await fetch(`${LOCAL_BASE}/models`)).json()) as { data: unknown[] }).data;
      } catch {}
      local = (local as { id: string }[]).filter((m) => !HIDDEN.has(m.id) && !m.id.includes("embed"));
      const have = new Set((local as { id: string }[]).map((m) => m.id));
      for (const id of await downloadedModels()) if (!have.has(id)) local.push({ id, object: "model", owned_by: "lmstudio" });
      const cloud = CLOUD_MODELS.map((id) => ({ id, object: "model", owned_by: "qwen-token-plan" }));
      return json({ object: "list", data: [...local, ...cloud] });
    }
    const hasBody = req.method !== "GET" && req.method !== "HEAD";
    const raw = hasBody ? await req.text() : undefined;
    let model = "";
    try {
      model = raw ? JSON.parse(raw).model ?? "" : "";
    } catch {}
    try {
      const j = raw ? JSON.parse(raw) : null;
      if (j?.messages) {
        const sys = j.messages.filter((m: any) => m.role === "system").reduce((n: number, m: any) => n + JSON.stringify(m.content).length, 0);
        console.log(`[req] model=${model} msgs=${j.messages.length} systemChars=${sys} tools=${j.tools?.length ?? 0} toolsChars=${JSON.stringify(j.tools ?? []).length} totalChars=${raw!.length}`);
      }
    } catch {}
    if (!CLOUD_MODELS.includes(model) && raw && process.env.ROUTER_DUMP) await Bun.write(process.env.ROUTER_DUMP, raw);
    const cloud = CLOUD_MODELS.includes(model);
    let body = raw;
    if (!cloud && model in ALIASES && raw) body = raw.replace(JSON.stringify(model), JSON.stringify(ALIASES[model]));
    if (!cloud && model && path === "/chat/completions") await ensureLoaded(ALIASES[model] ?? model);
    const headers = new Headers({ "content-type": req.headers.get("content-type") ?? "application/json" });
    if (cloud) headers.set("authorization", `Bearer ${CLOUD_KEY}`);
    const upstream = await fetch(`${cloud ? CLOUD_BASE : LOCAL_BASE}${path}`, {
      method: req.method,
      headers,
      body,
      signal: req.signal, // si el cliente se va (Stop/recarga), cancela también aguas arriba
    }).catch((e) => json({ error: { message: `upstream: ${e.message}` } }, 502));
    // fetch ya descomprime el cuerpo: no reenviar content-encoding/length (rompía a los clientes con "ZlibError").
    const out = new Headers(upstream.headers);
    out.delete("content-encoding");
    out.delete("content-length");
    return new Response(upstream.body, { status: upstream.status, headers: out });
  },
});
console.log(`model-router en http://127.0.0.1:${PORT}/v1`);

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
    const headers = new Headers({ "content-type": req.headers.get("content-type") ?? "application/json" });
    if (cloud) headers.set("authorization", `Bearer ${CLOUD_KEY}`);
    const upstream = await fetch(`${cloud ? CLOUD_BASE : LOCAL_BASE}${path}`, {
      method: req.method,
      headers,
      body: raw,
      signal: req.signal, // si el cliente se va (Stop/recarga), cancela también aguas arriba
    }).catch((e) => json({ error: { message: `upstream: ${e.message}` } }, 502));
    return upstream;
  },
});
console.log(`model-router en http://127.0.0.1:${PORT}/v1`);

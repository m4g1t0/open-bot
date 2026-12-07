// Núcleo común: configuración, ejecución de comandos, confirmaciones y bucle de herramientas con salida AG-UI.
import { readFileSync, existsSync, writeFileSync, mkdirSync } from "node:fs";
import { createHmac, randomBytes } from "node:crypto";
import { ROOT, readEnvFile } from "../../config";

export const HERE = new URL("..", import.meta.url).pathname.replace(/\/$/, "");
export const CONFIG = JSON.parse(readFileSync(`${HERE}/config.json`, "utf8"));
export const OWNER = process.env.OWNER_NAME || "la persona usuaria";
export const MODEL = process.env.AGENT_MODEL || readEnvFile(`${ROOT}/repo/.env`).BOT_MODEL || "";
mkdirSync(`${HERE}/data`, { recursive: true }); // no va en git: en un clon nuevo no existe

// Clave propia del servidor (para los códigos de confirmación). No sale de esta máquina.
const SECRET_FILE = `${HERE}/data/.secreto`;
if (!existsSync(SECRET_FILE)) writeFileSync(SECRET_FILE, randomBytes(32).toString("hex"), { mode: 0o600 });
const SECRET = readFileSync(SECRET_FILE, "utf8").trim();

export const PATH_EXTRA = `/usr/lib/wsl/lib:/Applications/Docker.app/Contents/Resources/bin:${process.env.HOME}/.lmstudio/bin:${process.env.HOME}/.bun/bin:/opt/homebrew/bin:/usr/local/bin`;
export const ENV = { ...process.env, PATH: `${PATH_EXTRA}:${process.env.PATH ?? ""}` } as Record<string, string>;

export type Ctx = { threadId: string; lastUser: string };
export type Tool = {
  name: string;
  description: string;
  parameters: Record<string, unknown>;
  run: (args: any, ctx: Ctx) => Promise<unknown>;
};
export type AgentDef = { id: string; model: string; system: string; tools: Tool[]; onFinal?: (text: string) => void };

/** Ejecuta un comando sin shell (sin inyección), con tiempo máximo y salida acotada. */
export async function sh(cmd: string[], opts: { cwd?: string; timeoutMs?: number; max?: number } = {}) {
  const proc = Bun.spawn(cmd, { cwd: opts.cwd, env: ENV, stdout: "pipe", stderr: "pipe", stdin: "ignore" });
  const timer = setTimeout(() => proc.kill(), opts.timeoutMs ?? 20_000);
  const [out, err] = await Promise.all([new Response(proc.stdout).text(), new Response(proc.stderr).text()]);
  const code = await proc.exited;
  clearTimeout(timer);
  const max = opts.max ?? 8000;
  const cut = (s: string) => (s.length > max ? s.slice(0, max) + `\n…(recortado, ${s.length} caracteres)` : s);
  return { code, out: cut(out.trim()), err: cut(err.trim()) };
}

export const ok = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));

/**
 * Confirmación humana de acciones que cambian algo. El código lo calcula el servidor (HMAC de hilo+acción+argumentos)
 * y solo vale si lo ha escrito el USUARIO en su último mensaje: el modelo no puede dárselo a sí mismo.
 */
export function confirmCode(ctx: Ctx, action: string, args: unknown): string {
  return createHmac("sha256", SECRET).update(`${ctx.threadId}|${action}|${JSON.stringify(args)}`).digest("hex").slice(0, 6).toUpperCase();
}
export function needsConfirm(ctx: Ctx, action: string, args: unknown, human: string): string | null {
  const code = confirmCode(ctx, action, args);
  if (ctx.lastUser.toUpperCase().includes(code)) return null;
  return `NO EJECUTADO. Requiere confirmación del usuario. Acción: ${human}. Dile al usuario exactamente qué va a pasar y que, si está de acuerdo, responda con el código ${code}. No repitas la acción hasta que lo haya escrito él.`;
}

// ───────────────────────── Modelo (enrutador OpenAI-compatible) ─────────────────────────
type Msg = { role: string; content?: string | null; tool_calls?: any[]; tool_call_id?: string; name?: string };

async function chat(model: string, messages: Msg[], tools: Tool[], signal: AbortSignal) {
  const body: Record<string, unknown> = { model, messages, temperature: 0.3 };
  if (tools.length) {
    body.tools = tools.map((t) => ({ type: "function", function: { name: t.name, description: t.description, parameters: t.parameters } }));
    body.tool_choice = "auto";
  }
  const r = await fetch(`${CONFIG.router}/chat/completions`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal });
  if (!r.ok) throw new Error(`modelo ${model}: HTTP ${r.status} ${(await r.text()).slice(0, 300)}`);
  return ((await r.json()) as any).choices[0].message as Msg;
}

const textOf = (c: unknown): string =>
  typeof c === "string" ? c : Array.isArray(c) ? c.map((p: any) => p?.text ?? "").join("") : "";

/** Convierte el historial AG-UI a mensajes de chat: solo texto (las herramientas de este servidor no pasan por OpenBot). */
function history(input: any): { msgs: Msg[]; lastUser: string } {
  const msgs: Msg[] = [];
  let lastUser = "";
  for (const m of input.messages ?? []) {
    if (m.role === "system" || m.role === "developer") {
      if (String(m.id ?? "").startsWith("granted-tools:")) continue; // guía de apps de OpenBot: aquí no aplica
      const t = textOf(m.content);
      if (t) msgs.push({ role: "system", content: t });
    } else if (m.role === "user") {
      const t = textOf(m.content);
      msgs.push({ role: "user", content: t });
      lastUser = t;
    } else if (m.role === "assistant") {
      const t = textOf(m.content);
      if (t) msgs.push({ role: "assistant", content: t });
    }
  }
  return { msgs, lastUser };
}

const enc = new TextEncoder();
const sse = (o: unknown) => enc.encode(`data: ${JSON.stringify(o)}\n\n`);

/** Una ejecución AG-UI: bucle modelo ↔ herramientas y respuesta final en streaming SSE. */
export function runAgent(def: AgentDef, input: any, req: Request): Response {
  const threadId = input.threadId ?? "t";
  const runId = input.runId ?? crypto.randomUUID();
  const messageId = crypto.randomUUID();
  const abort = new AbortController();
  req.signal.addEventListener("abort", () => abort.abort());

  const stream = new ReadableStream({
    async start(ctrl) {
      const send = (o: unknown) => { try { ctrl.enqueue(sse(o)); } catch {} };
      const keep = setInterval(() => { try { ctrl.enqueue(enc.encode(": vivo\n\n")); } catch {} }, 10_000);
      send({ type: "RUN_STARTED", threadId, runId });
      try {
        const { msgs, lastUser } = history(input);
        const ctx: Ctx = { threadId, lastUser };
        const messages: Msg[] = [{ role: "system", content: def.system }, ...msgs];
        const byName = new Map(def.tools.map((t) => [t.name, t]));
        let final = "";
        for (let step = 0; step < 10; step++) {
          const reply = await chat(def.model, messages, def.tools, abort.signal);
          if (!reply.tool_calls?.length) { final = textOf(reply.content); break; }
          messages.push({ role: "assistant", content: reply.content ?? "", tool_calls: reply.tool_calls });
          for (const call of reply.tool_calls) {
            const tool = byName.get(call.function.name);
            let result: string;
            try {
              if (!tool) throw new Error(`herramienta desconocida: ${call.function.name}`);
              const args = call.function.arguments ? JSON.parse(call.function.arguments) : {};
              result = ok(await tool.run(args, ctx));
            } catch (e: any) {
              result = `ERROR: ${e?.message ?? e}`;
            }
            if (result.length > 12_000) result = result.slice(0, 12_000) + "\n…(recortado)";
            console.log(`[${def.id}] ${call.function.name}(${String(call.function.arguments).slice(0, 120)}) -> ${result.length} car.`);
            messages.push({ role: "tool", tool_call_id: call.id, content: result });
          }
          if (step === 9) final = "Me quedé sin pasos antes de terminar; dime si sigo.";
        }
        try { def.onFinal?.(final); } catch (e) { console.error(`[${def.id}] onFinal:`, e); }
        send({ type: "TEXT_MESSAGE_START", messageId, role: "assistant" });
        for (let i = 0; i < final.length; i += 400) send({ type: "TEXT_MESSAGE_CONTENT", messageId, delta: final.slice(i, i + 400) });
        send({ type: "TEXT_MESSAGE_END", messageId });
        send({ type: "RUN_FINISHED", threadId, runId });
      } catch (e: any) {
        if (!abort.signal.aborted) {
          console.error(`[${def.id}] fallo:`, e?.message ?? e);
          send({ type: "RUN_ERROR", message: String(e?.message ?? e).slice(0, 500) });
        }
      } finally {
        clearInterval(keep);
        try { ctrl.close(); } catch {}
      }
    },
    cancel() { abort.abort(); },
  });
  return new Response(stream, { headers: { "content-type": "text/event-stream", "cache-control": "no-store", connection: "keep-alive" } });
}

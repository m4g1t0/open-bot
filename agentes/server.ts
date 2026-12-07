// Servidor AG-UI con los tres agentes locales. Solo accesible desde este equipo; OpenBot lo alcanza como host.docker.internal:<puerto>.
//   POST /panel  /curador  /proyectos   (Authorization: Bearer <token de data/.token>)
//   GET  /health
import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { randomBytes, timingSafeEqual } from "node:crypto";
import { CONFIG, HERE, MODEL, runAgent, type AgentDef } from "./lib/core";
import { panelTools, panelSystem } from "./tools/panel";
import { curadorTools, curadorSystem, registrarFinal } from "./tools/curador";
import { proyectosTools, proyectosSystem } from "./tools/proyectos";
import { bindHosts } from "../config";

const TOKEN_FILE = `${HERE}/data/.token`;
if (!existsSync(TOKEN_FILE)) writeFileSync(TOKEN_FILE, randomBytes(24).toString("hex"), { mode: 0o600 });
const TOKEN = readFileSync(TOKEN_FILE, "utf8").trim();

const agents: Record<string, AgentDef> = {
  panel: { id: "panel", model: MODEL, system: panelSystem, tools: panelTools },
  curador: { id: "curador", model: MODEL, system: curadorSystem, tools: curadorTools, onFinal: registrarFinal },
  proyectos: { id: "proyectos", model: MODEL, system: proyectosSystem, tools: proyectosTools },
};

const authorized = (req: Request) => {
  const got = Buffer.from((req.headers.get("authorization") ?? "").replace(/^Bearer\s+/i, ""));
  const want = Buffer.from(TOKEN);
  return got.length === want.length && timingSafeEqual(got, want);
};

for (const hostname of bindHosts()) Bun.serve({
  hostname,
  port: CONFIG.puerto,
  idleTimeout: 255,
  async fetch(req) {
    const url = new URL(req.url);
    if (url.pathname === "/health") return new Response("ok");
    const name = url.pathname.split("/")[1];
    const def = agents[name];
    if (!def) return new Response("no existe", { status: 404 });
    if (!authorized(req)) return new Response("no autorizado", { status: 401 });
    const rest = url.pathname.slice(name.length + 1);
    if (req.method === "GET" && rest === "/capabilities") return Response.json({ identity: { name: def.id }, transport: { streaming: true } });
    if (req.method !== "POST" || (rest !== "" && rest !== "/")) return new Response("no existe", { status: 404 });
    let input: unknown;
    try { input = await req.json(); } catch { return new Response("JSON no válido", { status: 400 }); }
    return runAgent(def, input, req);
  },
});
console.log(`agentes en http://127.0.0.1:${CONFIG.puerto}/{${Object.keys(agents).join(",")}}`);

// Pasarela de acceso público (Tailscale Funnel) para OpenBot.
//   Funnel :443  ->  esta pasarela (127.0.0.1:8810)  ->  app :3010 y API :3001
// Solo deja pasar a UN correo de Google verificado (el configurado). Todo lo demás: login o 401/403.
// La pasarela pone ella misma la cookie de instalación de OpenBot; nunca llega al navegador de fuera.
// FUNNEL_PUBLIC_URL, cliente OAuth y correo permitido salen de config.env (o del JSON de GOOGLE_OAUTH_FILE).
//   Uso:  bun funnel-gate.ts          (servidor)
//         bun funnel-gate.ts --mint   (imprime una cookie de sesión válida, solo para pruebas locales)
import { readFileSync, writeFileSync, existsSync, chmodSync } from "node:fs";
import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import "./config";

const HERE = new URL(".", import.meta.url).pathname;
const g = process.env.GOOGLE_OAUTH_FILE ? JSON.parse(readFileSync(process.env.GOOGLE_OAUTH_FILE, "utf8")) : {};
const CLIENT_ID: string = process.env.GOOGLE_CLIENT_ID || g.google_client_id;
const CLIENT_SECRET: string = process.env.GOOGLE_CLIENT_SECRET || g.google_secreto;
const ALLOWED = String(process.env.GOOGLE_ALLOWED_EMAIL || g.google_correo || "").trim().toLowerCase();
if (!CLIENT_ID || !CLIENT_SECRET || !ALLOWED) throw new Error("Faltan GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET y GOOGLE_ALLOWED_EMAIL (o GOOGLE_OAUTH_FILE) en config.env");

const envText = readFileSync(`${HERE}repo/.env`, "utf8");
const INSTALL_TOKEN = envText.match(/^OPENBOT_INSTALL_TOKEN=(.*)$/m)?.[1]?.trim().replace(/^["']|["']$/g, "");
if (!INSTALL_TOKEN) throw new Error("Falta OPENBOT_INSTALL_TOKEN en repo/.env");

const PUBLIC = (process.env.GATE_PUBLIC_URL || process.env.FUNNEL_PUBLIC_URL || "").replace(/\/$/, "");
if (!PUBLIC) throw new Error("Falta FUNNEL_PUBLIC_URL en config.env");
const PUBLIC_HOST = new URL(PUBLIC).host;
const PUBLIC_PORT = new URL(PUBLIC).port || "443";
const PORT = Number(process.env.GATE_PORT ?? 8810);
const APP = "http://127.0.0.1:3010";
const API = "http://127.0.0.1:3001";
const LOCAL_HOST = "localhost:3010"; // el que OpenBot ya espera (TRUSTED_ORIGINS)
const LOCAL_ORIGIN = `http://${LOCAL_HOST}`;
const REDIRECT_URI = `${PUBLIC}/auth/google/callback`;
const SESSION_COOKIE = "__Host-openbot_gate";
const STATE_COOKIE = "__Host-openbot_gate_state";
const PURGE_COOKIE = "__Host-openbot_purge";
const PURGE_VERSION = "1";
const SESSION_SECONDS = 12 * 3600;

// Clave de firma propia, persistente para que las sesiones sobrevivan a un reinicio.
const KEY_FILE = `${HERE}.funnel-gate.key`;
if (!existsSync(KEY_FILE)) writeFileSync(KEY_FILE, randomBytes(32).toString("hex"), { mode: 0o600 });
chmodSync(KEY_FILE, 0o600);
const KEY = Buffer.from(readFileSync(KEY_FILE, "utf8").trim(), "hex");

const b64 = (b: Buffer | string) => Buffer.from(b).toString("base64url");
const mac = (s: string) => createHmac("sha256", KEY).update(s).digest("base64url");
const sign = (payload: string) => `${b64(payload)}.${mac(payload)}`;
function unsign(v: string | undefined): string | null {
  if (!v) return null;
  const [p, m] = v.split(".");
  if (!p || !m) return null;
  let payload: string;
  try { payload = Buffer.from(p, "base64url").toString(); } catch { return null; }
  const a = Buffer.from(mac(payload)), b = Buffer.from(m);
  return a.length === b.length && timingSafeEqual(a, b) ? payload : null;
}
const mintSession = () => sign(`${ALLOWED}|${Math.floor(Date.now() / 1000) + SESSION_SECONDS}`);
function validSession(v: string | undefined): boolean {
  const p = unsign(v);
  if (!p) return false;
  const [email, exp] = p.split("|");
  return email === ALLOWED && Number(exp) > Date.now() / 1000;
}

if (process.argv.includes("--mint")) {
  console.log(`${SESSION_COOKIE}=${mintSession()}`);
  process.exit(0);
}

function cookies(req: Request): Record<string, string> {
  const out: Record<string, string> = {};
  for (const part of (req.headers.get("cookie") ?? "").split(";")) {
    const i = part.indexOf("=");
    if (i > 0) out[part.slice(0, i).trim()] = part.slice(i + 1).trim();
  }
  return out;
}
const setCookie = (name: string, value: string, maxAge: number, path = "/") =>
  `${name}=${value}; Path=${path}; Max-Age=${maxAge}; HttpOnly; Secure; SameSite=Lax`;

// Límite sencillo de intentos de login por minuto (en memoria).
const hits: number[] = [];
function limited(): boolean {
  const now = Date.now();
  while (hits.length && now - hits[0] > 60_000) hits.shift();
  hits.push(now);
  return hits.length > 30;
}
const text = (status: number, body: string, extra: Record<string, string> = {}) =>
  new Response(body, { status, headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store", ...extra } });
const log = (...a: unknown[]) => console.log(new Date().toISOString(), ...a);

function idPayload(idToken: string): Record<string, any> | null {
  const parts = idToken.split(".");
  if (parts.length !== 3) return null;
  try { return JSON.parse(Buffer.from(parts[1], "base64url").toString()); } catch { return null; }
}

async function login(): Promise<Response> {
  const state = randomBytes(16).toString("hex");
  const q = new URLSearchParams({
    client_id: CLIENT_ID, redirect_uri: REDIRECT_URI, response_type: "code", scope: "openid email",
    state, nonce: state, login_hint: ALLOWED, prompt: "select_account",
  });
  const exp = Math.floor(Date.now() / 1000) + 600;
  return new Response(null, {
    status: 302,
    headers: {
      location: `https://accounts.google.com/o/oauth2/v2/auth?${q}`,
      "set-cookie": setCookie(STATE_COOKIE, sign(`${state}|${exp}`), 600),
      "cache-control": "no-store",
    },
  });
}

async function callback(url: URL, req: Request): Promise<Response> {
  const saved = unsign(cookies(req)[STATE_COOKIE]);
  const [state, exp] = (saved ?? "").split("|");
  const got = url.searchParams.get("state") ?? "";
  const code = url.searchParams.get("code");
  const okState = !!saved && Number(exp) > Date.now() / 1000 && state.length > 0 && state.length === got.length &&
    timingSafeEqual(Buffer.from(state), Buffer.from(got));
  const clear = setCookie(STATE_COOKIE, "", 0);
  if (!okState || !code) return text(403, "Acceso no autorizado.", { "set-cookie": clear });
  let tokens: any;
  try {
    const r = await fetch("https://oauth2.googleapis.com/token", {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ code, client_id: CLIENT_ID, client_secret: CLIENT_SECRET, redirect_uri: REDIRECT_URI, grant_type: "authorization_code" }),
      signal: AbortSignal.timeout(15_000),
    });
    tokens = await r.json();
  } catch { return text(502, "No se pudo hablar con Google.", { "set-cookie": clear }); }
  // El id_token llega directo de Google por TLS en este intercambio (OIDC Core 3.1.3.7): se validan sus campos.
  const c = typeof tokens?.id_token === "string" ? idPayload(tokens.id_token) : null;
  const email = typeof c?.email === "string" ? c.email.trim().toLowerCase() : "";
  const ok = !!c && ["https://accounts.google.com", "accounts.google.com"].includes(c.iss) && c.aud === CLIENT_ID &&
    Number(c.exp) > Date.now() / 1000 && c.email_verified === true && email === ALLOWED && c.nonce === state;
  if (!ok) {
    log("login DENEGADO", email || "(sin correo)");
    return text(403, "Acceso no autorizado.", { "set-cookie": clear });
  }
  log("login correcto");
  const headers = new Headers({ location: "/", "cache-control": "no-store" });
  headers.append("set-cookie", clear);
  headers.append("set-cookie", setCookie(SESSION_COOKIE, mintSession(), SESSION_SECONDS));
  return new Response(null, { status: 302, headers });
}

const HOP = new Set(["host", "connection", "upgrade", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer",
  "origin", "referer", "cookie", "accept-encoding", "content-length", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip", "forwarded"]);

function upstreamHeaders(req: Request): Headers {
  const h = new Headers();
  for (const [k, v] of req.headers) {
    if (HOP.has(k) || k.startsWith("tailscale-") || k.startsWith("sec-websocket-")) continue;
    h.set(k, v);
  }
  h.set("host", LOCAL_HOST);
  h.set("accept-encoding", "identity");
  if (req.headers.has("origin")) h.set("origin", LOCAL_ORIGIN);
  if (req.headers.has("referer")) h.set("referer", LOCAL_ORIGIN + "/");
  const rest = Object.entries(cookies(req))
    .filter(([k]) => k !== SESSION_COOKIE && k !== STATE_COOKIE && k !== PURGE_COOKIE && k !== "openbot_install")
    .map(([k, v]) => `${k}=${v}`);
  rest.push(`openbot_install=${INSTALL_TOKEN}`);
  h.set("cookie", rest.join("; "));
  return h;
}

const fixLocation = (v: string) => v.replace(/^https?:\/\/(localhost|127\.0\.0\.1):(3010|3001)/, PUBLIC);

async function proxy(req: Request, url: URL): Promise<Response> {
  const base = url.pathname.startsWith("/api/") ? API : APP;
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  let up: Response;
  try {
    up = await fetch(base + url.pathname + url.search, {
      method: req.method, headers: upstreamHeaders(req), body: hasBody ? req.body : undefined,
      redirect: "manual", signal: req.signal, // @ts-ignore (Bun)
      duplex: "half",
    });
  } catch (e: any) {
    return text(502, "OpenBot no responde.");
  }
  const headers = new Headers(up.headers);
  headers.delete("content-length");
  headers.delete("content-encoding");
  const loc = headers.get("location");
  if (loc) headers.set("location", fixLocation(loc));
  headers.set("x-content-type-options", "nosniff");
  headers.set("referrer-policy", "no-referrer");
  headers.set("x-frame-options", "DENY");
  const ct = headers.get("content-type") ?? "";
  if (ct.includes("text/html")) {
    // La app abre sus sockets directo al puerto de la API; por el Funnel solo existe este origen.
    const html = (await up.text()).replace(/window\.__OPENBOT_WS_PORT__=("\d+")/, `window.__OPENBOT_WS_PORT__="${PUBLIC_PORT}"`);
    headers.set("cache-control", "no-store");
    // Una sola vez por navegador: vacía la caché HTTP del origen (había respuestas guardadas con la URL de socket antigua).
    if (cookies(req)[PURGE_COOKIE] !== PURGE_VERSION) {
      headers.set("clear-site-data", '"cache"');
      headers.append("set-cookie", setCookie(PURGE_COOKIE, PURGE_VERSION, 365 * 24 * 3600));
    }
    return new Response(html, { status: up.status, headers });
  }
  if (url.pathname.startsWith("/api/")) headers.set("cache-control", "no-store");
  if (url.pathname.startsWith("/api/copilotkit") && ct.includes("json")) {
    // OpenBot anuncia el socket de Intelligence con la URL interna (ws://<host>:3010) en /info y en la respuesta de cada run/connect (realtime.clientUrl); por el Funnel debe ser wss + este origen.
    const body = (await up.text()).replace(/ws:\/\/[^"/]+(\/api\/intelligence\/)/g, `wss://${PUBLIC_HOST}$1`);
    headers.set("cache-control", "no-store");
    return new Response(body, { status: up.status, headers });
  }
  return new Response(up.body, { status: up.status, headers });
}

type WsData = { target: string; headers: Record<string, string>; protocols: string[]; up?: WebSocket; queue: (string | ArrayBuffer | Uint8Array)[] };

const server = Bun.serve<WsData>({
  hostname: "127.0.0.1",
  port: PORT,
  idleTimeout: 255,
  async fetch(req, srv) {
    const url = new URL(req.url);
    const host = req.headers.get("host") ?? "";
    if (host !== PUBLIC_HOST && host !== `127.0.0.1:${PORT}` && host !== `localhost:${PORT}`) return text(403, "Host no permitido.");

    if (url.pathname === "/auth/google/entrar") return limited() ? text(429, "Demasiados intentos.") : login();
    if (url.pathname === "/auth/google/callback") return limited() ? text(429, "Demasiados intentos.") : callback(url, req);
    if (url.pathname === "/healthz") return text(200, "ok");

    if (!validSession(cookies(req)[SESSION_COOKIE])) {
      const nav = req.method === "GET" && (req.headers.get("accept") ?? "").includes("text/html") && req.headers.get("upgrade") !== "websocket";
      return nav ? new Response(null, { status: 302, headers: { location: "/auth/google/entrar", "cache-control": "no-store" } }) : text(401, "Inicia sesión.");
    }
    // Entrada por token de OpenBot: la hace la pasarela; desde fuera no se ofrece.
    if (url.pathname.startsWith("/api/install/")) return text(404, "No existe.");
    // Anti-CSRF / anti-CSWSH: todo lo que cambia estado o abre un socket debe venir de nuestro propio origen.
    const origin = req.headers.get("origin");
    const upgrade = req.headers.get("upgrade")?.toLowerCase() === "websocket";
    if ((req.method !== "GET" && req.method !== "HEAD" && origin !== PUBLIC && origin !== `http://127.0.0.1:${PORT}`) ||
        (upgrade && origin !== PUBLIC && origin !== `http://127.0.0.1:${PORT}`)) return text(403, "Origen no permitido.");

    if (upgrade) {
      const protocols = (req.headers.get("sec-websocket-protocol") ?? "").split(",").map((s) => s.trim()).filter(Boolean);
      const base = url.pathname.startsWith("/api/") ? API : APP;
      const h = upstreamHeaders(req);
      const ok = srv.upgrade(req, {
        data: { target: base.replace("http", "ws") + url.pathname + url.search, headers: Object.fromEntries(h), protocols, queue: [] },
        headers: protocols.length ? { "sec-websocket-protocol": protocols[0] } : undefined,
      });
      return ok ? undefined : text(400, "No se pudo abrir el socket.");
    }
    return proxy(req, url);
  },
  websocket: {
    open(ws) {
      const d = ws.data;
      // @ts-ignore (opción de cabeceras propia de Bun)
      const up = new WebSocket(d.target, { headers: d.headers, protocols: d.protocols });
      up.binaryType = "arraybuffer";
      d.up = up;
      up.onopen = () => { for (const m of d.queue) up.send(m as any); d.queue = []; };
      up.onmessage = (e) => ws.send(e.data as any);
      up.onclose = () => ws.close();
      up.onerror = () => ws.close();
    },
    message(ws, m) {
      const d = ws.data;
      if (d.up && d.up.readyState === 1) d.up.send(m as any); else d.queue.push(m);
    },
    close(ws) { try { ws.data.up?.close(); } catch {} },
  },
});
log(`funnel-gate en http://127.0.0.1:${server.port} (público: ${PUBLIC}; solo ${ALLOWED.replace(/^(.).*(@.*)$/, "$1…$2")})`);

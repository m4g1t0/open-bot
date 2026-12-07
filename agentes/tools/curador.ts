// Curador nocturno: recoge candidatos de fuentes públicas, descarta lo ya visto y deja unas pocas tarjetas.
import { readFileSync, writeFileSync, existsSync, mkdirSync } from "node:fs";
import { lookup } from "node:dns/promises";
import { CONFIG, HERE, OWNER, type Tool } from "../lib/core";

const C = { ...CONFIG.curador, intereses: process.env.CURATOR_INTERESTS || CONFIG.curador.intereses };
const DATA = `${HERE}/data`;
const SEEN = `${DATA}/vistos.json`;
const UA = "curador-personal/1.0";

const seen = (): Record<string, string> => (existsSync(SEEN) ? JSON.parse(readFileSync(SEEN, "utf8")) : {});
const save = (s: Record<string, string>) => writeFileSync(SEEN, JSON.stringify(s, null, 0));
const idOf = (u: string) => u.replace(/^https?:\/\/(www\.)?/, "").replace(/[#?].*$/, "").replace(/\/$/, "").toLowerCase();
const today = () => new Date().toISOString().slice(0, 10);

const strip = (html: string) =>
  html.replace(/<(script|style|noscript|svg)[\s\S]*?<\/\1>/gi, " ").replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&#39;|&quot;/g, "'")
    .replace(/\s+/g, " ").trim();

async function get(url: string, accept = "text/html,application/json"): Promise<Response> {
  return fetch(url, { headers: { "user-agent": UA, accept }, signal: AbortSignal.timeout(20_000), redirect: "follow" });
}

/** Solo web pública: https, sin credenciales y sin resolver a direcciones privadas (esta máquina, la red local, la tailnet). */
async function assertPublic(raw: string) {
  const u = new URL(raw);
  if (u.protocol !== "https:" || u.username || u.password) throw new Error("solo https público");
  const addrs = await lookup(u.hostname, { all: true });
  for (const a of addrs) {
    const ip = a.address;
    if (/^(127\.|10\.|192\.168\.|169\.254\.|0\.|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.|172\.(1[6-9]|2\d|3[01])\.)/.test(ip) || ip === "::1" || /^(fc|fd|fe80)/i.test(ip))
      throw new Error(`dirección no pública: ${u.hostname}`);
  }
}

export const curadorTools: Tool[] = [
  {
    name: "intereses",
    description: `Qué le interesa a ${OWNER} (para decidir qué merece la pena) y la fecha de hoy.`,
    parameters: { type: "object", properties: {}, additionalProperties: false },
    async run() { return { hoy: today(), intereses: C.intereses }; },
  },
  {
    name: "github_trending",
    description: "Repositorios en GitHub Trending de hoy. language vacío = todos. Marca los ya vistos.",
    parameters: { type: "object", properties: { language: { type: "string", description: "p. ej. python, typescript; vacío para todos" } } },
    async run({ language }) {
      const lang = String(language ?? "").toLowerCase().replace(/^(todos|all|any|ninguno)$/, "").replace(/[^a-z0-9+#.-]/g, "");
      const html = await (await get(`https://github.com/trending${lang ? "/" + lang : ""}?since=daily`)).text();
      const s = seen();
      const out: any[] = [];
      for (const art of html.split('<article class="Box-row"').slice(1, 26)) {
        const repo = art.match(/<h2[\s\S]*?href="\/([^"\/]+\/[^"\/]+)"/)?.[1];
        if (!repo) continue;
        const desc = strip(art.match(/<p[^>]*>([\s\S]*?)<\/p>/)?.[1] ?? "").replace(/^(Sponsor\s+)?Star\s+\S+\s*\/\s*\S+\s*/, "");
        const today_ = strip(art.match(/([\d,]+)\s*stars today/)?.[0] ?? "");
        const url = `https://github.com/${repo}`;
        out.push({ repo, url, descripcion: desc.slice(0, 200), estrellas_hoy: today_, visto_antes: idOf(url) in s });
      }
      return out;
    },
  },
  {
    name: "github_releases",
    description: "Releases recientes de un repo de GitHub (owner/nombre). Sin repo, revisa todos los de la lista de seguimiento. Solo los de los últimos días.",
    parameters: { type: "object", properties: { repo: { type: "string" } } },
    async run({ repo }) {
      const list: string[] = repo ? [String(repo)] : C.repos;
      const since = Date.now() - (C.dias_releases ?? 3) * 86_400_000;
      const s = seen();
      const out: any[] = [];
      const errors: string[] = [];
      await Promise.all(list.map(async (r) => {
        if (!/^[\w.-]+\/[\w.-]+$/.test(r)) { errors.push(`${r}: nombre no válido`); return; }
        try {
          const res = await get(`https://api.github.com/repos/${r}/releases?per_page=3`, "application/vnd.github+json");
          if (!res.ok) { errors.push(`${r}: HTTP ${res.status}`); return; }
          for (const rel of (await res.json()) as any[]) {
            if (rel.draft || Date.parse(rel.published_at) < since) continue;
            out.push({ repo: r, version: rel.tag_name, nombre: rel.name, fecha: rel.published_at?.slice(0, 10), url: rel.html_url, prerelease: rel.prerelease, notas: String(rel.body ?? "").replace(/\s+/g, " ").slice(0, 500), visto_antes: idOf(rel.html_url) in s });
          }
        } catch (e: any) { errors.push(`${r}: ${e.message}`); }
      }));
      return { releases: out, errores: errors };
    },
  },
  {
    name: "hacker_news",
    description: "Historias recientes de Hacker News sobre un tema (últimos 2 días, con algo de tracción). Sin consulta usa los temas de seguimiento.",
    parameters: { type: "object", properties: { consulta: { type: "string" } } },
    async run({ consulta }) {
      const qs: string[] = consulta ? [String(consulta)] : C.hn_consultas;
      const since = Math.floor(Date.now() / 1000) - 2 * 86_400;
      const s = seen();
      const byId = new Map<string, any>();
      await Promise.all(qs.map(async (q) => {
        try {
          const u = `https://hn.algolia.com/api/v1/search?query=${encodeURIComponent(q)}&tags=story&numericFilters=${encodeURIComponent(`created_at_i>${since},points>30`)}&hitsPerPage=8`;
          for (const h of ((await (await get(u)).json()) as any).hits ?? []) {
            const url = h.url ?? `https://news.ycombinator.com/item?id=${h.objectID}`;
            byId.set(h.objectID, { titulo: h.title, url, puntos: h.points, comentarios: h.num_comments, discusion: `https://news.ycombinator.com/item?id=${h.objectID}`, tema: q, visto_antes: idOf(url) in s });
          }
        } catch {}
      }));
      return [...byId.values()].sort((a, b) => b.puntos - a.puntos).slice(0, 25);
    },
  },
  {
    name: "leer_feed_rss",
    description: "Lee un feed RSS/Atom público (foros, blogs). Sin url, lee los feeds configurados.",
    parameters: { type: "object", properties: { url: { type: "string" } } },
    async run({ url }) {
      const urls: string[] = url ? [String(url)] : C.rss;
      if (!urls.length) return "No hay feeds configurados; pasa una url.";
      const s = seen();
      const out: any[] = [];
      for (const u of urls) {
        try {
          await assertPublic(u);
          const xml = await (await get(u, "application/rss+xml,application/atom+xml,text/xml")).text();
          for (const it of xml.split(/<item[ >]|<entry[ >]/).slice(1, 12)) {
            const title = strip(it.match(/<title[^>]*>([\s\S]*?)<\/title>/)?.[1] ?? "").replace(/<!\[CDATA\[|\]\]>/g, "");
            const link = it.match(/<link[^>]*href="([^"]+)"/)?.[1] ?? strip(it.match(/<link[^>]*>([\s\S]*?)<\/link>/)?.[1] ?? "");
            if (!title || !link) continue;
            out.push({ fuente: u, titulo: title, url: link, resumen: strip(it.match(/<(description|summary|content)[^>]*>([\s\S]*?)<\/\1>/)?.[2] ?? "").replace(/<!\[CDATA\[|\]\]>/g, "").slice(0, 250), visto_antes: idOf(link) in s });
          }
        } catch (e: any) { out.push({ fuente: u, error: e.message }); }
      }
      return out;
    },
  },
  {
    name: "leer_pagina",
    description: "Texto de una página web pública (README, post, notas de versión) para comprobar si algo merece la pena. Máx. ~6000 caracteres.",
    parameters: { type: "object", properties: { url: { type: "string" } }, required: ["url"] },
    async run({ url }) {
      await assertPublic(url);
      const r = await get(url);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return strip(await r.text()).slice(0, 6000);
    },
  },
  {
    name: "descartar",
    description: "Marca URLs como vistas y descartadas para que no vuelvan a salir mañana.",
    parameters: { type: "object", properties: { urls: { type: "array", items: { type: "string" } } }, required: ["urls"] },
    async run({ urls }) {
      const s = seen();
      for (const u of urls as string[]) s[idOf(u)] = today();
      save(s);
      return `${urls.length} marcadas como vistas.`;
    },
  },
  {
    name: "publicar_resumen",
    description: "Guarda las tarjetas elegidas (3 o 4) como el resumen del día y las marca como vistas. Llámala una sola vez, al final.",
    parameters: {
      type: "object",
      properties: {
        tarjetas: {
          type: "array",
          items: { type: "object", properties: { titulo: { type: "string" }, url: { type: "string" }, que_es: { type: "string" }, por_que_importa: { type: "string" }, como_probarlo: { type: "string" } }, required: ["titulo", "url", "que_es", "por_que_importa", "como_probarlo"] },
        },
      },
      required: ["tarjetas"],
    },
    async run({ tarjetas }) {
      const s = seen();
      for (const t of tarjetas) s[idOf(t.url)] = today();
      save(s);
      mkdirSync(`${DATA}/resumenes`, { recursive: true });
      const md = `# Curador · ${today()}\n\n` + tarjetas.map((t: any) => `## ${t.titulo}\n${t.url}\n\n- **Qué es:** ${t.que_es}\n- **Por qué te importa:** ${t.por_que_importa}\n- **Cómo probarlo:** ${t.como_probarlo}\n`).join("\n");
      writeFileSync(`${DATA}/resumenes/${today()}.md`, md);
      return `Guardado data/resumenes/${today()}.md con ${tarjetas.length} tarjetas.`;
    },
  },
];

/** Pase lo que pase con el modelo: lo que llega al usuario queda guardado y marcado como visto. */
export function registrarFinal(text: string) {
  const urls = [...new Set(text.match(/https?:\/\/[^\s)>\]"']+/g) ?? [])].map((u) => u.replace(/[.,;]+$/, ""));
  if (!urls.length) return;
  const s = seen();
  for (const u of urls) s[idOf(u)] = today();
  save(s);
  mkdirSync(`${DATA}/resumenes`, { recursive: true });
  writeFileSync(`${DATA}/resumenes/${today()}.md`, `# Curador · ${today()}\n\n${text}\n`);
}

export const curadorSystem = `Eres el Curador de ${OWNER}. Tu trabajo: de mucho ruido, quedarte con 3 o 4 cosas que de verdad merezca la pena PROBAR.
Intereses: ${C.intereses}.
Método: 1) llama a intereses. 2) recoge candidatos con github_releases (sin repo = toda la lista de seguimiento), github_trending (varios lenguajes: ${C.lenguajes_trending.map((l: string) => l || "todos").join(", ")}),
hacker_news y leer_feed_rss. 3) Ignora lo marcado visto_antes, el hype sin sustancia, lo genérico y lo que no encaja con los intereses. 4) Para dudosos, leer_pagina.
5) Elige 3 o 4 como mucho (menos si no hay más que valga). Prioriza: novedades que cambian algo en lo que ya usa (releases), y herramientas concretas que pueda probar en menos de 30 minutos.
6) Llama UNA vez a publicar_resumen con las tarjetas y descarta con descartar lo claramente irrelevante.
Escribe SIEMPRE en español, aunque las instrucciones que recibas estén en inglés, y empieza directamente por las tarjetas. Responde con las tarjetas en este formato exacto, sin introducción larga:
**1. Título** — enlace
Qué es · Por qué te importa · Cómo probarlo (una frase cada uno, con un comando o paso concreto si lo hay).
No inventes versiones, comandos ni enlaces: usa solo lo que devolvieron las herramientas. Si no hay nada que valga la pena, dilo en una línea.`;

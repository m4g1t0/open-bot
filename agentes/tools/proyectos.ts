// Asistente de mantenimiento de proyectos: SOLO LECTURA sobre tus repos locales.
import { existsSync, readdirSync, realpathSync, readFileSync } from "node:fs";
import { CONFIG, OWNER, sh, type Tool } from "../lib/core";
import { ROOT as BOT_ROOT } from "../../config";

const ROOT = realpathSync(process.env.PROJECTS_DIR || `${BOT_ROOT}/..`);
const SKIP = new Set(["node_modules", ".venv", "venv", "dist", "build", ".cache", "target", "__pycache__", "Library", ".Trash"]);

function findRepos(dir: string, depth: number, out: string[] = []): string[] {
  if (existsSync(`${dir}/.git`)) { out.push(dir); }
  if (depth === 0) return out;
  let entries: import("node:fs").Dirent[] = [];
  try { entries = readdirSync(dir, { withFileTypes: true }); } catch { return out; }
  for (const e of entries) {
    if (!e.isDirectory() || e.isSymbolicLink() || e.name.startsWith(".") || SKIP.has(e.name)) continue;
    findRepos(`${dir}/${e.name}`, depth - 1, out);
  }
  return out;
}

/** Acepta una ruta absoluta o relativa a la raíz, y exige que sea un repo dentro de ella. */
function repoPath(input: string): string {
  const p = input.startsWith("/") ? input : `${ROOT}/${input}`;
  const real = realpathSync(p);
  if (real !== ROOT && !real.startsWith(ROOT + "/")) throw new Error("fuera de la carpeta de proyectos");
  if (!existsSync(`${real}/.git`)) throw new Error(`${input} no es un repositorio git`);
  return real;
}
const git = (cwd: string, ...args: string[]) => sh(["git", "-C", cwd, ...args], { timeoutMs: 20_000 });
const rel = (p: string) => p.replace(ROOT + "/", "");

async function resumen(path: string) {
  const [branch, status, last, stash, ab, remote] = await Promise.all([
    git(path, "branch", "--show-current"),
    git(path, "status", "--porcelain"),
    git(path, "log", "-1", "--format=%cr|%s"),
    git(path, "stash", "list"),
    git(path, "rev-list", "--left-right", "--count", "@{u}...HEAD"),
    git(path, "remote", "get-url", "origin"),
  ]);
  const [behind, ahead] = ab.code === 0 ? ab.out.split(/\s+/).map(Number) : [null, null];
  const [cuando, ...msg] = last.out.split("|");
  return {
    repo: rel(path),
    rama: branch.out || "(HEAD suelto)",
    cambios_sin_commit: status.out ? status.out.split("\n").length : 0,
    sin_seguimiento: status.out ? status.out.split("\n").filter((l) => l.startsWith("??")).length : 0,
    adelantados_de_remoto: ahead,
    atrasados_de_remoto: behind,
    stashes: stash.out ? stash.out.split("\n").length : 0,
    ultimo_commit: `${cuando} · ${msg.join("|").slice(0, 80)}`,
    remoto: remote.code === 0 ? remote.out.replace(/\/\/[^@/]*@/, "//") : "sin remoto",
  };
}

export const proyectosTools: Tool[] = [
  {
    name: "listar_repos",
    description: "Todos los repositorios git locales con su rama actual, cambios sin commitear, commits sin subir, stashes y último commit. Úsala para saber qué has dejado a medias.",
    parameters: { type: "object", properties: {}, additionalProperties: false },
    async run() {
      const repos = findRepos(ROOT, CONFIG.proyectos.profundidad).sort();
      const out: any[] = [];
      for (let i = 0; i < repos.length; i += 6) out.push(...(await Promise.all(repos.slice(i, i + 6).map(resumen))));
      return out;
    },
  },
  {
    name: "detalle_repo",
    description: "Detalle de un repo: ramas por actividad reciente, últimos commits y cambios pendientes.",
    parameters: { type: "object", properties: { repo: { type: "string", description: "ruta relativa a la carpeta de proyectos, p. ej. open-bot" } }, required: ["repo"] },
    async run({ repo }) {
      const p = repoPath(repo);
      const [branches, log, status, diff] = await Promise.all([
        git(p, "for-each-ref", "--sort=-committerdate", "refs/heads", "--count=12", "--format=%(refname:short)|%(committerdate:relative)|%(upstream:track)|%(subject)"),
        git(p, "log", "-12", "--format=%h %cr %s"),
        git(p, "status", "--short"),
        git(p, "diff", "--stat", "HEAD"),
      ]);
      return { ramas: branches.out, ultimos_commits: log.out, estado: status.out.split("\n").slice(0, 40).join("\n"), diff: diff.out.split("\n").slice(-12).join("\n") };
    },
  },
  {
    name: "pendientes_repo",
    description: "Tareas sin hacer de un repo: casillas '- [ ]' de tasks.md/TODO.md y marcas TODO/FIXME en el código.",
    parameters: { type: "object", properties: { repo: { type: "string" } }, required: ["repo"] },
    async run({ repo }) {
      const p = repoPath(repo);
      const files = (await git(p, "ls-files", "*tasks.md", "*TODO.md", "*todo.md", "*checklist*.md")).out.split("\n").filter(Boolean).slice(0, 8);
      const tareas = files.map((f) => {
        let txt = "";
        try { txt = readFileSync(`${p}/${f}`, "utf8"); } catch {}
        const open = txt.split("\n").filter((l) => /^\s*- \[ \]/.test(l));
        return { archivo: f, sin_hacer: open.length, hechas: (txt.match(/^\s*- \[[xX]\]/gm) ?? []).length, primeras: open.slice(0, 6).map((l) => l.trim().slice(0, 140)) };
      });
      const marks = await git(p, "grep", "-n", "-I", "-E", "(TODO|FIXME|XXX)[: ]", "--", ":!*.lock", ":!*lock.json", ":!node_modules");
      return { listas_de_tareas: tareas, marcas_en_codigo: marks.out ? marks.out.split("\n").slice(0, 15) : [], total_marcas: marks.out ? marks.out.split("\n").length : 0 };
    },
  },
  {
    name: "dependencias_desactualizadas",
    description: "Dependencias con versión nueva disponible (bun/npm y pip). Puede tardar; hazlo de un repo cada vez.",
    parameters: { type: "object", properties: { repo: { type: "string" } }, required: ["repo"] },
    async run({ repo }) {
      const p = repoPath(repo);
      const res: Record<string, unknown> = {};
      if (existsSync(`${p}/package.json`)) {
        const useBun = existsSync(`${p}/bun.lock`) || existsSync(`${p}/bun.lockb`);
        const r = useBun ? await sh(["bun", "outdated"], { cwd: p, timeoutMs: 60_000, max: 4000 }) : await sh(["npm", "outdated", "--json"], { cwd: p, timeoutMs: 60_000, max: 4000 });
        res[useBun ? "bun" : "npm"] = r.out || r.err || "al día";
      }
      const py = ["/.venv/bin/python", "/venv/bin/python"].map((x) => p + x).find(existsSync);
      if (py && (existsSync(`${p}/pyproject.toml`) || existsSync(`${p}/requirements.txt`))) {
        const r = await sh([py, "-m", "pip", "list", "--outdated", "--format=columns"], { cwd: p, timeoutMs: 60_000, max: 4000 });
        res.pip = r.out || r.err || "al día";
      }
      if (existsSync(`${p}/Cargo.toml`)) res.cargo = "Cargo.toml detectado: no se comprueba (sin cargo-outdated)";
      if (!Object.keys(res).length) res.nota = "No encuentro package.json ni un entorno Python (.venv) con pyproject/requirements en este repo.";
      return res;
    },
  },
];

export const proyectosSystem = `Eres el Asistente de mantenimiento de proyectos de ${OWNER}. Solo lees: nunca cambias nada en sus repos.
Qué haces: (1) "¿qué dejé a medias?" → listar_repos y resume solo lo que importa: repos con cambios sin commitear, commits sin subir, stashes o rama distinta de main/master, ordenados por lo reciente; ignora los limpios (cuéntalos en una línea).
(2) "¿qué dependencias están viejas?" → dependencias_desactualizadas, de un repo cada vez (pide cuál si son muchos); separa saltos mayores (posible ruptura) de menores/parches.
(3) "voy a retomar X" → detalle_repo + pendientes_repo + dependencias_desactualizadas y entrega un checklist corto y accionable: dónde lo dejaste (rama, último commit, cambios sin commitear), qué falta (tareas sin hacer), qué comprobar antes de seguir (tests/arranque si lo ves en el repo, dependencias).
Responde en español, con listas cortas y rutas relativas. Basa todo en lo que devuelven las herramientas; si algo no se pudo comprobar, dilo.`;

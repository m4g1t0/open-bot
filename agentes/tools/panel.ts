// Panel de control de la máquina. Lectura libre; todo lo que cambia algo pide el código de confirmación.
import { readdirSync, lstatSync, accessSync, constants } from "node:fs";
import { CONFIG, ENV, HERE, OWNER, sh, needsConfirm, type Tool } from "../lib/core";
import { ROOT, lmsBin } from "../../config";
import { existsSync } from "node:fs";

const P = CONFIG.panel;
const MAC = process.platform === "darwin";
const LM = process.env.LM_STUDIO_URL || "http://127.0.0.1:1234/v1";
const TS = [process.env.TAILSCALE_BIN, "/Applications/Tailscale.app/Contents/MacOS/Tailscale", Bun.which("tailscale"), "/mnt/c/Program Files/Tailscale/tailscale.exe"].find((p) => p && existsSync(p));
const none = { type: "object", properties: {}, additionalProperties: false };
const gb = (b: number) => +(b / 1024 ** 3).toFixed(1);

async function containers() {
  const r = await sh(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Status}}\t{{.Image}}"], { max: 40_000 });
  if (r.code !== 0) throw new Error(`docker no responde: ${r.err || r.out}`);
  return r.out.split("\n").filter(Boolean).map((l) => {
    const [Names, Status, Image] = l.split("\t");
    return { Names, Status, Image } as Record<string, string>;
  });
}
const restartable = (name: string) => name.startsWith("repo-") || (P.contenedores_extra as string[]).includes(name);

function acciones(): Record<string, string> {
  const dir = `${HERE}/acciones`;
  const out: Record<string, string> = {};
  for (const f of readdirSync(dir)) {
    const p = `${dir}/${f}`;
    try {
      const st = lstatSync(p); // lstat: no se siguen enlaces simbólicos
      if (!st.isFile()) continue;
      accessSync(p, constants.X_OK);
      out[f.replace(/\.[^.]+$/, "")] = p;
    } catch {}
  }
  for (const [k, v] of Object.entries<any>(P.scripts)) out[k] = `${ROOT}/${v.path}`;
  return out;
}

export const panelTools: Tool[] = [
  {
    name: "resumen_sistema",
    description: "Memoria, carga, disco y los procesos que más memoria y CPU consumen ahora mismo.",
    parameters: none,
    async run() {
      const rows = (t: string) =>
        t.split("\n").slice(0, 8).map((l) => {
          const m = l.trim().match(/^(\d+)\s+([\d.]+)\s+(\d+)\s+(.*)$/);
          return m ? { pid: +m[1], cpu: +m[2], ram_gb: +(+m[3] / 1024 ** 2).toFixed(2), proceso: m[4].split("/").slice(-1)[0] } : l;
        });
      if (!MAC) {
        const [mem, top, topMem, df, up] = await Promise.all([
          sh(["cat", "/proc/meminfo"]),
          sh(["ps", "-eo", "pid=,pcpu=,rss=,comm=", "--sort=-pcpu"], { max: 40_000 }),
          sh(["ps", "-eo", "pid=,pcpu=,rss=,comm=", "--sort=-rss"], { max: 40_000 }),
          sh(["df", "-h", "/"]),
          sh(["uptime"]),
        ]);
        const kb = (k: string) => Number(mem.out.match(new RegExp(`${k}:\\s+(\\d+)`))?.[1] ?? 0);
        return {
          nota: "Datos de Linux (en Windows, solo lo que ve WSL, no todo el equipo).",
          ram_total_gb: +(kb("MemTotal") / 1024 ** 2).toFixed(1),
          ram_disponible_gb: +(kb("MemAvailable") / 1024 ** 2).toFixed(1),
          carga: up.out.replace(/^.*load averages?:/, "").trim(),
          disco: df.out.split("\n")[1],
          top_cpu: rows(top.out),
          top_memoria: rows(topMem.out),
        };
      }
      const [mem, vm, top, topMem, df, up, pressure] = await Promise.all([
        sh(["sysctl", "-n", "hw.memsize"]),
        sh(["vm_stat"]),
        sh(["ps", "-Ao", "pid=,pcpu=,rss=,comm=", "-r"]),
        sh(["ps", "-Ao", "pid=,pcpu=,rss=,comm=", "-m"]),
        sh(["df", "-h", "/"]),
        sh(["uptime"]),
        sh(["memory_pressure", "-Q"]),
      ]);
      const page = Number(vm.out.match(/page size of (\d+)/)?.[1] ?? 16384);
      const pages = (k: string) => Number(vm.out.match(new RegExp(`${k}:\\s+(\\d+)`))?.[1] ?? 0) * page;
      return {
        ram_total_gb: gb(Number(mem.out)),
        ram_libre_gb: gb(pages("Pages free") + pages("Pages inactive")),
        ram_activa_gb: gb(pages("Pages active")),
        ram_cableada_gb: gb(pages("Pages wired down")),
        ram_comprimida_gb: gb(pages("Pages occupied by compressor")),
        presion_memoria: pressure.out.split("\n").pop(),
        carga: up.out.replace(/^.*load averages?:/, "").trim(),
        disco: df.out.split("\n")[1],
        top_cpu: rows(top.out),
        top_memoria: rows(topMem.out),
      };
    },
  },
  {
    name: "estado_gpu",
    description: "Uso de la GPU (Apple Silicon o NVIDIA): utilización y memoria en uso, y modelos cargados.",
    parameters: none,
    async run() {
      const lms = await sh([lmsBin(), "ps"]).catch(() => ({ out: "no encuentro lms" }));
      if (!MAC) {
        const r = await sh(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total", "--format=csv"]).catch(() => null);
        return { gpu: r?.code === 0 ? r.out : "no disponible (sin nvidia-smi)", modelos_cargados_en_lm_studio: lms.out };
      }
      const r = await sh(["ioreg", "-r", "-d", "1", "-c", "IOAccelerator"]);
      const num = (k: string) => Number(r.out.match(new RegExp(`"${k}"=(\\d+)`))?.[1]);
      const util = num("Device Utilization %");
      const mem = num("In use system memory");
      return {
        gpu_utilizacion_pct: Number.isFinite(util) ? util : "no disponible",
        gpu_memoria_en_uso_gb: Number.isFinite(mem) ? gb(mem) : "no disponible",
        modelos_cargados_en_lm_studio: lms.out,
      };
    },
  },
  {
    name: "docker_contenedores",
    description: "Lista todos los contenedores Docker con su estado y el consumo actual de CPU/RAM de los que corren.",
    parameters: none,
    async run() {
      const [list, stats] = await Promise.all([containers(), sh(["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"], { timeoutMs: 30_000, max: 40_000 })]);
      const st = new Map(stats.out.split("\n").filter(Boolean).map((l) => { const [n, c, m] = l.split("\t"); return [n, { CPUPerc: c, MemUsage: m }]; }));
      return list.map((c) => ({ nombre: c.Names, estado: c.Status, imagen: c.Image, cpu: st.get(c.Names)?.CPUPerc, ram: st.get(c.Names)?.MemUsage, reiniciable: restartable(c.Names) }));
    },
  },
  {
    name: "docker_logs",
    description: "Últimas líneas del log de un contenedor Docker.",
    parameters: { type: "object", properties: { nombre: { type: "string" }, lineas: { type: "integer", description: "1-200, por defecto 60" } }, required: ["nombre"] },
    async run({ nombre, lineas }) {
      const known = (await containers()).map((c) => c.Names);
      if (!known.includes(nombre)) throw new Error(`no existe el contenedor ${nombre}. Hay: ${known.join(", ")}`);
      const r = await sh(["docker", "logs", "--tail", String(Math.min(Math.max(+lineas || 60, 1), 200)), nombre]);
      return (r.out + "\n" + r.err).trim();
    },
  },
  {
    name: "estado_servicios",
    description: "Comprueba si responden LM Studio, el enrutador de modelos, la pasarela del Funnel, OpenBot (app y API) y los agentes.",
    parameters: none,
    async run() {
      const check = async (nombre: string, url: string) => {
        const t = Date.now();
        try {
          const r = await fetch(url, { signal: AbortSignal.timeout(4000) });
          return { nombre, ok: r.status < 500, http: r.status, ms: Date.now() - t };
        } catch (e: any) {
          return { nombre, ok: false, error: String(e.message ?? e).slice(0, 80) };
        }
      };
      const ts = TS ? await sh([TS, "funnel", "status"]) : { out: "sin Tailscale" };
      return {
        servicios: await Promise.all([
          check("lm-studio", `${LM}/models`),
          check("router-modelos", "http://127.0.0.1:1235/v1/models"),
          ...(process.env.FUNNEL_PUBLIC_URL ? [check("funnel-gate", "http://127.0.0.1:8810/healthz")] : []),
          check("openbot-app", "http://127.0.0.1:3010/"),
          check("openbot-api", "http://127.0.0.1:3001/api/copilotkit/info"),
          check("agentes", `http://127.0.0.1:${CONFIG.puerto}/health`),
        ]),
        funnel: ts.out.split("\n").slice(0, 4).join(" "),
      };
    },
  },
  {
    name: "acciones_disponibles",
    description: "Lista lo que puede reiniciar o lanzar este panel: contenedores, servicios, scripts propios y procesos.",
    parameters: none,
    async run() {
      return {
        contenedores_reiniciables: (await containers()).map((c) => c.Names).filter(restartable),
        servicios: Object.keys(P.servicios),
        scripts: Object.keys(acciones()),
      };
    },
  },
  // ───────── con confirmación ─────────
  {
    name: "reiniciar_contenedor",
    description: "Reinicia un contenedor Docker (solo los de OpenBot, 'repo-*', o los listados en la configuración). Pide confirmación al usuario.",
    parameters: { type: "object", properties: { nombre: { type: "string" } }, required: ["nombre"] },
    async run({ nombre }, ctx) {
      if (!restartable(nombre)) throw new Error(`${nombre} no está en la lista de contenedores reiniciables`);
      const known = (await containers()).map((c) => c.Names);
      if (!known.includes(nombre)) throw new Error(`no existe ${nombre}`);
      const need = needsConfirm(ctx, "reiniciar_contenedor", { nombre }, `reiniciar el contenedor Docker ${nombre}`);
      if (need) return need;
      const r = await sh(["docker", "restart", nombre], { timeoutMs: 90_000 });
      return r.code === 0 ? `Reiniciado ${nombre}.` : `Falló: ${r.err || r.out}`;
    },
  },
  {
    name: "reiniciar_servicio",
    description: `Reinicia un servicio local de la lista (${Object.keys(P.servicios).join(", ")}). Pide confirmación al usuario.`,
    parameters: { type: "object", properties: { nombre: { type: "string", enum: Object.keys(P.servicios) } }, required: ["nombre"] },
    async run({ nombre }, ctx) {
      const s = P.servicios[nombre];
      if (!s) throw new Error(`servicio desconocido: ${nombre}`);
      const need = needsConfirm(ctx, "reiniciar_servicio", { nombre }, `parar y volver a arrancar el servicio ${nombre}`);
      if (need) return need;
      await sh(["pkill", "-f", s.match]);
      const cwd = s.cwd ?? ROOT;
      await Bun.sleep(1000);
      Bun.spawn(["/bin/sh", "-c", `exec nohup ${s.cmd.map((c: string) => `'${c}'`).join(" ")} >>'${cwd}/${s.log}' 2>&1 </dev/null`], { cwd, env: ENV, stdio: ["ignore", "ignore", "ignore"] }).unref();
      await Bun.sleep(2500);
      const alive = (await sh(["pgrep", "-f", s.match])).out;
      return alive ? `Servicio ${nombre} en marcha (pid ${alive.split("\n")[0]}).` : `${nombre} no arrancó; revisa ${s.log}.`;
    },
  },
  {
    name: "descargar_modelos",
    description: "Descarga de memoria todos los modelos cargados en LM Studio (libera RAM/GPU). Pide confirmación.",
    parameters: none,
    async run(_a, ctx) {
      const need = needsConfirm(ctx, "descargar_modelos", {}, "descargar todos los modelos de LM Studio de la memoria");
      if (need) return need;
      const r = await sh([lmsBin(), "unload", "--all"], { timeoutMs: 60_000 });
      return r.out || r.err || "Hecho.";
    },
  },
  {
    name: "terminar_proceso",
    description: "Envía SIGTERM (cierre normal) a un proceso del usuario por su pid. No toca procesos de otros usuarios ni del sistema. Pide confirmación.",
    parameters: { type: "object", properties: { pid: { type: "integer" } }, required: ["pid"] },
    async run({ pid }, ctx) {
      if (!Number.isInteger(pid) || pid <= 1) throw new Error("pid no válido");
      if (pid === process.pid || pid === process.ppid) throw new Error("ese es este mismo servidor");
      const info = await sh(["ps", "-o", "user=,comm=", "-p", String(pid)]);
      if (!info.out) throw new Error(`no existe el pid ${pid}`);
      const [user, ...rest] = info.out.trim().split(/\s+/);
      const comm = rest.join(" ");
      if (user !== process.env.USER) throw new Error(`el proceso ${pid} es de ${user}, no tuyo`);
      if (/\/(Finder|loginwindow|WindowServer|launchd|Dock|SystemUIServer)$/.test(comm)) throw new Error(`${comm} es del sistema`);
      const need = needsConfirm(ctx, "terminar_proceso", { pid }, `cerrar el proceso ${pid} (${comm.split("/").pop()})`);
      if (need) return need;
      process.kill(pid, "SIGTERM");
      await Bun.sleep(1500);
      const still = (await sh(["ps", "-p", String(pid)])).code === 0;
      return still ? `Enviado SIGTERM a ${pid}; sigue vivo (puede tardar en cerrar).` : `Proceso ${pid} cerrado.`;
    },
  },
  {
    name: "lanzar_script",
    description: "Ejecuta uno de los scripts propios permitidos (ver acciones_disponibles). Pide confirmación al usuario.",
    parameters: { type: "object", properties: { nombre: { type: "string" } }, required: ["nombre"] },
    async run({ nombre }, ctx) {
      const lista = acciones();
      const path = lista[nombre];
      if (!path) throw new Error(`no existe el script ${nombre}. Hay: ${Object.keys(lista).join(", ")}`);
      const need = needsConfirm(ctx, "lanzar_script", { nombre }, `ejecutar el script ${nombre} (${path})`);
      if (need) return need;
      const r = await sh([path], { timeoutMs: 120_000, cwd: HERE });
      return `código de salida ${r.code}\n${r.out}\n${r.err}`.trim();
    },
  },
];

export const panelSystem = `Eres el Panel de control del equipo de ${OWNER}. Respondes en español, breve y concreto, con cifras.
Tienes herramientas reales sobre esta máquina: úsalas en vez de suponer. Para "¿qué se come la RAM/GPU?" usa resumen_sistema y estado_gpu;
para Docker, docker_contenedores y docker_logs; para ver si todo vive, estado_servicios.
Las acciones que cambian algo (reiniciar, cerrar un proceso, lanzar un script, descargar modelos) están protegidas:
llámalas, y si la herramienta devuelve que necesita confirmación, explica al usuario qué va a pasar y pídele que escriba el código que te indica.
Nunca inventes ni adivines un código; solo lo escribe el usuario. Haz una acción cada vez y comprueba el resultado después.
Si algo no está en tus herramientas, dilo: no ejecutas comandos arbitrarios.`;

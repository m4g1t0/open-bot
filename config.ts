// Carga config.env en process.env (lo que ya venga del entorno manda) y reúne lo que depende del sistema.
import { readFileSync, existsSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { homedir } from "node:os";

export const ROOT = new URL(".", import.meta.url).pathname.replace(/\/$/, "");

/** Lee un archivo CLAVE=valor (admite comillas, finales de línea de Windows, ~/ y $HOME). */
export function readEnvFile(path: string): Record<string, string> {
  const out: Record<string, string> = {};
  if (!existsSync(path)) return out;
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Z0-9_]+)=(.*)$/);
    if (!m) continue;
    const v = m[2].trim().replace(/^["']|["']$/g, "").replace(/^~\//, `${homedir()}/`).replaceAll("$HOME", homedir());
    if (v) out[m[1]] = v;
  }
  return out;
}
for (const [k, v] of Object.entries(readEnvFile(`${ROOT}/config.env`))) process.env[k] ||= v;

/** Ruta del CLI de LM Studio: la configurada, la normal o, desde WSL, el lms.exe de Windows. */
export function lmsBin(): string {
  if (process.env.LMS_BIN) return process.env.LMS_BIN;
  const own = `${homedir()}/.lmstudio/bin/lms`;
  if (existsSync(own)) return own;
  const win = spawnSync("sh", ["-c", "ls /mnt/c/Users/*/.lmstudio/bin/lms.exe 2>/dev/null | head -1"]).stdout?.toString().trim();
  return win || "lms";
}

/**
 * Direcciones donde escuchar. Siempre loopback; con Docker Engine en Linux/WSL, además la del puente de Docker,
 * que es a donde llega "host.docker.internal" desde los contenedores. Nunca la red local.
 */
export function bindHosts(): string[] {
  const hosts = ["127.0.0.1"];
  if (process.platform === "linux") {
    const ip = spawnSync("ip", ["-4", "-o", "addr", "show", "docker0"]).stdout?.toString().match(/inet ([\d.]+)\//)?.[1];
    if (ip) hosts.push(ip);
  }
  return hosts;
}

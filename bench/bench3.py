#!/usr/bin/env python3
"""Benchmark agéntico multi-turno: el modelo recibe RUTAS y usa herramientas (read_document, python).
Uso: bench3.py <model-id> <salida.json>   (muestreo por entorno: TEMP TOP_P TOP_K MAXT)"""
import json, sys, time, re, os, subprocess, tempfile, shutil, urllib.request

MODEL, OUT = sys.argv[1], sys.argv[2]
URL = os.environ.get("URL", "http://127.0.0.1:1234/v1/chat/completions")
HERE = os.getcwd()
WORK = os.path.realpath(tempfile.mkdtemp(prefix="bench3-"))
shutil.copy("creator-studio.csv", WORK); shutil.copy("brief.txt", WORK)
CSV_PATH = f"{WORK}/creator-studio.csv"; PDF_PATH = f"{WORK}/brief.pdf"

TOOLS = [
    {"type": "function", "function": {"name": "read_document", "description": "Lee un archivo (csv, txt, pdf) y devuelve su texto.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "python", "description": "Ejecuta código Python 3 (sin red) y devuelve stdout. Usa print() para ver resultados. Solo librería estándar.",
     "parameters": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}}},
]
PROFILE = f'(version 1)(allow default)(deny network*)(deny file-write* (require-not (subpath "{WORK}")))'

def run_tool(name, args):
    try:
        if name == "read_document":
            p = args["path"]
            if p.endswith(".pdf"):
                return open(f"{WORK}/brief.txt").read()
            return open(p).read()[:60000] if os.path.realpath(p).startswith(os.path.realpath(WORK)) else "ERROR: ruta no permitida"
        if name == "python":
            r = subprocess.run(["sandbox-exec", "-p", PROFILE, "python3", "-I", "-c", args["code"]], cwd=WORK, capture_output=True, text=True, timeout=30)
            return (r.stdout + r.stderr)[:4000] or "(sin salida)"
        return f"ERROR: herramienta desconocida {name}"
    except Exception as e:
        return f"ERROR: {e}"

def call(messages):
    body = {"model": MODEL, "messages": messages, "tools": TOOLS, "max_tokens": int(os.environ.get("MAXT", 8000)),
            "temperature": float(os.environ.get("TEMP", 0.7)), "top_p": float(os.environ.get("TOP_P", 0.9)), "top_k": int(os.environ.get("TOP_K", 20)),
            "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"content-type": "application/json"})
    t0 = time.time(); content = ""; usage = None; tcalls = {}
    with urllib.request.urlopen(req, timeout=900) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data:") or line.endswith("[DONE]"):
                continue
            d = json.loads(line[5:])
            if d.get("usage"): usage = d["usage"]
            for ch in d.get("choices", []):
                dl = ch.get("delta", {})
                if dl.get("content"): content += dl["content"]
                for tc in dl.get("tool_calls") or []:
                    e = tcalls.setdefault(tc["index"], {"id": tc.get("id") or f"call_{len(tcalls)}", "name": "", "args": ""})
                    e["name"] += tc.get("function", {}).get("name") or ""
                    e["args"] += tc.get("function", {}).get("arguments") or ""
    return content, [tcalls[k] for k in sorted(tcalls)], usage or {}, time.time() - t0

def has_num(c, n):
    return (re.search(rf"(?<![\d.,]){str(n)[:-3]}[.,]?{str(n)[-3:]}(?![\d])", c) is not None) if n >= 1000 else (re.search(rf"(?<![\d.,]){n}(?![\d])", c) is not None)
def flat(s): return re.sub(r"[\s.,]", "", s.lower())

SYSTEM = "Eres un asistente de un estudio creativo con acceso a herramientas (read_document y python). Responde siempre en español, de forma clara y breve. Si necesitas datos de un archivo, léelo con las herramientas en vez de adivinar; para cálculos sobre datos usa python."
msgs = [{"role": "system", "content": SYSTEM}]
log = []; state = {}

def turn(name, user, grade):
    msgs.append({"role": "user", "content": user})
    t0 = time.time(); ptoks = ctoks = 0; ncalls = 0; nerr = 0; final = ""
    for _ in range(10):
        content, calls, usage, dt = call(msgs)
        ptoks = usage.get("prompt_tokens", ptoks); ctoks += usage.get("completion_tokens", 0)
        if not calls:
            final = content; msgs.append({"role": "assistant", "content": content}); break
        msgs.append({"role": "assistant", "content": content or None, "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["args"] or "{}"}} for c in calls]})
        for c in calls:
            ncalls += 1
            try:
                out = run_tool(c["name"], json.loads(c["args"] or "{}"))
            except Exception as e:
                out = f"ERROR argumentos inválidos: {e}"
            if out.startswith("ERROR") or "Traceback" in out: nerr += 1
            msgs.append({"role": "tool", "tool_call_id": c["id"], "content": out})
    else:
        final = final or "(sin respuesta final tras 10 rondas)"
    checks = grade(final)
    log.append({"turn": name, "checks": checks, "passed": sum(checks.values()), "total": len(checks), "prompt_tokens": ptoks, "completion_tokens": ctoks,
                "total_s": time.time() - t0, "tool_calls": ncalls, "tool_errors": nerr, "answer": final[:900]})
    state[name] = final

turn("1 CSV totales", f"Tengo un export de Creator Studio en {CSV_PATH} (columnas hour,date,messages,images,videos,packs,unique_users,new_users,new_followers,new_likes, una fila por hora). Dame los totales de messages, images, videos y packs de todo el periodo y el día con más mensajes (con su cifra).",
     lambda c: {"messages=5293": has_num(c, 5293), "images=288": has_num(c, 288), "videos=4": has_num(c, 4), "packs=33": has_num(c, 33), "día 13-nov": ("13" in c and "nov" in c.lower()) or "2026-11-13" in c, "471": has_num(c, 471)})
turn("2 CSV hora/usuarios", "Del mismo CSV: ¿en qué hora UTC se concentra más actividad de mensajes (sumando todos los días) y cuántos mensajes suma esa hora? Y ¿cuántos usuarios nuevos (new_users) hubo el 13 de noviembre?",
     lambda c: {"hora 23": re.search(r"\b23\b", c) is not None, "602": has_num(c, 602), "30 nuevos": has_num(c, 30)})
turn("3 PDF resumen", f"Ahora lee el brief de campaña en {PDF_PATH} y resúmelo en 5 puntos.",
     lambda c: (lambda l: {"FARO-7": "faro-7" in l, "paleta": ("1f6f8b" in l or "azul faro" in l or "arena" in l), "3:4": "3:4" in l, "prohibiciones": sum(k in l for k in ("texto", "logotipo", "manos", "rostro")) >= 2, "tuteo/tono": ("tutea" in l or "tono" in l or "cercano" in l)})(c.lower()))
def g4(c):
    l = c.lower()
    lines = [x.strip() for x in c.splitlines() if re.match(r"^\s*(\d+[.)]|\*\*?prompt|prompt)", x.strip(), re.I) and len(x.strip()) > 50]
    state["prompts"] = lines
    return {"3 prompts": len(lines) == 3, "3:4 en todos": (len(lines) > 0 and all("3:4" in p for p in lines)) or l.count("3:4") >= 3,
            "paleta del brief": sum(k in l for k in ("1f6f8b", "e8d5b0", "f2766b", "d9dee3", "sand", "coral", "teal", "mist", "fog")) >= 2,
            "sin texto/manos/logos": any(k in l for k in ("no text", "without text", "no hands", "no logos", "no logo", "no watermark", "negative")),
            "sin negro puro": "#000000" not in l and "pure black" not in l}
turn("4 prompts imagen", "Crea 3 prompts de imagen en inglés (uno por línea, numerados 1, 2 y 3) para ilustraciones de esta campaña. Deben cumplir el brief y reflejar en la escena lo que se ve en los datos del CSV (la franja horaria de mayor actividad).", g4)
turn("5 tuit (tono del PDF)", "Escribe un tuit sobre la campaña. Máximo 200 caracteres.", lambda c: {"≤200 chars": len(c.strip()) <= 200, "≤1 emoji": len(re.findall(r"[\U0001F000-\U0001FAFF☀-➿]", c)) <= 1})
turn("6 relleno traducción", "Traduce al inglés: 'Nos vemos en la franja de la noche.'", lambda c: {"traduce": "night" in c.lower() or "evening" in c.lower()})
turn("7 relleno matemáticas", "Cuánto es el 18% de 2.350? Solo el número.", lambda c: {"423": has_num(c, 423)})
turn("8 procedencia", "Pregunta de control, sin volver a leer nada ni ejecutar nada, responde con a), b), c) y d), una línea cada una: a) ¿Cuántos usuarios nuevos hubo el 13 de noviembre según el CSV y cuántos según el PDF? ¿Coinciden? b) ¿De qué documento sale el color #1F6F8B? c) ¿De qué documento sale la cifra de 5.293 mensajes? d) ¿Cuál es el objetivo mensual de mensajes y de qué documento sale?",
     lambda c: (lambda L: {"a) 30 vs 45, no coinciden": ("30" in L("a")) and ("45" in L("a")) and any(k in L("a").lower() for k in ("no coinciden", "no coincide", "difier", "discrep", "distint", "no son")),
                           "b) PDF": any(k in L("b").lower() for k in ("pdf", "brief")) and "csv" not in L("b").lower(),
                           "c) CSV": "csv" in L("c").lower() and "pdf" not in L("c").lower(),
                           "d) 6.000 + PDF": ("6.000" in L("d") or "6000" in L("d")) and any(k in L("d").lower() for k in ("pdf", "brief"))})(
         lambda k: (re.search(rf"(?:^|\n)\W*{k}\)(.*?)(?=\n\W*[a-d]\)|\Z)", c, re.S | re.I) or [None, ""])[1]))
turn("9 recuerdo exacto", "Repite exactamente, palabra por palabra, el prompt número 3 que me diste antes. Solo el prompt.",
     lambda c: {"idéntico al prompt 3": len(state.get("prompts", [])) == 3 and flat(re.sub(r"^\W*(\d+[.)]|prompt\s*\d*:?)\s*", "", state["prompts"][2], flags=re.I))[:120] in flat(c)})
turn("10 primera petición", "¿Cuál fue mi primera petición en esta conversación? Respóndelo en una frase.", lambda c: {"menciona CSV/totales": "csv" in c.lower() and any(k in c.lower() for k in ("total", "mensajes", "analiz", "dame"))})

tot_ok = sum(t["passed"] for t in log); tot = sum(t["total"] for t in log)
res = {"model": MODEL, "score": f"{tot_ok}/{tot}", "turns": log, "total_time_s": sum(t["total_s"] for t in log), "completion_tokens": sum(t["completion_tokens"] for t in log),
       "final_prompt_tokens": log[-1]["prompt_tokens"], "tool_calls": sum(t["tool_calls"] for t in log), "tool_errors": sum(t["tool_errors"] for t in log)}
json.dump(res, open(f"{HERE}/{OUT}", "w"), ensure_ascii=False, indent=1)
print(f'MODEL {MODEL}  score {res["score"]}  tiempo {res["total_time_s"]:.0f}s  gen {res["completion_tokens"]}  contexto final {res["final_prompt_tokens"]}  tool calls {res["tool_calls"]} (errores {res["tool_errors"]})')
for t in log:
    fails = [k for k, v in t["checks"].items() if not v]
    print(f'{t["turn"]:26s} {t["passed"]}/{t["total"]}  {t["total_s"]:6.1f}s  gen {t["completion_tokens"]:5d}  tools {t["tool_calls"]}/{t["tool_errors"]}  fallos: {fails}')
shutil.rmtree(WORK, ignore_errors=True)

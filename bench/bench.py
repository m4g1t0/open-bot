#!/usr/bin/env python3
"""Benchmark de un modelo de LM Studio (API OpenAI en :1234). Uso: bench.py <model-id> <salida.json>"""
import json, sys, time, random, re, subprocess, os, urllib.request

MODEL, OUT = sys.argv[1], sys.argv[2]
URL = os.environ.get("URL", "http://127.0.0.1:1234/v1/chat/completions")


def call(messages, max_tokens=3000, tools=None, temperature=0.0):
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": temperature,
            "stream": True, "stream_options": {"include_usage": True}}
    if tools:
        body["tools"] = tools
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"content-type": "application/json"})
    t0 = time.time(); ttft = None; tfirst_content = None
    content, reasoning, usage, tcalls = "", "", None, {}
    with urllib.request.urlopen(req, timeout=900) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data:") or line.endswith("[DONE]"):
                continue
            d = json.loads(line[5:])
            if d.get("usage"):
                usage = d["usage"]
            for ch in d.get("choices", []):
                dl = ch.get("delta", {})
                if ttft is None and (dl.get("content") or (dl.get("reasoning_content") or dl.get("reasoning")) or dl.get("tool_calls")):
                    ttft = time.time() - t0
                if (dl.get("reasoning_content") or dl.get("reasoning")):
                    reasoning += (dl.get("reasoning_content") or dl.get("reasoning") or "")
                if dl.get("content"):
                    if tfirst_content is None:
                        tfirst_content = time.time() - t0
                    content += dl["content"]
                for tc in dl.get("tool_calls") or []:
                    e = tcalls.setdefault(tc["index"], {"name": "", "args": ""})
                    e["name"] += tc.get("function", {}).get("name") or ""
                    e["args"] += tc.get("function", {}).get("arguments") or ""
    total = time.time() - t0
    ct = (usage or {}).get("completion_tokens", 0)
    pt = (usage or {}).get("prompt_tokens", 0)
    gen_time = max(total - (ttft or 0), 1e-6)
    return {"content": content, "reasoning": reasoning, "tool_calls": list(tcalls.values()), "prompt_tokens": pt,
            "completion_tokens": ct, "ttft": ttft, "total": total, "gen_tps": ct / gen_time,
            "prefill_tps": pt / ttft if ttft else None}


def rss_gb():
    out = subprocess.run("ps -axo rss,command | grep llama-server | grep -v grep", shell=True, capture_output=True, text=True).stdout
    return sum(int(l.split()[0]) for l in out.splitlines()) / 1048576


res = {"model": MODEL, "speed": {}, "long": {}, "quality": []}

# --- 0. calentamiento
call([{"role": "user", "content": "Di hola."}], 20)

# --- 1. velocidad de generación (prompt corto, texto largo)
r = call([{"role": "user", "content": "Escribe un ensayo de unas 600 palabras sobre la historia del ajedrez. Sin listas."}], 1200)
res["speed"]["gen_tps"] = r["gen_tps"]; res["speed"]["gen_tokens"] = r["completion_tokens"]; res["speed"]["ttft_short"] = r["ttft"]
res["rss_after_gen_gb"] = rss_gb()

# --- 2. prefill y recuperación en contexto largo (aguja en un pajar, texto aleatorio => sin caché)
random.seed(hash(MODEL) % 1000 + int(time.time()) % 100000)
words = "casa río luz mesa verde piedra cielo tren hoja agua norte sombra libro puente campo nube fuego vidrio arena torre".split()
def haystack(n_words, needle):
    ws = [random.choice(words) + str(random.randint(0, 999)) for _ in range(n_words)]
    ws.insert(random.randint(n_words // 4, 3 * n_words // 4), needle)
    return " ".join(ws)
for label, n in (("35k", 9000), ("55k", 14000)):
    code = str(random.randint(100000, 999999))
    txt = haystack(n, f"[CLAVE-SECRETA: {code}]")
    try:
        r = call([{"role": "user", "content": txt + "\n\nEn el texto anterior hay una clave secreta entre corchetes. ¿Cuál es el número? Responde solo con el número."}], 600)
        ok = code in r["content"]
        res["long"][label] = {"prompt_tokens": r["prompt_tokens"], "ttft": r["ttft"], "prefill_tps": r["prefill_tps"], "gen_tps": r["gen_tps"], "needle_ok": ok}
    except Exception as e:
        res["long"][label] = {"error": str(e)}
res["rss_after_long_gb"] = rss_gb()

# --- 3. calidad: tareas con corrección automática
def num(s):
    return re.findall(r"-?\d+(?:[.,]\d+)?", s.replace(".", "").replace(",", ".")) if s else []

tasks = []
tasks.append(("aritmética", "Un tren sale a las 14:35 y viaja 3 h 50 min a 84 km/h con una parada de 20 min sin avanzar. ¿Qué distancia recorre en km? Responde solo con el número.",
              lambda c: any(abs(float(x) - 84 * (3 + 50 / 60)) < 1 for x in re.findall(r"\d+(?:\.\d+)?", c.replace(",", ".")))))  # 322
tasks.append(("lógica", "Ana, Beto y Carla tienen cada uno una mascota distinta: perro, gato, loro. Ana no tiene perro. Quien tiene el loro no es Carla ni Ana. Carla no tiene gato. ¿Qué mascota tiene cada uno? Responde en formato 'Ana=..., Beto=..., Carla=...'.",
              lambda c: "ana=gato" in c.lower().replace(" ", "") and "beto=loro" in c.lower().replace(" ", "") and "carla=perro" in c.lower().replace(" ", "")))
tasks.append(("conteo", "¿Cuántas letras 'r' hay en la palabra 'ferrocarril'? Responde solo con el número.", lambda c: re.search(r"\b4\b", c) is not None))
tasks.append(("fechas", "Si hoy es miércoles 4 de diciembre de 2026, ¿qué día de la semana será el 17 de enero de 2027? Responde solo con el día.", lambda c: "viernes" in c.lower()))
tasks.append(("json", "Devuelve SOLO un JSON válido, sin texto extra ni markdown, con las claves: nombre (string 'Lucía'), edad (entero 31), lenguajes (lista con exactamente 3 strings), activo (booleano true).",
              lambda c: (lambda j: j.get("nombre") == "Lucía" and j.get("edad") == 31 and isinstance(j.get("lenguajes"), list) and len(j["lenguajes"]) == 3 and j.get("activo") is True)(json.loads(re.sub(r"^```(?:json)?|```$", "", c.strip(), flags=re.M).strip()))))

def code_check(c):
    m = re.search(r"```(?:python)?\n(.*?)```", c, re.S)
    src = m.group(1) if m else c
    ns = {}
    exec(src, ns)
    f = ns["es_balanceado"]
    return f("([]{})") is True and f("([)]") is False and f("") is True and f("((") is False and f("{[()()]}") is True
tasks.append(("código", "Escribe en Python una función es_balanceado(s) que devuelva True si los paréntesis (), [] y {} de la cadena están correctamente balanceados y anidados, y False si no. Solo el código en un bloque ```python.", code_check))

tasks.append(("instrucciones", "Escribe exactamente 3 frases sobre el mar. Cada frase debe tener exactamente 7 palabras y terminar en punto. No uses la letra 'z'. Sin título ni nada más.",
              lambda c: (lambda fr: len(fr) == 3 and all(len(f.split()) == 7 for f in fr) and "z" not in c.lower())([f.strip() for f in re.findall(r"[^.]+\.", c.strip())])))
tasks.append(("traducción+matiz", "Traduce al inglés de forma natural: 'No me cuesta nada ayudarte, pero ándate con ojo con ese contrato.' Solo la traducción.",
              lambda c: ("contract" in c.lower()) and any(k in c.lower() for k in ("careful", "watch", "mind", "eye", "wary"))))

tools = [{"type": "function", "function": {"name": "get_weather", "description": "Obtiene el tiempo actual de una ciudad", "parameters": {"type": "object", "properties": {"city": {"type": "string"}, "unit": {"type": "string", "enum": ["celsius", "fahrenheit"]}}, "required": ["city", "unit"]}}},
         {"type": "function", "function": {"name": "send_email", "description": "Envía un email", "parameters": {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}}, "required": ["to", "subject", "body"]}}}]

for name, prompt, check in tasks:
    try:
        r = call([{"role": "user", "content": prompt}], 4000)
        try:
            ok = bool(check(r["content"]))
        except Exception:
            ok = False
        res["quality"].append({"task": name, "ok": ok, "completion_tokens": r["completion_tokens"], "total": r["total"], "gen_tps": r["gen_tps"], "answer": r["content"][:160]})
    except Exception as e:
        res["quality"].append({"task": name, "ok": False, "error": str(e)})

# herramientas
try:
    r = call([{"role": "user", "content": "¿Qué temperatura hace ahora en Valencia? Dámela en celsius."}], 1500, tools=tools)
    tc = r["tool_calls"][0] if r["tool_calls"] else None
    ok = bool(tc) and tc["name"] == "get_weather" and json.loads(tc["args"]).get("city", "").lower().startswith("valencia") and json.loads(tc["args"]).get("unit") == "celsius"
    res["quality"].append({"task": "tool-call", "ok": ok, "completion_tokens": r["completion_tokens"], "total": r["total"], "answer": json.dumps(tc)[:160]})
except Exception as e:
    res["quality"].append({"task": "tool-call", "ok": False, "error": str(e)})

res["quality_score"] = f'{sum(1 for q in res["quality"] if q["ok"])}/{len(res["quality"])}'
res["rss_final_gb"] = rss_gb()
json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)
print(json.dumps({k: v for k, v in res.items() if k != "quality"}, ensure_ascii=False, indent=1))
for q in res["quality"]:
    print(("OK  " if q["ok"] else "FAIL"), q["task"], q.get("completion_tokens"), f'{q.get("total", 0):.1f}s', "|", q.get("answer", q.get("error", ""))[:90].replace("\n", " "))

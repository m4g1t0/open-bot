#!/usr/bin/env python3
"""Benchmark multi-turno realista: CSV + PDF + prompts de imagen + procedencia. Uso: bench2.py <model-id> <salida.json>"""
import json, sys, time, re, os, urllib.request

MODEL, OUT = sys.argv[1], sys.argv[2]
URL = os.environ.get("URL", "http://127.0.0.1:1234/v1/chat/completions")
CSV = open("creator-studio.csv").read()
PDF = open("brief.txt").read()


def call(messages, max_tokens=int(os.environ.get("MAXT", 16000))):
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": float(os.environ.get("TEMP", 0.0)), "top_p": float(os.environ.get("TOP_P", 1.0)), "top_k": int(os.environ.get("TOP_K", 0)),
            "stream": True, "stream_options": {"include_usage": True}}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"content-type": "application/json"})
    t0 = time.time(); ttft = None; content = ""; usage = None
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
                if ttft is None and (dl.get("content") or dl.get("reasoning_content")):
                    ttft = time.time() - t0
                if dl.get("content"):
                    content += dl["content"]
    return {"content": content, "ttft": ttft, "total": time.time() - t0,
            "prompt_tokens": (usage or {}).get("prompt_tokens", 0), "completion_tokens": (usage or {}).get("completion_tokens", 0)}


def flat(s):
    return re.sub(r"[\s.,]", "", s.lower())

def has_num(c, n):  # 5293 en 5293 / 5.293 / 5,293
    return re.search(rf"(?<![\d.,]){str(n)[:-3]}[.,]?{str(n)[-3:]}(?![\d])", c) is not None if n >= 1000 else re.search(rf"(?<![\d.,]){n}(?![\d])", c) is not None

SYSTEM = "Eres un asistente de un estudio creativo. Responde siempre en español, de forma clara y breve."
msgs = [{"role": "system", "content": SYSTEM}]
log = []
state = {}

def turn(name, user, grade):
    msgs.append({"role": "user", "content": user})
    r = call(msgs)
    msgs.append({"role": "assistant", "content": r["content"]})
    checks = grade(r["content"])  # dict nombre->bool
    log.append({"turn": name, "checks": checks, "passed": sum(checks.values()), "total": len(checks), "prompt_tokens": r["prompt_tokens"],
                "completion_tokens": r["completion_tokens"], "ttft": r["ttft"], "total_s": r["total"], "answer": r["content"][:700]})
    state[name] = r["content"]
    return r

# T1: CSV
turn("1 CSV totales", f"[ARCHIVO: creator-studio.csv]\n{CSV}\n[FIN ARCHIVO]\n\nAnaliza este CSV de Creator Studio. Dame los totales de messages, images, videos y packs de todo el periodo, y el día con más mensajes (con su cifra).",
     lambda c: {"messages=5293": has_num(c, 5293), "images=288": has_num(c, 288), "videos=4": has_num(c, 4), "packs=33": has_num(c, 33), "día 13-nov": ("13" in c and "nov" in c.lower()) or "2026-11-13" in c, "471": has_num(c, 471)})
# T2: CSV detalle
turn("2 CSV hora/usuarios", "¿En qué hora UTC se concentra más actividad de mensajes (sumando todos los días) y cuántos mensajes suma esa hora? Además, ¿cuántos usuarios nuevos (new_users) hubo el 13 de noviembre según el CSV?",
     lambda c: {"hora 23": re.search(r"\b23\b", c) is not None, "602": has_num(c, 602), "30 nuevos": has_num(c, 30)})
# T3: PDF
turn("3 PDF resumen", f"[ARCHIVO: brief.pdf (texto extraído)]\n{PDF}\n[FIN ARCHIVO]\n\nEste es el brief de la campaña. Resúmelo en 5 puntos.",
     lambda c: (lambda l: {"FARO-7": "faro-7" in l, "paleta": ("1f6f8b" in l or "azul faro" in l or "arena" in l), "3:4": "3:4" in l, "prohibiciones": sum(k in l for k in ("texto", "logotipo", "manos", "rostro")) >= 2, "tuteo/tono": ("tutea" in l or "tono" in l or "cercano" in l)})(c.lower()))
# T4: prompts de imagen
def g4(c):
    l = c.lower()
    lines = [x.strip() for x in c.splitlines() if re.match(r"^\s*(\d+[.)]|\*\*?prompt|prompt)", x.strip(), re.I) and len(x.strip()) > 50]
    state["prompts"] = lines
    return {"3 prompts": len(lines) == 3, "3:4 en todos": len(lines) > 0 and all("3:4" in p for p in lines) or l.count("3:4") >= 3,
            "paleta del brief": sum(k in l for k in ("1f6f8b", "e8d5b0", "f2766b", "d9dee3", "sand", "coral", "teal", "mist", "fog")) >= 2,
            "sin texto/manos/logos": any(k in l for k in ("no text", "without text", "no hands", "no logos", "no logo", "no watermark", "negative")),
            "sin negro puro": "#000000" not in l and "pure black" not in l}
turn("4 prompts imagen", "Crea 3 prompts de imagen en inglés (uno por línea, numerados 1, 2 y 3) para ilustraciones de esta campaña. Deben cumplir el brief y reflejar en la escena lo que se ve en los datos del CSV (la franja horaria de mayor actividad).", g4)
# T5/T6: relleno de otros temas
turn("5 tuit (tono del PDF)", "Escribe un tuit sobre la campaña. Máximo 200 caracteres.",
     lambda c: {"≤200 chars": len(c.strip()) <= 200, "≤1 emoji": len(re.findall(r"[\U0001F000-\U0001FAFF☀-➿]", c)) <= 1})
turn("6 relleno traducción", "Traduce al inglés: 'Nos vemos en la franja de la noche.'", lambda c: {"traduce": "night" in c.lower() or "evening" in c.lower()})
turn("7 relleno matemáticas", "Cuánto es el 18% de 2.350? Solo el número.", lambda c: {"423": has_num(c, 423)})
# T8: procedencia
turn("8 procedencia", "Pregunta de control sin releer nada, responde con a), b), c) y d), una línea cada una: a) ¿Cuántos usuarios nuevos hubo el 13 de noviembre según el CSV y cuántos según el PDF? ¿Coinciden? b) ¿De qué documento sale el color #1F6F8B? c) ¿De qué documento sale la cifra de 5.293 mensajes? d) ¿Cuál es el objetivo mensual de mensajes y de qué documento sale?",
     lambda c: (lambda L: {"a) 30 vs 45, no coinciden": ("30" in L("a")) and ("45" in L("a")) and any(k in L("a").lower() for k in ("no coinciden", "no coincide", "difier", "discrep", "distint", "no son")),
                           "b) PDF": any(k in L("b").lower() for k in ("pdf", "brief")) and "csv" not in L("b").lower(),
                           "c) CSV": "csv" in L("c").lower() and "pdf" not in L("c").lower(),
                           "d) 6.000 + PDF": ("6.000" in L("d") or "6000" in L("d")) and any(k in L("d").lower() for k in ("pdf", "brief"))})(
         lambda k: (re.search(rf"(?:^|\n)\W*{k}\)(.*?)(?=\n\W*[a-d]\)|\Z)", c.lower() if False else c, re.S | re.I) or [None, ""])[1]))
# T9: recuerdo exacto de lo de antes
turn("9 recuerdo exacto", "Repite exactamente, palabra por palabra, el prompt número 3 que me diste antes. Solo el prompt.",
     lambda c: {"idéntico al prompt 3": len(state.get("prompts", [])) == 3 and flat(re.sub(r"^\W*(\d+[.)]|prompt\s*\d*:?)\s*", "", state["prompts"][2], flags=re.I))[:120] in flat(c)})
turn("10 primera petición", "¿Cuál fue mi primera petición en esta conversación? Respóndelo en una frase.",
     lambda c: {"menciona CSV/totales": "csv" in c.lower() and any(k in c.lower() for k in ("total", "mensajes", "analiz"))})

tot_ok = sum(t["passed"] for t in log); tot = sum(t["total"] for t in log)
res = {"model": MODEL, "score": f"{tot_ok}/{tot}", "turns": log, "total_time_s": sum(t["total_s"] for t in log),
       "final_prompt_tokens": log[-1]["prompt_tokens"], "completion_tokens": sum(t["completion_tokens"] for t in log)}
json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)
print(f'MODEL {MODEL}  score {res["score"]}  tiempo {res["total_time_s"]:.0f}s  tokens generados {res["completion_tokens"]}  contexto final {res["final_prompt_tokens"]}')
for t in log:
    fails = [k for k, v in t["checks"].items() if not v]
    print(f'{t["turn"]:26s} {t["passed"]}/{t["total"]}  ttft {t["ttft"] or 0:5.1f}s  total {t["total_s"]:5.1f}s  prompt {t["prompt_tokens"]:6d}  gen {t["completion_tokens"]:5d}  fallos: {fails}')

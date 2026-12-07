#!/usr/bin/env python3
"""Lectura de extractos bancarios (CSV): limpia comercios, categoriza, detecta cargos recurrentes y subidas.
Lo ejecuta el Bot «Extractos bancarios» en su ordenador de OpenBot. Solo biblioteca estándar.

  extractos.py informe <archivo.csv> [...] [--signo auto|banco|tarjeta]   importa y resume
  extractos.py suscripciones | gasto [--mes AAAA-MM] | movimientos [--mes AAAA-MM] [--buscar X]
  extractos.py corregir --comercio "X" [--categoria "Y"] [--nombre "Z"]
  extractos.py volcar --mes AAAA-MM      guarda el mes revisado y genera los archivos en salida/
  extractos.py categorias
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import statistics
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime

BASE = os.path.dirname(os.path.abspath(__file__))
DATOS = os.environ.get("EXTRACTOS_DATOS") or os.path.join(BASE, "datos")
HOJA = os.environ.get("EXTRACTOS_HOJA") or "/workspace/presupuesto/Presupuesto2026.xlsx"
FILA_CABECERAS = "33"
POR_DEFECTO = ["ALIMENTACION", "CALZADO Y ROPA", "COMBUSTIBLE Y PARKING", "COMIDAS FUERA VISA", "DROGUERIA",
               "INFORMATICA", "LUZ", "AGUA", "MOVIL", "SIN RECETA", "TRANSPORTE PUBLICO", "OTROS"]
MESES = ["ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO", "AGOSTO",
         "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"]
# Categorías que no son gasto: no se vuelcan a las hojas mensuales.
INGRESOS, TRASPASO = "INGRESOS", "TRASPASO (no cuenta)"


def conectar():
    os.makedirs(DATOS, mode=0o700, exist_ok=True)
    db = sqlite3.connect(os.path.join(DATOS, "extractos.db"), timeout=15)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS mov(
            id TEXT PRIMARY KEY, fecha TEXT NOT NULL, concepto TEXT NOT NULL, centimos INTEGER NOT NULL,
            cuenta TEXT NOT NULL, archivo TEXT, clave TEXT NOT NULL, categoria TEXT,
            estado TEXT NOT NULL DEFAULT 'pendiente');
        CREATE TABLE IF NOT EXISTS comercio(
            clave TEXT PRIMARY KEY, nombre TEXT NOT NULL, categoria TEXT NOT NULL, origen TEXT NOT NULL);
    """)
    if "saldo" not in [c[1] for c in db.execute("PRAGMA table_info(mov)")]:
        db.execute("ALTER TABLE mov ADD COLUMN saldo INTEGER")
    db.execute("""CREATE VIEW IF NOT EXISTS movs AS SELECT m.fecha, c.nombre AS comercio,
        COALESCE(m.categoria, CASE WHEN m.centimos>0 AND c.origen!='usuario' THEN 'INGRESOS' ELSE c.categoria END) AS categoria,
        m.centimos/100.0 AS importe, m.saldo/100.0 AS saldo, m.cuenta, m.concepto
        FROM mov m JOIN comercio c ON c.clave=m.clave""")
    return db


# ───────────────────────── Hoja de control (solo lectura) ─────────────────────────
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def columnas_hoja():
    """{nº de mes: [(letra, cabecera)]} leído de la fila de cabeceras de cada hoja mensual."""
    fila = FILA_CABECERAS
    out = {}
    try:
        z = zipfile.ZipFile(HOJA)
        textos = ["".join(t.text or "" for t in si.iter(_NS + "t")) for si in ET.fromstring(z.read("xl/sharedStrings.xml"))]
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        for s in ET.fromstring(z.read("xl/workbook.xml")).iter(_NS + "sheet"):
            nombre = s.get("name", "").strip().upper()
            if nombre not in MESES:
                continue
            ruta = rels[s.get(_RID)].lstrip("/")
            hoja = ET.fromstring(z.read(ruta if ruta.startswith("xl/") else "xl/" + ruta))
            for row in hoja.iter(_NS + "row"):
                if row.get("r") != fila:
                    continue
                cols = []
                for c in row.findall(_NS + "c"):
                    v = c.find(_NS + "v")
                    if v is None or c.get("t") != "s":
                        continue
                    letra = re.match(r"[A-Z]+", c.get("r")).group()
                    cab = textos[int(v.text)].strip()
                    if letra != "A" and cab and not cab.upper().startswith("TOTAL"):
                        cols.append((letra, cab))
                out[MESES.index(nombre) + 1] = cols
    except (OSError, KeyError, zipfile.BadZipFile, ET.ParseError):
        pass
    return out


def categorias():
    vistas = []
    for cols in columnas_hoja().values():
        for _, cab in cols:
            if cab.upper() not in [v.upper() for v in vistas]:
                vistas.append(cab)
    vistas = vistas or list(POR_DEFECTO)
    return vistas + [INGRESOS, TRASPASO]


def ajustar_categoria(cat, validas):
    for v in validas:
        if v.upper() == (cat or "").strip().upper():
            return v
    return next((v for v in validas if v.upper() == "OTROS"), validas[0])


# ───────────────────────── Lectura del CSV ─────────────────────────
def sin_acentos(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


CABECERAS = {
    "fecha": ["fecha operacion", "fecha de operacion", "f. operacion", "fecha", "date", "started date", "completed date", "f. valor", "fecha valor"],
    "concepto": ["concepto", "descripcion", "comercio", "establecimiento", "description", "merchant", "detalle", "movimiento", "observaciones"],
    "importe": ["importe", "cantidad", "amount", "monto", "euros"],
    "cargo": ["cargo", "debe", "debito", "gasto"],
    "abono": ["abono", "haber", "credito", "ingreso"],
    "saldo": ["saldo", "balance"],
}


def mapear(fila):
    norm = [re.sub(r"\s+", " ", sin_acentos(c).lower()).strip(" .:\"") for c in fila]
    col = {}
    for campo, nombres in CABECERAS.items():
        for n in nombres:
            i = next((i for i, c in enumerate(norm) if (c == n or c.startswith(n + " ")) and i not in col.values()), None)
            if i is not None:
                col[campo] = i
                break
    completo = "fecha" in col and "concepto" in col and ("importe" in col or "cargo" in col)
    return col if completo else None


def leer_numero(s):
    s = (s or "").strip().replace("−", "-")
    s = re.sub(r"(EUR|€|\$|\s| |')", "", s, flags=re.I)
    if not s:
        return None
    neg = s.startswith("-") or s.endswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("+-()")
    if "," in s and "." in s:
        miles, dec = (".", ",") if s.rfind(",") > s.rfind(".") else (",", ".")
        s = s.replace(miles, "").replace(dec, ".")
    elif "," in s:
        s = s.replace(",", ".") if s.count(",") == 1 else s.replace(",", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    if not re.fullmatch(r"\d+(\.\d+)?", s):
        return None
    c = int(round(float(s) * 100))
    return -c if neg else c


def leer_fecha(s):
    s = (s or "").strip()
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        a, mes, d = map(int, m.groups())
    else:
        m = re.match(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", s)
        if not m:
            return None
        d, mes, a = map(int, m.groups())
        if mes > 12 >= d:
            d, mes = mes, d
        a += 2000 if a < 100 else 0
    try:
        return date(a, mes, d).isoformat()
    except ValueError:
        return None


def leer_csv(datos, signo="auto"):
    """Devuelve ([(fecha, concepto, céntimos con gasto negativo, saldo o None)], filas_ignoradas, signo_aplicado)."""
    if datos[:2] == b"PK":
        datos = _excel_a_csv(datos)
    for cod in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            texto = datos.decode(cod)
            break
        except UnicodeDecodeError:
            continue
    if "\x00" in texto:
        raise ValueError("No reconozco el formato: adjunta un CSV o un Excel .xlsx.")
    for sep in (";", "\t", ",", "|"):
        filas = list(csv.reader(io.StringIO(texto), delimiter=sep))
        for i, fila in enumerate(filas[:30]):
            col = mapear(fila)
            if col:
                return _movimientos(filas[i + 1:], col, signo)
    raise ValueError("No encuentro la cabecera: necesito columnas de fecha, concepto/descripción e importe (o cargo/abono).")


def _excel_a_csv(datos):
    try:
        from openpyxl import load_workbook
        hoja = load_workbook(io.BytesIO(datos), read_only=True, data_only=True).worksheets[0]
    except Exception as e:
        raise ValueError(f"No puedo abrir el Excel ({type(e).__name__}). Expórtalo como CSV.")
    salida = io.StringIO()
    w = csv.writer(salida, delimiter=";")
    for fila in hoja.iter_rows(values_only=True):
        w.writerow([v.strftime("%d/%m/%Y") if hasattr(v, "strftime") else
                    f"{v:.2f}".replace(".", ",") if isinstance(v, float) else "" if v is None else v for v in fila])
    return salida.getvalue().encode("utf-8")


def _movimientos(filas, col, signo):
    def celda(f, campo):
        i = col.get(campo)
        return f[i] if i is not None and i < len(f) else ""

    movs, ignoradas = [], 0
    for f in filas:
        if not any(c.strip() for c in f):
            continue
        fecha, concepto = leer_fecha(celda(f, "fecha")), re.sub(r"\s+", " ", celda(f, "concepto")).strip()
        if "importe" in col:
            cent = leer_numero(celda(f, "importe"))
        else:
            cargo, abono = leer_numero(celda(f, "cargo")), leer_numero(celda(f, "abono"))
            cent = -abs(cargo) if cargo else (abs(abono) if abono else None)
        if fecha is None or not concepto or cent is None:
            ignoradas += 1
            continue
        movs.append((fecha, concepto, cent, leer_numero(celda(f, "saldo"))))
    if signo == "auto":
        positivos = sum(1 for m in movs if m[2] > 0)
        tarjeta = "importe" in col and movs and positivos / len(movs) >= 0.8
        signo = "tarjeta" if tarjeta else "banco"
    if signo == "tarjeta" and "importe" in col:
        movs = [(f, c, -v, s) for f, c, v, s in movs]
    if movs and movs[0][0] > movs[-1][0]:  # muchos bancos listan lo más nuevo primero
        movs.reverse()
    return movs, ignoradas, signo


# ───────────────────────── Limpieza y categorías ─────────────────────────
# (patrón, nombre limpio, categoría, es_suscripción)
MARCAS = [
    (r"MERCADONA", "Mercadona", "ALIMENTACION", False), (r"\bCONSUM\b", "Consum", "ALIMENTACION", False),
    (r"CARREFOUR", "Carrefour", "ALIMENTACION", False), (r"\bLIDL\b", "Lidl", "ALIMENTACION", False),
    (r"\bALDI\b", "Aldi", "ALIMENTACION", False), (r"ALCAMPO", "Alcampo", "ALIMENTACION", False),
    (r"NETFLIX", "Netflix", "OTROS", True), (r"SPOTIFY", "Spotify", "OTROS", True),
    (r"DISNEY ?(PLUS|\+)", "Disney+", "OTROS", True), (r"\bHBO|\bMAX\.COM", "Max", "OTROS", True),
    (r"PRIME VIDEO|AMAZON PRIME|AMZN PRIME|PRIME\*", "Amazon Prime", "OTROS", True),
    (r"YOUTUBE", "YouTube Premium", "OTROS", True), (r"DAZN", "DAZN", "OTROS", True),
    (r"APPLE\.COM/BILL|ITUNES", "Apple (suscripciones)", "INFORMATICA", True),
    (r"GOOGLE ?\*? ?(ONE|STORAGE)", "Google One", "INFORMATICA", True),
    (r"OPENAI|CHATGPT", "OpenAI", "INFORMATICA", True), (r"ANTHROPIC|CLAUDE\.AI", "Anthropic", "INFORMATICA", True),
    (r"MICROSOFT\*|MSBILL", "Microsoft", "INFORMATICA", True),
    (r"STEAM(GAMES| PURCHASE)?\b|WL \*STEAM", "Steam", "OTROS", False), (r"INSTANT GAMING", "Instant Gaming", "OTROS", False),
    (r"\bIKEA\b", "IKEA", "OTROS", False),
    (r"AMAZON|AMZN", "Amazon", "OTROS", False), (r"PCCOMPONENTES", "PcComponentes", "INFORMATICA", False),
    (r"REPSOL", "Repsol", "COMBUSTIBLE Y PARKING", False), (r"CEPSA|MOEVE", "Cepsa", "COMBUSTIBLE Y PARKING", False),
    (r"\bGALP\b", "Galp", "COMBUSTIBLE Y PARKING", False), (r"PARKING|APARCAMIENTO|TELPARK", "Parking", "COMBUSTIBLE Y PARKING", False),
    (r"IBERDROLA", "Iberdrola", "LUZ", False), (r"ENDESA", "Endesa", "LUZ", False), (r"NATURGY", "Naturgy", "LUZ", False),
    (r"AIGUES|AGUAS DE|GLOBAL OMNIUM", "Agua", "AGUA", False), (r"\bO2\b", "O2", "O2", False),
    (r"MOVISTAR|VODAFONE|\bORANGE\b|\bDIGI\b", "Operador móvil", "MOVIL", False),
    (r"MC ?DONALD", "McDonald's", "COMIDAS FUERA VISA", False), (r"BURGER KING", "Burger King", "COMIDAS FUERA VISA", False),
    (r"GLOVO", "Glovo", "COMIDAS FUERA VISA", False), (r"JUST ?EAT", "Just Eat", "COMIDAS FUERA VISA", False),
    (r"RENFE", "Renfe", "TRANSPORTE PUBLICO", False), (r"METROVALENCIA|\bEMT\b", "Transporte público", "TRANSPORTE PUBLICO", False),
    (r"FARMACIA", "Farmacia", "SIN RECETA", False), (r"\bDRUNI\b", "Druni", "DROGUERIA", False),
    (r"DECATHLON", "Decathlon", "CALZADO Y ROPA", False), (r"\bZARA\b", "Zara", "CALZADO Y ROPA", False),
    (r"PRIMARK", "Primark", "CALZADO Y ROPA", False), (r"LOTERIA|\bONCE\b", "Loterías", "APUESTAS", False),
]
SUSCRIPCIONES = {n for _, n, _, s in MARCAS if s}

PREFIJOS = re.compile(
    r"^(COMPRA( (CON )?(LA )?(TARJ(ETA|\.)?))?( EN)?|PAGO( (CON|EN|MOVIL|CONTACTLESS|DE))*( TARJ(ETA|\.)?)?( EN)?|"
    r"RECIBO( DE)?|ADEUDO( (SEPA|POR DOMICILIACION|RECIBO))?( DE)?|CARGO( EN)?|DOMICILIACION|OPERACION( EN)?)\b[\s:.\-]*")


def limpiar(concepto):
    """Quita el ruido del banco (prefijos, tarjetas, fechas, referencias) y deja el comercio."""
    s = sin_acentos(concepto).upper()
    s = re.sub(r"\s+", " ", s).strip()
    for _ in range(3):
        s = PREFIJOS.sub("", s)
    s = re.sub(r"^(PAYPAL|SUMUP|SQ|IZ|ZETTLE|REDSYS)\s*\*+\s*", "", s)
    s = re.sub(r"\b(TARJ(ETA)?\.?|TJ\.?)\s*(N[º.]?)?\s*[*X\d]{4,}", " ", s)
    s = re.sub(r"\b\d{4,6}[*X]{4,}\d{2,4}\b|[*X]{3,}\d{2,4}", " ", s)
    s = re.sub(r"\b\d{1,2}[/\-.]\d{1,2}([/\-.]\d{2,4})?\b|\b\d{1,2}:\d{2}\b", " ", s)
    s = re.sub(r"\b(REF|REFERENCIA|MANDATO|NUM|Nº|ID|COMISION)[\s:.]*[A-Z]*\d[\w\-]*", " ", s)
    s = re.sub(r"\b(?=[A-Z0-9]*\d)[A-Z0-9]{6,}\b", " ", s)
    s = re.sub(r"[*_#|]+", " ", s)
    s = re.sub(r"\b(ES|ESP|SPAIN|ESPANA)$", " ", s.strip())
    return re.sub(r"\s+", " ", s).strip(" -.,:/") or sin_acentos(concepto).upper().strip()


def reconocer(concepto):
    """(clave, nombre, categoría o None, origen)."""
    plano = sin_acentos(concepto).upper()
    for patron, nombre, cat, _ in MARCAS:
        if re.search(patron, plano):
            return nombre, nombre, cat, "regla"
    # Algunos bancos cortan el concepto y no queda ni el nombre del emisor.
    if re.match(r"RECIBO EMITIDO PO(R)?$", plano.strip()):
        return "RECIBO SIN EMISOR", "Recibo (el banco no dice de quién)", None, "ninguno"
    if re.match(r"COMPRA CON TARJETA?$", plano.strip()):
        return "COMPRA SIN COMERCIO", "Compra con tarjeta (sin comercio)", None, "ninguno"
    limpio = limpiar(concepto)
    return limpio, limpio.title(), None, "ninguno"


def importar(datos, archivo, cuenta="", signo="auto"):
    movs, ignoradas, signo = leer_csv(datos, signo)
    validas = categorias()
    db = conectar()
    veces, nuevos = Counter(), 0
    with db:
        for fecha, concepto, cent, saldo in movs:
            # El nº de repetición permite dos cargos idénticos el mismo día sin duplicar al reimportar.
            base = f"{cuenta}|{fecha}|{concepto}|{cent}"
            veces[base] += 1
            mid = hashlib.sha256(f"{base}|{veces[base]}".encode()).hexdigest()[:20]
            clave, nombre, cat, origen = reconocer(concepto)
            cur = db.execute("INSERT OR IGNORE INTO mov(id,fecha,concepto,centimos,cuenta,archivo,clave,saldo) VALUES(?,?,?,?,?,?,?,?)",
                             (mid, fecha, concepto, cent, cuenta, archivo, clave, saldo))
            nuevos += cur.rowcount
            db.execute("INSERT OR IGNORE INTO comercio VALUES(?,?,?,?)",
                       (clave, nombre, ajustar_categoria(cat, validas), origen))
    db.close()
    return {"archivo": archivo, "leidos": len(movs), "nuevos": nuevos, "repetidos": len(movs) - nuevos,
            "filas_ignoradas": ignoradas, "signo": signo}


# ───────────────────────── Consultas ─────────────────────────
def movimientos(db, mes=None, buscar=None):
    sql = ("SELECT m.id, m.fecha, m.concepto, m.centimos, m.cuenta, m.estado, m.clave, c.nombre, c.origen, "
           "COALESCE(m.categoria, CASE WHEN m.centimos>0 AND c.origen!='usuario' THEN ? ELSE c.categoria END) AS categoria "
           "FROM mov m JOIN comercio c ON c.clave=m.clave")
    cond, args = [], [INGRESOS]
    if mes:
        cond.append("m.fecha LIKE ?")
        args.append(mes + "-%")
    if buscar:
        cond.append("(m.concepto LIKE ? OR c.nombre LIKE ?)")
        args += [f"%{buscar}%"] * 2
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    return [dict(r) for r in db.execute(sql + " ORDER BY m.fecha DESC, c.nombre", args)]


# (nombre, días, margen, cargos al año)
PERIODOS = [("semanal", 7, 1, 52), ("mensual", 30.4, 5, 12), ("bimestral", 61, 8, 6),
            ("trimestral", 91, 10, 4), ("anual", 365, 20, 1)]


def _periodo(cargos, conocida):
    if len(cargos) < 2:
        return None
    huecos = [(date.fromisoformat(b[0]) - date.fromisoformat(a[0])).days for a, b in zip(cargos, cargos[1:])]
    mediana = statistics.median(huecos)
    for p in PERIODOS:
        nombre, dias, margen, _ = p
        if abs(mediana - dias) <= margen and sum(abs(h - dias) <= margen for h in huecos) / len(huecos) >= 0.65:
            # Dos cargos solo bastan si es una suscripción conocida o es anual con el mismo importe aproximado.
            if len(cargos) >= 3 or conocida or (nombre == "anual" and abs(cargos[1][1] - cargos[0][1]) <= 0.3 * cargos[0][1]):
                return p
    return None


def _por_importe(cargos):
    grupos = []
    for c in sorted(cargos, key=lambda x: x[1]):
        if grupos and c[1] <= grupos[-1][-1][1] * 1.3:
            grupos[-1].append(c)
        else:
            grupos.append([c])
    return [sorted(g) for g in grupos]


def _analizar(nombre, cargos, periodo, hasta):
    per, dias, margen, al_ano = periodo
    importes = [c[1] for c in cargos]
    iguales = sum(abs(b - a) <= max(1, a // 100) for a, b in zip(importes, importes[1:])) / (len(importes) - 1)
    fijo = nombre in SUSCRIPCIONES or iguales >= 0.6 or len(cargos) == 2
    ultimo_f, ultimo = cargos[-1]
    r = {"comercio": nombre, "periodo": per, "tipo": "fijo" if fijo else "variable", "cargos": len(cargos),
         "ultimo": ultimo / 100, "ultima_fecha": ultimo_f, "coste_anual": round(ultimo * al_ano / 100, 2),
         "activa": (hasta - date.fromisoformat(ultimo_f)).days <= dias * 1.5 + margen, "subida": None, "pico": None}
    if fijo:
        # Subida = el escalón más reciente del precio respecto al nivel anterior.
        i = len(cargos) - 1
        while i > 0 and abs(importes[i - 1] - ultimo) <= max(1, ultimo // 100):
            i -= 1
        if i > 0 and ultimo - importes[i - 1] >= 10:
            antes = importes[i - 1]
            r["subida"] = {"antes": antes / 100, "ahora": ultimo / 100, "desde": cargos[i][0],
                           "pct": round((ultimo - antes) * 100 / antes, 1),
                           "extra_anual": round((ultimo - antes) * al_ano / 100, 2)}
    else:
        r["coste_anual"] = round(statistics.mean(importes[-al_ano:]) * al_ano / 100, 2)
        normal = statistics.median(importes[:-1])
        if ultimo > normal * 1.25:
            r["pico"] = {"habitual": normal / 100, "ahora": ultimo / 100}
    return r


def suscripciones(db):
    por_comercio = defaultdict(list)
    hasta = None
    for m in movimientos(db):
        hasta = max(hasta or m["fecha"], m["fecha"])
        if m["centimos"] < 0 and m["categoria"] not in (TRASPASO, INGRESOS):
            por_comercio[m["nombre"]].append((m["fecha"], -m["centimos"]))
    out = []
    for nombre, cargos in por_comercio.items():
        cargos.sort()
        conocida = nombre in SUSCRIPCIONES
        p = _periodo(cargos, conocida)
        # Si mezclados no son regulares, puede haber varias cuotas del mismo comercio: separar por importe.
        grupos = [(cargos, p)] if p else [(g, _periodo(g, conocida)) for g in _por_importe(cargos)]
        nuevos = [_analizar(nombre, g, per, date.fromisoformat(hasta)) for g, per in grupos if per]
        # Al separar por importe, compras sueltas pueden parecer periódicas: ahí solo valen las cuotas fijas.
        out += [r for r in nuevos if p or r["tipo"] == "fijo"]
    return sorted(out, key=lambda r: (not r["subida"], not r["activa"], -r["coste_anual"]))


def gasto(db, mes=None):
    movs = movimientos(db)
    if not movs:
        return {"mes": None, "total": 0, "categorias": {}}
    mes = mes or movs[0]["fecha"][:7]
    tot = defaultdict(int)
    for m in movs:
        if m["fecha"].startswith(mes) and m["categoria"] not in (TRASPASO, INGRESOS):
            tot[m["categoria"]] -= m["centimos"]
    return {"mes": mes, "total": sum(tot.values()) / 100,
            "categorias": {k: v / 100 for k, v in sorted(tot.items(), key=lambda x: -x[1])}}


def sin_clasificar(db):
    """Comercios de gasto que ninguna regla ni corrección ha clasificado: el Bot propone categoría."""
    return [{"comercio": r["nombre"], "cargos": r["n"], "total": -r["t"] / 100} for r in db.execute(
        "SELECT c.nombre, COUNT(*) n, SUM(m.centimos) t FROM mov m JOIN comercio c ON c.clave=m.clave "
        "WHERE c.origen='ninguno' AND m.centimos<0 GROUP BY c.nombre ORDER BY t LIMIT 40")]


def corregir(db, comercio, categoria=None, nombre=None):
    claves = [r["clave"] for r in db.execute("SELECT clave FROM comercio WHERE lower(nombre)=lower(?) OR lower(clave)=lower(?)",
                                             (comercio, comercio))]
    if not claves:
        raise ValueError(f"No conozco el comercio «{comercio}»; usa el nombre tal como sale en el informe.")
    if categoria is not None:
        validas = categorias()
        categoria = next((v for v in validas if v.upper() == categoria.strip().upper()), None)
        if categoria is None:
            raise ValueError("Categoría desconocida. Válidas: " + "; ".join(validas))
    with db:
        for clave in claves:
            if nombre and nombre.strip():
                db.execute("UPDATE comercio SET nombre=? WHERE clave=?", (nombre.strip()[:60], clave))
            if categoria is not None:  # se recuerda para los próximos extractos
                db.execute("UPDATE comercio SET categoria=?, origen='usuario' WHERE clave=?", (categoria, clave))
                db.execute("UPDATE mov SET categoria=NULL WHERE clave=? AND estado='pendiente'", (clave,))
    return {"corregidos": len(claves), "categoria": categoria, "nombre": nombre}


def volcar(db, mes):
    """Da por revisados los movimientos del mes y fija su categoría."""
    filas = [m for m in movimientos(db, mes) if m["estado"] == "pendiente"]
    with db:
        db.executemany("UPDATE mov SET estado='volcado', categoria=? WHERE id=?", [(m["categoria"], m["id"]) for m in filas])
    return len(filas)


def _seguro(s):
    """Evita que un concepto del banco se interprete como fórmula al abrir el CSV."""
    return "'" + s if s and s[0] in "=+-@\t\r" else s


def csv_volcados(db):
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["fecha", "comercio", "categoria", "importe", "cuenta", "concepto"])
    for m in reversed(movimientos(db)):
        if m["estado"] == "volcado":
            w.writerow([m["fecha"], _seguro(m["nombre"]), m["categoria"], f"{m['centimos'] / 100:.2f}".replace(".", ","),
                        _seguro(m["cuenta"]), _seguro(m["concepto"])])
    return "﻿" + out.getvalue()


def _indice(letra):
    n = 0
    for c in letra:
        n = n * 26 + ord(c) - 64
    return n


def bloque_hoja(db, mes):
    """Gasto volcado del mes con la forma de tu hoja mensual: 31 filas (días) desde la columna B."""
    cols = columnas_hoja().get(int(mes[5:7]))
    if not cols:
        raise ValueError("No puedo leer las cabeceras de ese mes en la hoja de control.")
    por_cab = {}
    for letra, cab in cols:
        por_cab.setdefault(cab.upper(), _indice(letra) - 2)
    celdas, sin_columna = defaultdict(list), []
    for m in movimientos(db, mes):
        if m["estado"] != "volcado" or m["categoria"] in (INGRESOS, TRASPASO):
            continue
        j = por_cab.get(m["categoria"].upper(), por_cab.get("OTROS"))
        if j is None:
            sin_columna.append(m["categoria"])
            continue
        celdas[(int(m["fecha"][8:10]), j)].append(-m["centimos"])
    ancho = max(_indice(c[0]) for c in cols) - 1

    def valor(v):
        if not v:
            return ""
        partes = [f"{abs(x) / 100:.2f}".replace(".", ",") for x in v]
        if len(v) == 1:
            return ("-" if v[0] < 0 else "") + partes[0]
        return "=" + "".join(("-" if x < 0 else "+") + p for x, p in zip(v, partes)).lstrip("+")

    filas = ["\t".join(valor(celdas.get((d, j))) for j in range(ancho)) for d in range(1, 32)]
    return {"tsv": "\n".join(filas), "celdas": len(celdas), "sin_columna": sorted(set(sin_columna))}


def _eur(n):
    return f"{n:,.2f}".replace(",", "·").replace(".", ",").replace("·", ".") + " €"


def _dia(iso):
    return "/".join(reversed(iso.split("-")))


def informe(db, importados):
    """Informe ya redactado en Markdown: el Bot solo tiene que copiarlo."""
    subs = suscripciones(db)
    activas = [s for s in subs if s["activa"]]
    r = db.execute("SELECT MIN(fecha) desde, MAX(fecha) hasta, COUNT(*) n FROM mov").fetchone()
    out = [f"**{r['n']} movimientos** del {_dia(r['desde'])} al {_dia(r['hasta'])}"
           f" ({sum(i['nuevos'] for i in importados)} nuevos en este archivo).", "", "### Subidas y recibos altos"]
    avisos = [f"- **{s['comercio']}**: {_eur(s['subida']['antes'])} → {_eur(s['subida']['ahora'])} "
              f"desde {_dia(s['subida']['desde'])} (+{_eur(s['subida']['extra_anual'])} al año)"
              for s in activas if s["subida"]]
    avisos += [f"- **{s['comercio']}**: último cargo {_eur(s['pico']['ahora'])}, lo habitual es {_eur(s['pico']['habitual'])}"
               for s in activas if s["pico"]]
    out += avisos or ["Ninguna detectada."]
    out += ["", "### Cargos recurrentes activos"]
    if activas:
        out += ["| Comercio | Cada | Último | Al año |", "|---|---|---:|---:|"]
        out += [f"| {s['comercio'].replace('|', ' ')} | {s['periodo']}{'' if s['tipo'] == 'fijo' else ' (variable)'} "
                f"| {_eur(s['ultimo'])} | {_eur(s['coste_anual'])} |"
                for s in sorted(activas, key=lambda x: -x["coste_anual"])[:15]]
    else:
        out.append("Ninguno detectado (hacen falta unos 3 meses de datos).")
    meses = [m[0] for m in db.execute("SELECT DISTINCT substr(fecha,1,7) FROM mov ORDER BY 1 DESC LIMIT 2")]
    for mes in meses:
        g = gasto(db, mes)
        parcial = f" (hasta el día {int(r['hasta'][8:])})" if mes == r["hasta"][:7] else ""
        out += ["", f"### Gasto de {mes[5:]}/{mes[:4]}{parcial}: {_eur(g['total'])}",
                " · ".join(f"{k} {_eur(v)}" for k, v in list(g["categorias"].items())[:8]) or "Sin gastos."]
    dudas = sin_clasificar(db)[:8]
    if dudas:
        out += ["", "### Sin clasificar (los mayores)"]
        out += [f"- {d['comercio']}: {d['cargos']} cargos, {_eur(d['total'])}" for d in dudas]
        out += ["", "Dime en qué categoría va cada uno y lo recordaré."]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("orden", choices=["informe", "suscripciones", "gasto", "movimientos", "corregir", "volcar", "categorias"])
    ap.add_argument("archivos", nargs="*")
    ap.add_argument("--cuenta", default="")
    ap.add_argument("--signo", default="auto", choices=["auto", "banco", "tarjeta"])
    for opcion in ("--mes", "--buscar", "--comercio", "--categoria", "--nombre"):
        ap.add_argument(opcion)
    a = ap.parse_args()
    if a.mes and not re.fullmatch(r"\d{4}-\d{2}", a.mes):
        ap.error("--mes debe ser AAAA-MM")
    db = conectar()
    try:
        if a.orden == "informe":
            if not a.archivos:
                ap.error("falta el archivo CSV")
            importados = []
            for ruta in a.archivos:
                with open(ruta, "rb") as f:
                    importados.append(importar(f.read(), os.path.basename(ruta), a.cuenta, a.signo))
            print(informe(db, importados))
            return
        elif a.orden == "suscripciones":
            res = suscripciones(db)
        elif a.orden == "gasto":
            res = gasto(db, a.mes)
        elif a.orden == "categorias":
            res = categorias()
        elif a.orden == "corregir":
            if not a.comercio or not (a.categoria or a.nombre):
                ap.error("hace falta --comercio y --categoria o --nombre")
            res = corregir(db, a.comercio, a.categoria, a.nombre)
        elif a.orden == "volcar":
            if not a.mes:
                ap.error("falta --mes")
            n = volcar(db, a.mes)
            salida = os.path.join(BASE, "salida")
            os.makedirs(salida, exist_ok=True)
            archivos = [os.path.join(salida, "movimientos.csv")]
            with open(archivos[0], "w", encoding="utf-8", newline="") as f:
                f.write(csv_volcados(db))
            res = {"volcados": n, "archivos": archivos}
            try:
                bloque = bloque_hoja(db, a.mes)
                archivos.append(os.path.join(salida, f"bloque_hoja_{a.mes}.tsv"))
                with open(archivos[1], "w", encoding="utf-8") as f:
                    f.write(bloque["tsv"])
                res.update(celdas_para_la_hoja=bloque["celdas"], sin_columna=bloque["sin_columna"])
            except ValueError as e:
                res["aviso"] = str(e)
        else:
            movs = movimientos(db, a.mes, a.buscar)
            res = {"total_coincidencias": len(movs), "suma": sum(m["centimos"] for m in movs) / 100,
                   "movimientos": [{"fecha": m["fecha"], "comercio": m["nombre"], "categoria": m["categoria"],
                                    "importe": m["centimos"] / 100, "estado": m["estado"]} for m in movs[:60]]}
    except (ValueError, OSError) as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        sys.exit(1)
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()

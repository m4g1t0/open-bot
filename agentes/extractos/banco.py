#!/usr/bin/env python3
"""Todo lo bancario, con respuestas ya redactadas en Markdown. Usa la misma base que extractos.py.

  banco.py resumen [archivo.csv|.xlsx ...]    importa (si hay archivos) y da la foto general
  banco.py mes AAAA-MM                        detalle de un mes frente a la media
  banco.py buscar "texto"                     movimientos de un comercio o concepto, con total por mes
  banco.py comisiones                         comisiones, intereses y cuotas del banco
  banco.py recurrentes                        cargos que se repiten y subidas
  banco.py consulta "SELECT ... FROM movs"    cualquier otra pregunta (solo lectura)
Columnas de movs: fecha (AAAA-MM-DD), comercio, categoria, importe (gasto negativo), saldo, cuenta, concepto.
"""
import os
import sqlite3
import sys
from collections import defaultdict

import extractos as ex

e, dia = ex._eur, ex._dia
NO_CUENTA = (ex.INGRESOS, ex.TRASPASO)


def tabla(cabeceras, filas):
    limpio = lambda v: str(v).replace("|", " ").replace("\n", " ")
    return ["| " + " | ".join(cabeceras) + " |", "|" + "---|" * len(cabeceras)] + \
           ["| " + " | ".join(limpio(v) for v in f) + " |" for f in filas]


def por_mes(movs):
    meses = defaultdict(lambda: [0, 0])
    for m in movs:
        if m["categoria"] != ex.TRASPASO:
            meses[m["fecha"][:7]][0 if m["centimos"] > 0 else 1] += m["centimos"]
    return dict(sorted(meses.items()))


def saldos(db):
    """Último saldo conocido de cada cuenta."""
    return [(r["cuenta"] or "cuenta", r["fecha"], r["saldo"] / 100) for r in db.execute(
        "SELECT cuenta, fecha, saldo FROM mov m WHERE saldo IS NOT NULL AND rowid = (SELECT rowid FROM mov x "
        "WHERE x.cuenta=m.cuenta AND x.saldo IS NOT NULL ORDER BY fecha DESC, rowid DESC LIMIT 1)")]


def sumar(movs, campo):
    tot = defaultdict(lambda: [0, 0])
    for m in movs:
        if m["centimos"] < 0 and m["categoria"] not in NO_CUENTA:
            tot[m[campo]][0] -= m["centimos"]
            tot[m[campo]][1] += 1
    return sorted(tot.items(), key=lambda x: -x[1][0])


def comisiones(db):
    palabras = ("COMISION", "COMIS.", "INTERES", "MANTENIMIENTO", "DESCUBIERTO", "CUOTA TARJ", "LIQUIDACION", "PRESTAMO", "COFIDIS", "CETELEM")
    return [m for m in ex.movimientos(db) if any(p in ex.sin_acentos(m["concepto"]).upper() for p in palabras)]


def resumen(db):
    movs = ex.movimientos(db)
    if not movs:
        return "No tengo movimientos todavía: adjunta un extracto en CSV o Excel."
    out = [f"**{len(movs)} movimientos** del {dia(movs[-1]['fecha'])} al {dia(movs[0]['fecha'])}."]
    out += [f"**Saldo de {c}** a {dia(f)}: {e(v)}" for c, f, v in saldos(db)]
    meses = por_mes(movs)
    out += ["", "### Ingresos y gastos por mes"]
    out += tabla(["Mes", "Entra", "Sale", "Neto"], [(f"{m[5:]}/{m[:4]}", e(a), e(-b), e(a + b)) for m, (a, b) in
                 ((k, (v[0] / 100, v[1] / 100)) for k, v in list(meses.items())[-12:])])
    out += ["", "### En qué se va (todo el periodo)"]
    out += tabla(["Categoría", "Total", "Cargos"], [(k, e(v[0] / 100), v[1]) for k, v in sumar(movs, "categoria")[:8]])
    out += ["", "### Dónde más gastas"]
    out += tabla(["Comercio", "Total", "Cargos"], [(k, e(v[0] / 100), v[1]) for k, v in sumar(movs, "nombre")[:8]])
    grandes = sorted((m for m in movs if m["centimos"] < 0 and m["categoria"] != ex.TRASPASO), key=lambda m: m["centimos"])[:5]
    out += ["", "### Cargos más grandes"]
    out += [f"- {dia(m['fecha'])} · {m['nombre']}: {e(-m['centimos'] / 100)}" for m in grandes]
    banco = comisiones(db)
    if banco:
        out += ["", f"**Comisiones, intereses y préstamos:** {len(banco)} apuntes, neto {e(sum(m['centimos'] for m in banco) / 100)}."]
    return "\n".join(out)


def detalle_mes(db, mes):
    movs = ex.movimientos(db)
    del_mes = [m for m in movs if m["fecha"].startswith(mes)]
    if not del_mes:
        return f"No hay movimientos en {mes}."
    entra, sale = (v / 100 for v in por_mes(del_mes).get(mes, [0, 0]))
    otros = [m for m in movs if not m["fecha"].startswith(mes)]
    n = len(por_mes(otros)) or 1
    media = {k: v[0] / n / 100 for k, v in sumar(otros, "categoria")}
    out = [f"### {mes[5:]}/{mes[:4]}: entra {e(entra)}, sale {e(-sale)}, neto {e(entra + sale)}", ""]
    out += tabla(["Categoría", "Este mes", "Media otros meses"],
                 [(k, e(v[0] / 100), e(media.get(k, 0))) for k, v in sumar(del_mes, "categoria")[:10]])
    out += ["", "**Mayores cargos:**"]
    out += [f"- {dia(m['fecha'])} · {m['nombre']}: {e(-m['centimos'] / 100)}"
            for m in sorted((m for m in del_mes if m["centimos"] < 0), key=lambda m: m["centimos"])[:8]]
    return "\n".join(out)


def lista(movs, titulo):
    if not movs:
        return f"{titulo}: no encuentro nada."
    out = [f"### {titulo}: {len(movs)} apuntes, neto {e(sum(m['centimos'] for m in movs) / 100)}", ""]
    out += tabla(["Fecha", "Comercio", "Importe"], [(dia(m["fecha"]), m["nombre"], e(m["centimos"] / 100)) for m in movs[:30]])
    if len(movs) > 30:
        out.append(f"(se muestran los 30 más recientes de {len(movs)})")
    meses = defaultdict(int)
    for m in movs:
        meses[m["fecha"][:7]] += m["centimos"]
    out += ["", "Por mes: " + " · ".join(f"{k[5:]}/{k[:4]} {e(v / 100)}" for k, v in sorted(meses.items())[-12:])]
    return "\n".join(out)


def recurrentes(db):
    subs = [s for s in ex.suscripciones(db) if s["activa"]]
    if not subs:
        return "No detecto cargos recurrentes (hacen falta unos 3 meses)."
    nota = lambda s: f"subió: antes {e(s['subida']['antes'])}" if s["subida"] else (
        f"alto: habitual {e(s['pico']['habitual'])}" if s["pico"] else "")
    return "\n".join(tabla(["Comercio", "Cada", "Último", "Al año", "Aviso"],
                           [(s["comercio"], s["periodo"], e(s["ultimo"]), e(s["coste_anual"]), nota(s)) for s in subs]))


def consulta(sql):
    db = sqlite3.connect(f"file:{os.path.join(ex.DATOS, 'extractos.db')}?mode=ro", uri=True)
    permitido = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION)
    db.set_authorizer(lambda accion, *_: sqlite3.SQLITE_OK if accion in permitido else sqlite3.SQLITE_DENY)
    try:
        cur = db.execute(sql)
        filas = cur.fetchmany(61)
    except (sqlite3.Error, sqlite3.Warning) as err:
        return f"Consulta no válida: {err}. Solo SELECT sobre movs(fecha, comercio, categoria, importe, saldo, cuenta, concepto)."
    if not filas:
        return "Sin resultados."
    num = lambda v: f"{v:.2f}".replace(".", ",") if isinstance(v, float) else v
    out = tabla([c[0] for c in cur.description], [[num(v) for v in f] for f in filas[:60]])
    return "\n".join(out + (["(recortado a 60 filas: agrupa o filtra más)"] if len(filas) > 60 else []))


def main(argv):
    orden, args = (argv[0], argv[1:]) if argv else ("", [])
    db = ex.conectar()
    if orden == "resumen":
        for ruta in args:
            with open(ruta, "rb") as f:
                r = ex.importar(f.read(), os.path.basename(ruta))
            print(f"_{r['archivo']}: {r['nuevos']} movimientos nuevos, {r['repetidos']} ya estaban._\n")
        print(resumen(db))
    elif orden == "mes" and args:
        print(detalle_mes(db, args[0]))
    elif orden == "buscar" and args:
        print(lista(ex.movimientos(db, buscar=args[0]), f"«{args[0]}»"))
    elif orden == "comisiones":
        print(lista(comisiones(db), "Comisiones, intereses y préstamos"))
    elif orden == "recurrentes":
        print(recurrentes(db))
    elif orden == "consulta" and args:
        print(consulta(args[0]))
    else:
        print(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, OSError) as err:
        print(f"Error: {err}")
        sys.exit(1)

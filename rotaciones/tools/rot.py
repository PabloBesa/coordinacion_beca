#!/usr/bin/env python3
"""Herramienta de rotaciones becados TMT UC (solo biblioteca estándar).

Lee rotaciones/data/{plan,reglas,sotero}.json y permite:

  python3 rotaciones/tools/rot.py validar [--desde 2027-04] [--cohortes 2027,2026]
  python3 rotaciones/tools/rot.py becado "Nombre"          # calendario y totales de un becado
  python3 rotaciones/tools/rot.py mes 2027-08              # quién está dónde ese mes
  python3 rotaciones/tools/rot.py simular "Nombre|2027-08|HSR Trauma" ["Otro|2027-08|Rodilla UC" ...]
        # aplica cambios hipotéticos y muestra solo los problemas que aparecen o desaparecen

Opciones globales: --data DIR (por defecto rotaciones/data), --json (salida en JSON).

Las reglas por becado (plantilla, R1/R2/R3, externos, vacaciones) se revisan por defecto
solo para las cohortes planificadas por el solver con reglas v1.6 (2027 en adelante);
las cohortes anteriores siguieron la planilla histórica y se revisan con --cohortes.
"""
import argparse
import signal
import collections
import json
import os
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
DATA_DEF = os.path.normpath(os.path.join(AQUI, "..", "data"))

NO_CUENTA = {"Introducción", "Licencia", "Fuera con permiso", "Retirado"}
ALIAS = {"Traumatología Deportiva y Kinesiología": "Traumatología Deportiva"}


def norm(rot):
    return ALIAS.get(rot, rot)


# ---------- fechas ----------
def mes_add(mes, k):
    y, m = map(int, mes.split("-"))
    t = y * 12 + (m - 1) + k
    return f"{t // 12}-{t % 12 + 1:02d}"


def ventana(cohorte):
    """Meses 1..36 de la beca: cohorte-05 a (cohorte+3)-04."""
    return [mes_add(f"{int(cohorte)}-05", k) for k in range(36)]


def n_mes(cohorte, mes):
    y, m = map(int, mes.split("-"))
    return (y * 12 + m - 1) - (int(cohorte) * 12 + 4) + 1


def anio(reglas, n):
    for a, (lo, hi) in reglas["anios"].items():
        if lo <= n <= hi:
            return a
    return "?"


# ---------- carga ----------
def cargar(data_dir):
    plan = json.load(open(os.path.join(data_dir, "plan.json"), encoding="utf-8"))["rows"]
    reg_raw = json.load(open(os.path.join(data_dir, "reglas.json"), encoding="utf-8"))
    sotero = json.load(open(os.path.join(data_dir, "sotero.json"), encoding="utf-8"))["rows"]
    reglas = None
    for m in reg_raw.get("meta", []):
        if m.get("lang") == "json":
            reglas = json.loads(m["value"])
    if reglas is None:
        sys.exit("reglas.json no trae el bloque JSON de reglas en 'meta'.")
    return plan, reg_raw["rows"], reglas, sotero


def catalogo(plan):
    """rotación -> (sede, equipo) según lo que ya aparece en el plan."""
    cat = {}
    for a in plan:
        cat.setdefault(a["rotacion"], (a["sede"], a["equipo"]))
    return cat


# ---------- validación ----------
def problemas(plan, filas_reglas, reglas, sotero, desde=None, cohortes=None):
    out = []

    def add(tipo, gravedad, clave, texto):
        out.append({"tipo": tipo, "gravedad": gravedad, "clave": clave, "texto": texto})

    en_rango = (lambda mes: mes >= desde) if desde else (lambda mes: True)
    cohortes_todas = sorted({a["cohorte"] for a in plan})
    if cohortes is None:
        cohortes = [c for c in cohortes_todas if int(c) >= int(reglas["cohorte"]["inicio"][:4])]

    # duplicados
    vistos = collections.Counter((a["becado"], a["mes"]) for a in plan)
    for (b, mes), k in vistos.items():
        if k > 1 and en_rango(mes):
            add("duplicado", "error", f"dup|{b}|{mes}", f"{b} tiene {k} rotaciones en {mes}")

    # 1. cupos mensuales UC (tipo cupo)
    cupos = [r for r in filas_reglas if r["tipo"] == "cupo"]
    n = collections.Counter((a["mes"], a["rotacion"]) for a in plan)
    meses = sorted({a["mes"] for a in plan})
    for mes in meses:
        if not en_rango(mes):
            continue
        for c in cupos:
            v = n.get((mes, c["rotacion"]), 0)
            if v < c["minimo"]:
                add("cupo_bajo", "error", f"cupo|{mes}|{c['rotacion']}",
                    f"{mes} {c['rotacion']}: {v} becados, mínimo {c['minimo']}")
            elif v > c["maximo"]:
                add("cupo_sobre", "error", f"cupo|{mes}|{c['rotacion']}",
                    f"{mes} {c['rotacion']}: {v} becados, máximo {c['maximo']}")

    # 2. Sótero total (UC + otras universidades)
    cupo_hsr = {r["rotacion"][4:]: r["maximo"] for r in filas_reglas if r["tipo"] == "cupo_sotero_total"}
    uc = collections.Counter((a["mes"], a["equipo"]) for a in plan if a["sede"] == "HSR" and a["equipo"])
    otras = collections.Counter()
    for s in sotero:
        if s["universidad"] == "Otras":
            otras[(s["mes"], s["equipo"])] += int(s["residentes"])
    for (mes, eq) in set(uc) | set(otras):
        if not en_rango(mes) or eq not in cupo_hsr:
            continue
        u, o = uc.get((mes, eq), 0), otras.get((mes, eq), 0)
        if u + o > cupo_hsr[eq]:
            add("sotero_sobre", "error", f"hsr|{mes}|{eq}",
                f"{mes} HSR {eq}: {u} UC + {o} otras = {u + o}, máximo {cupo_hsr[eq]}")

    # 3. tope por cohorte y mes
    tope = reglas.get("cupo_cohorte_por_mes", {})
    por_coh = collections.Counter((a["cohorte"], a["mes"], a["rotacion"]) for a in plan
                                  if a["rotacion"] not in NO_CUENTA)
    for (c, mes, rot), k in por_coh.items():
        if c not in cohortes or not en_rango(mes):
            continue
        lim = tope.get(rot, tope.get("default", 1))
        if k > lim:
            add("cohorte_mes", "aviso", f"coh|{c}|{mes}|{rot}",
                f"Cohorte {c}, {mes}: {k} becados en {rot}, tope {lim}")

    # 4. reglas por becado
    por_b = collections.defaultdict(dict)
    coh_de = {}
    for a in plan:
        por_b[a["becado"]][a["mes"]] = a
        coh_de[a["becado"]] = a["cohorte"]
    plantilla = {norm(k): v for k, v in reglas["plantilla"].items()}
    solo_r1 = {norm(x) for x in reglas["solo_R1"]}
    solo_r2r3 = {norm(x) for x in reglas["solo_R2_R3"]}
    vent_vac = [range(lo, hi + 1) for lo, hi in reglas["ventanas_vacaciones"]]
    ext_r1 = reglas.get("mes_externo_R1", {})
    ext_r1_meses = range(ext_r1.get("meses", [0, -1])[0], ext_r1.get("meses", [0, -1])[1] + 1)
    ext_r1_por_mes = collections.Counter()

    for b, cal in sorted(por_b.items()):
        c = coh_de[b]
        if c not in cohortes:
            continue
        retiro = min((m for m, a in cal.items() if a["rotacion"] == "Retirado"), default=None)
        if retiro:
            continue  # retirados: no se exige plantilla
        v = ventana(c)
        faltan = [m for m in v if m not in cal and en_rango(m)]
        if faltan:
            add("sin_asignar", "error", f"gap|{b}",
                f"{b} ({c}): {len(faltan)} meses sin asignar ({', '.join(faltan[:6])}{'…' if len(faltan) > 6 else ''})")
        cuenta = collections.Counter()
        hsr = hlf = 0
        ext_sub = collections.Counter()
        previo_uc = set()
        anterior = None
        for m in v:
            a = cal.get(m)
            if not a:
                anterior = None
                continue
            rot = norm(a["rotacion"])
            nm = n_mes(c, m)
            r = anio(reglas, nm)
            if rot not in NO_CUENTA:
                cuenta[rot] += 1
            if a["sede"] in ("HSR", "HLF"):
                hsr += a["sede"] == "HSR"
                hlf += a["sede"] == "HLF"
                ext_sub[rot] += 1
                if r == "R1":
                    if nm in ext_r1_meses and (not ext_r1.get("requiere_equipo_uc_previo") or a["equipo"] in previo_uc):
                        ext_r1_por_mes[m] += 1
                    else:
                        add("externo_R1", "error", f"extR1|{b}|{m}",
                            f"{b}: {rot} en {m} (mes {nm}, R1); externos solo desde R2"
                            + (f" o en meses {ext_r1_meses.start}-{ext_r1_meses.stop - 1} con equipo UC previo" if ext_r1 else ""))
            if a["sede"] == "UC" and a["equipo"]:
                previo_uc.add(a["equipo"])
            if rot in solo_r1 and r != "R1":
                add("solo_R1", "error", f"r1|{b}|{m}", f"{b}: {rot} en {m} (mes {nm}, {r}); es solo R1")
            if rot in solo_r2r3 and r == "R1":
                add("solo_R2R3", "error", f"r23|{b}|{m}", f"{b}: {rot} en {m} (mes {nm}, R1); es solo R2/R3")
            if rot == "Vacaciones" and not any(nm in w for w in vent_vac):
                add("vacaciones_fuera", "aviso", f"vac|{b}|{m}",
                    f"{b}: Vacaciones en {m} (mes {nm}), fuera de las ventanas {reglas['ventanas_vacaciones']}")
            if anterior and rot == anterior and rot in reglas["equipos_uc_dos_pasadas"]:
                add("mismo_equipo_seguido", "aviso", f"seg|{b}|{m}", f"{b}: {rot} dos meses seguidos ({mes_add(m, -1)} y {m})")
            anterior = rot
        for rot, k in plantilla.items():
            if cuenta.get(rot, 0) != k:
                add("plantilla", "error", f"pl|{b}|{rot}", f"{b} ({c}): {rot} {cuenta.get(rot, 0)} meses, plantilla {k}")
        inf = reglas["infantil"]
        if not inf["min"] <= cuenta.get("Infantil", 0) <= inf["max"]:
            add("plantilla", "error", f"pl|{b}|Infantil", f"{b} ({c}): Infantil {cuenta.get('Infantil', 0)} meses, debe ser {inf['min']}-{inf['max']}")
        tot = reglas["hsr_hlf_total"]
        if not tot["min"] <= hsr + hlf <= tot["max"]:
            add("externos_total", "error", f"ext|{b}", f"{b} ({c}): HSR+HLF = {hsr + hlf}, debe ser {tot['min']}-{tot['max']}")
        if abs(hsr - hlf) > reglas["diferencia_hsr_hlf_por_becado"]:
            add("externos_balance", "aviso", f"bal|{b}", f"{b} ({c}): HSR {hsr} vs HLF {hlf}, diferencia > {reglas['diferencia_hsr_hlf_por_becado']}")
        for rot, k in ext_sub.items():
            if k > reglas["max_misma_subrotacion_externa"]:
                add("externo_repetido", "error", f"rep|{b}|{rot}", f"{b}: {rot} {k} veces, máximo {reglas['max_misma_subrotacion_externa']}")
        for rot, k in reglas.get("minimos_externos", {}).items():
            if ext_sub.get(rot, 0) < k:
                add("minimo_externo", "error", f"min|{b}|{rot}", f"{b} ({c}): {rot} {ext_sub.get(rot, 0)} veces, mínimo {k}")
        if cuenta.get("Optativo"):
            ult = [norm(cal[m]["rotacion"]) for m in v[-6:] if m in cal]
            if ult.count("Optativo") < cuenta["Optativo"]:
                add("optativo_no_final", "aviso", f"opt|{b}", f"{b}: Optativo no está todo en los últimos 6 meses")

    for m, k in ext_r1_por_mes.items():
        if k > ext_r1.get("max_becados_por_mes", 99):
            add("externo_R1_mes", "error", f"extR1mes|{m}", f"{m}: {k} becados R1 en externos, máximo {ext_r1['max_becados_por_mes']}")

    return out


# ---------- comandos ----------
def imprimir(probs, como_json):
    if como_json:
        print(json.dumps(probs, ensure_ascii=False, indent=1))
        return
    if not probs:
        print("Sin problemas.")
        return
    por_tipo = collections.defaultdict(list)
    for p in probs:
        por_tipo[(p["gravedad"], p["tipo"])].append(p)
    errores = sum(p["gravedad"] == "error" for p in probs)
    print(f"{errores} errores, {len(probs) - errores} avisos\n")
    for (g, t), ps in sorted(por_tipo.items()):
        print(f"## {g.upper()} · {t} ({len(ps)})")
        for p in ps:
            print("  - " + p["texto"])
        print()


def cmd_validar(a, plan, fr, reglas, sot):
    coh = a.cohortes.split(",") if a.cohortes else None
    if a.cohortes == "todas":
        coh = sorted({x["cohorte"] for x in plan})
    imprimir(problemas(plan, fr, reglas, sot, a.desde, coh), a.json)


def buscar_becado(plan, nombre):
    nombres = sorted({x["becado"] for x in plan})
    exact = [n for n in nombres if n.lower() == nombre.lower()]
    if exact:
        return exact[0]
    parc = [n for n in nombres if nombre.lower() in n.lower()]
    if len(parc) == 1:
        return parc[0]
    sys.exit(f"Becado '{nombre}' no encontrado o ambiguo. Coincidencias: {parc or 'ninguna'}")


def cmd_becado(a, plan, fr, reglas, sot):
    b = buscar_becado(plan, a.nombre)
    filas = sorted((x for x in plan if x["becado"] == b), key=lambda x: x["mes"])
    c = filas[0]["cohorte"]
    if a.json:
        print(json.dumps(filas, ensure_ascii=False, indent=1))
        return
    print(f"# {b} — cohorte {c}\n")
    for x in filas:
        nm = n_mes(c, x["mes"])
        extra = f"  (antes: {x['antes']})" if x["antes"] else ""
        print(f"{x['mes']}  mes {nm:>2} {anio(reglas, nm):>2}  {x['rotacion']}{extra}  [{x['origen']}]")
    cnt = collections.Counter(norm(x["rotacion"]) for x in filas if x["rotacion"] not in NO_CUENTA)
    print("\nTotales:", ", ".join(f"{k} {v}" for k, v in sorted(cnt.items())))
    probs = [p for p in problemas(plan, fr, reglas, sot, cohortes=[c]) if b in p["texto"]]
    print()
    imprimir(probs, False)


def cmd_mes(a, plan, fr, reglas, sot):
    filas = sorted((x for x in plan if x["mes"] == a.mes), key=lambda x: (x["rotacion"], x["becado"]))
    if a.json:
        print(json.dumps(filas, ensure_ascii=False, indent=1))
        return
    g = collections.defaultdict(list)
    for x in filas:
        g[x["rotacion"]].append(f"{x['becado']} ({x['cohorte']})")
    for rot, bs in sorted(g.items()):
        print(f"{rot:<26} {len(bs)}  " + "; ".join(bs))


def cmd_simular(a, plan, fr, reglas, sot):
    cat = catalogo(plan)
    nuevo = [dict(x) for x in plan]
    for cambio in a.cambios:
        try:
            nombre, mes, rot = [s.strip() for s in cambio.split("|")]
        except ValueError:
            sys.exit(f"Cambio mal formado: '{cambio}'. Formato: 'Becado|AAAA-MM|Rotación'")
        b = buscar_becado(plan, nombre)
        if rot not in cat:
            sys.exit(f"Rotación '{rot}' desconocida. Opciones: {sorted(cat)}")
        sede, eq = cat[rot]
        fila = next((x for x in nuevo if x["becado"] == b and x["mes"] == mes), None)
        if fila is None:
            coh = next(x["cohorte"] for x in plan if x["becado"] == b)
            fila = {"becado": b, "cohorte": coh, "mes": mes, "antes": "", "destino": "", "optativo_confirmado": ""}
            nuevo.append(fila)
            antes = "(vacío)"
        else:
            antes = fila["rotacion"]
        fila.update(rotacion=rot, sede=sede, equipo=eq, celda=f"{rot} (antes: {antes})", origen="Simulación", antes=antes)
        print(f"{b} {mes}: {antes} → {rot}")
    coh = sorted({x["cohorte"] for x in plan}) if a.cohortes == "todas" else (a.cohortes.split(",") if a.cohortes else None)
    p0 = {p["clave"]: p for p in problemas(plan, fr, reglas, sot, a.desde, coh)}
    p1 = {p["clave"]: p for p in problemas(nuevo, fr, reglas, sot, a.desde, coh)}
    nuevos = [p1[k] for k in p1 if k not in p0 or p1[k]["texto"] != p0[k]["texto"]]
    resueltos = [p0[k] for k in p0 if k not in p1]
    if a.json:
        print(json.dumps({"nuevos": nuevos, "resueltos": resueltos}, ensure_ascii=False, indent=1))
        return
    print("\n### Problemas nuevos o que cambian")
    imprimir(nuevos, False)
    print("### Problemas que se resuelven")
    imprimir(resueltos, False)
    print("VEREDICTO:", "factible sin errores nuevos" if not any(p["gravedad"] == "error" for p in nuevos) else "genera errores; requiere compensar")


def main():
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=DATA_DEF)
    ap.add_argument("--json", action="store_true")
    sp = ap.add_subparsers(dest="cmd", required=True)
    v = sp.add_parser("validar")
    v.add_argument("--desde", help="solo meses desde AAAA-MM")
    v.add_argument("--cohortes", help="lista separada por comas, o 'todas'")
    b = sp.add_parser("becado")
    b.add_argument("nombre")
    m = sp.add_parser("mes")
    m.add_argument("mes")
    s = sp.add_parser("simular")
    s.add_argument("cambios", nargs="+")
    s.add_argument("--desde")
    s.add_argument("--cohortes")
    a = ap.parse_args()
    plan, fr, reglas, sot = cargar(a.data)
    {"validar": cmd_validar, "becado": cmd_becado, "mes": cmd_mes, "simular": cmd_simular}[a.cmd](a, plan, fr, reglas, sot)


if __name__ == "__main__":
    main()

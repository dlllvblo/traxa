"""Reporte ejecutivo de TRAXA: página imprimible (PDF) y descarga en Word.

Se conecta desde app.py con dos líneas:
    import reporte
    reporte.registrar(app, sys.modules[__name__])
"""
import io
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

MX = timezone(timedelta(hours=-6))   # hora del centro de México (el servidor corre en UTC)

from flask import jsonify, render_template, request, send_file

N = None   # módulo principal (app.py): ahí viven la lectura del Sheet y los catálogos

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
_MINUSCULAS = {"de", "del", "la", "las", "los", "y", "e"}

SYSTEM_RESUMEN_REPORTE = (
    "Redactas el párrafo de resumen de un reporte ejecutivo de actividades de campo "
    "de proyectos ferroviarios (SEDATU / Registro Agrario Nacional).\n"
    "Reglas:\n"
    "- UN solo párrafo, de 70 a 110 palabras, en pasado, tono institucional, claro y directo.\n"
    "- Usa ÚNICAMENTE las cifras y nombres que se te dan; no inventes ni estimes nada.\n"
    "- Menciona el periodo, el total de actividades, los proyectos con mayor carga, "
    "las categorías principales y las dependencias con mayor participación.\n"
    "- Sin viñetas, sin encabezado, sin comillas, sin preguntas.\n"
    "- Responde SOLO con el párrafo."
)


# Pasa "SAN LUIS POTOSÍ" a "San Luis Potosí" (de, del, la... en minúscula).
def _titulo(s):
    palabras = str(s or "").strip().lower().split()
    return " ".join(p if (i and p in _MINUSCULAS) else p[:1].upper() + p[1:]
                    for i, p in enumerate(palabras))


# Fecha de la fila (acepta dd/mm/aaaa y mm/dd/aaaa); None si no es legible.
def _fecha(f):
    s = str(f.get("FECHA Y HORA", "")).split()
    if not s:
        return None
    partes = s[0].replace("-", "/").split("/")
    if len(partes) != 3:
        return None
    d, m, a = partes
    if len(a) == 2:
        a = "20" + a
    try:
        if int(m) > 12 and int(d) <= 12:
            d, m = m, d
        return datetime(int(a), int(m), int(d)).date()
    except (ValueError, TypeError):
        return None


# Hora HH:MM de la fila ("" si no trae).
def _hora(f):
    partes = str(f.get("FECHA Y HORA", "")).split(maxsplit=1)
    m = re.search(r"\d{1,2}:\d{2}", partes[1]) if len(partes) > 1 else None
    return m.group(0).zfill(5) if m else ""


def _fecha_larga(d):
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


# Rango pedido en la URL (?desde=AAAA-MM-DD&hasta=AAAA-MM-DD).
# Sin fechas: del 1 de enero del año en curso a hoy.
def _rango():
    hoy = datetime.now(MX).date()
    d, h = request.args.get("desde"), request.args.get("hasta")
    desde = datetime.strptime(d, "%Y-%m-%d").date() if d else hoy.replace(month=1, day=1)
    hasta = datetime.strptime(h, "%Y-%m-%d").date() if h else hoy
    return (hasta, desde) if desde > hasta else (desde, hasta)


def _lista(contador, tope=None):
    return [{"nombre": k, "n": v} for k, v in contador.most_common(tope)]


# Lee el Sheet y arma todos los números del reporte para el rango dado.
def datos(desde, hasta):
    inv = {N._norm(v): k for k, v in N.mapa_proyectos.items()}   # mismo cotejo que el dashboard
    import mapa                                    # aquí y no arriba: mapa.py importa de reporte.py
    import tara_consultas                          # igual: tara_consultas.py importa de reporte.py
    proy, edo, dep, cat, prop, mun, por_dia, emp = (Counter() for _ in range(8))
    actividades, sin_fecha, sin_categoria = [], 0, 0

    filas = N._filas_hoja_principal()
    # Nombre de cada estado tal como viene en la columna ESTADO, en tipo título.
    etiqueta = {tara_consultas._edo(f["ESTADO"]): _titulo(f["ESTADO"]) for f in filas if (f.get("ESTADO") or "").strip()}

    for f in filas:
        if not any((v or "").strip() for v in f.values()):
            continue                                    # renglón vacío
        d = _fecha(f)
        if d is None:
            sin_fecha += 1
            continue
        if d < desde or d > hasta:
            continue

        clave = inv.get(N._norm(f.get("PROYECTO FERROVIARIO")), "OTRO")
        proy[clave] += 1

        estado = _titulo(f.get("ESTADO"))
        for c, txt in tara_consultas.estados_fila(f).items():   # una por cada estado que toca
            edo[etiqueta.get(c, _titulo(txt))] += 1
        municipio = _titulo(f.get("MUNICIPIO"))
        idxs = mapa.ubicar(f.get("ESTADO"), f.get("MUNICIPIO"))
        for i in idxs:                             # la actividad suma en cada municipio donde se hizo
            p = N.MUN_PROPS[i]
            mun[f"{p['NOM_MUN']}, {p['NOM_ENT']}"] += 1
        if municipio and not idxs:                 # no reconocido en INEGI: se queda como viene
            mun[f"{municipio}, {estado}" if estado else municipio] += 1

        celda = N._sin_acentos(str(f.get("DEPENDENCIAS PARTICIPANTES", "")).upper())
        for canon, patrones in N._DEP_PATRONES.items():
            if any(p.search(celda) for p in patrones):
                dep[canon] += 1
        for canon, patrones in N._EMP_PATRONES.items():
            if any(p.search(celda) for p in patrones):
                emp[canon] += 1

        # Mismo criterio que la pantalla de Conteo, para que los números coincidan.
        hits = N.clasificar_actividad(f.get("TIPO DE SOLICITUD", ""),
                                      f.get("ACTIVIDADES DESARROLLADAS", ""))
        if not hits:
            sin_categoria += 1
        for nombre_cat in {c for c, _ in hits}:     # la 3 con dos subcategorías cuenta una vez
            cat[re.sub(r"^\d+\.\s*", "", nombre_cat)] += 1

        tipo = re.sub(r"\s+", " ", f.get("TIPO DE PROPIEDAD", "") or "").strip()
        prop[_titulo(tipo) if tipo and tipo.upper() != "N/A" else "Sin dato"] += 1

        por_dia[d] += 1
        actividades.append((d, _hora(f), {
            "fecha": d.strftime("%d/%m/%Y"),
            "hora": _hora(f),
            "proyecto": clave,
            "municipio": municipio,
            "estado": estado,
            "actividad": (f.get("TIPO DE SOLICITUD") or "").strip(),
            "dependencias": (f.get("DEPENDENCIAS PARTICIPANTES") or "").strip(),
        }))

    # Evolución: por día si el rango es de hasta un mes; si no, por mes.
    if (hasta - desde).days <= 31:
        unidad = "día"
        puntos = [{"etiqueta": d.strftime("%d/%m"), "n": n} for d, n in sorted(por_dia.items())]
    else:
        unidad = "mes"
        por_mes = Counter()
        for d, n in por_dia.items():
            por_mes[(d.year, d.month)] += n
        puntos = [{"etiqueta": f"{MESES[m - 1][:3]} {a}", "n": n}
                  for (a, m), n in sorted(por_mes.items())]

    proyectos = []
    for clave, n in proy.most_common():
        nombre = (re.sub(r"^\d+\.\s*", "", N.mapa_proyectos[clave])
                  if clave in N.mapa_proyectos else "Sin proyecto reconocido")
        proyectos.append({"clave": clave, "nombre": nombre, "n": n})

    actividades.sort(key=lambda t: (t[0], t[1] or "99:99"))
    total = sum(proy.values())
    return {
        "ventana": {
            "desde": desde.strftime("%d/%m/%Y"), "hasta": hasta.strftime("%d/%m/%Y"),
            "desde_iso": desde.isoformat(), "hasta_iso": hasta.isoformat(),
            "desde_txt": _fecha_larga(desde), "hasta_txt": _fecha_larga(hasta),
        },
        "generado": datetime.now(MX).strftime("%d/%m/%Y %H:%M"),
        "total": total,
        "dias_con_actividad": len(por_dia),
        "proyectos": proyectos,
        "estados": _lista(edo),
        "dependencias": _lista(dep),
        "empresas": _lista(emp),
        "categorias": _lista(cat),
        "sin_categoria": sin_categoria,
        "propiedad": _lista(prop),
        "municipios": _lista(mun, 10),
        "serie": {"unidad": unidad, "puntos": puntos},
        "actividades": [a for _, _, a in actividades],
        "sin_fecha": sin_fecha,
    }


def _enumerar(nombres):
    nombres = list(nombres)
    if len(nombres) <= 1:
        return "".join(nombres)
    return ", ".join(nombres[:-1]) + " y " + nombres[-1]


# Párrafo armado solo con las cifras; se usa si Haiku no responde.
def _resumen_base(d):
    v = d["ventana"]
    if not d["total"]:
        return f"Del {v['desde_txt']} al {v['hasta_txt']} no se registraron actividades."
    partes = [
        f"Del {v['desde_txt']} al {v['hasta_txt']} se registraron {d['total']} actividades "
        f"en {len([p for p in d['proyectos'] if p['clave'] != 'OTRO'])} proyectos ferroviarios "
        f"y {len(d['estados'])} estados, distribuidas en {d['dias_con_actividad']} días con actividad."
    ]
    if d["proyectos"]:
        p = d["proyectos"][0]
        partes.append(f"El proyecto con mayor carga fue {p['nombre']} ({p['clave']}) con {p['n']} "
                      f"actividades ({round(p['n'] / d['total'] * 100)}% del total).")
    if d["categorias"]:
        c = d["categorias"][0]
        partes.append(f"La categoría más frecuente fue {c['nombre']} ({c['n']}).")
    if d["dependencias"]:
        partes.append("Las dependencias con mayor participación fueron "
                      + _enumerar(f"{x['nombre']} ({x['n']})" for x in d["dependencias"][:3]) + ".")
    return " ".join(partes)


# Resumen redactado por Haiku a partir de las cifras; si falla, el párrafo base.
def resumen(d):
    base = _resumen_base(d)
    if not d["total"]:
        return base
    v = d["ventana"]
    hechos = "\n".join([
        f"Periodo: del {v['desde_txt']} al {v['hasta_txt']}",
        f"Total de actividades: {d['total']}",
        f"Días con actividad: {d['dias_con_actividad']}",
        "Proyectos (actividades): " + "; ".join(f"{p['nombre']} [{p['clave']}]: {p['n']}" for p in d["proyectos"][:6]),
        "Estados: " + "; ".join(f"{x['nombre']}: {x['n']}" for x in d["estados"][:6]),
        "Categorías: " + "; ".join(f"{x['nombre']}: {x['n']}" for x in d["categorias"][:5]),
        "Dependencias participantes: " + "; ".join(f"{x['nombre']}: {x['n']}" for x in d["dependencias"][:6]),
    ])
    texto = N._llamar_haiku(SYSTEM_RESUMEN_REPORTE, hechos, 400, 0.4, "reporte")
    malo = (not texto or "?" in texto or len(texto) > 1100 or len(texto.split()) < 25
            or re.search(r"(?i)(necesito que|proporci[oó]n|por favor|no puedo|no cuento con)", texto))
    return base if malo else " ".join(texto.split())


# Arma el archivo de Word con el mismo contenido que la página.
def _word(d):
    import html
    import os
    from docx import Document
    from docx.oxml import parse_xml
 
    GUINDA, DORADO, ARENA, GRIS, LINEA = "691C32", "A57F2C", "F5F0E8", "6F6F6F", "D9CBB4"
    ANCHO = 8838                                  # ancho útil de la hoja en twips (carta, márgenes de 3 cm)
    W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    SIN = "".join(f'<w:{x} w:val="nil"/>' for x in ("top", "left", "bottom", "right", "insideH", "insideV"))
    LINEAS = (f'<w:top w:val="nil"/><w:left w:val="nil"/><w:bottom w:val="single" w:sz="6" w:color="{GUINDA}"/>'
              f'<w:right w:val="nil"/><w:insideH w:val="single" w:sz="4" w:color="{LINEA}"/><w:insideV w:val="nil"/>')
 
    # Un tramo de texto con su formato (tamaño en medios puntos: 18 = 9 pt).
    def run(t, sz=18, b=False, color=None, caps=False):
        rpr = ('<w:rFonts w:ascii="Noto Sans" w:eastAsia="Noto Sans" w:hAnsi="Noto Sans" w:cs="Noto Sans"/>'
               + ("<w:b/><w:bCs/>" if b else "") + ("<w:caps/>" if caps else "")
               + (f'<w:color w:val="{color}"/>' if color else "")
               + f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/><w:lang w:val="es-MX"/>')
        return f'<w:r><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{html.escape(str(t), quote=False)}</w:t></w:r>'
 
    # Un párrafo; el orden dentro de pPr importa (keepNext, pageBreakBefore, pBdr, spacing, jc).
    def par(runs, jc="left", antes=0, despues=0, junto=False, salto=False, borde=None, linea=None):
        ppr = (("<w:keepNext/>" if junto else "") + ("<w:pageBreakBefore/>" if salto else "")
               + (f'<w:pBdr><w:bottom w:val="single" w:sz="8" w:space="2" w:color="{borde}"/></w:pBdr>' if borde else "")
               + f'<w:spacing w:before="{antes}" w:after="{despues}"'
               + (f' w:line="{linea}" w:lineRule="auto"' if linea else "") + "/>" + f'<w:jc w:val="{jc}"/>')
        return f"<w:p><w:pPr>{ppr}</w:pPr>{runs}</w:p>"
 
    def celda(contenido, w, fondo=None, arriba=False, margen=None):
        return (f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
                + (f'<w:shd w:val="clear" w:color="auto" w:fill="{fondo}"/>' if fondo else "")
                + (f'<w:tcMar><w:top w:w="{margen}" w:type="dxa"/><w:bottom w:w="{margen}" w:type="dxa"/></w:tcMar>' if margen is not None else "")
                + f'<w:vAlign w:val="{"top" if arriba else "center"}"/></w:tcPr>{contenido}</w:tc>')
 
    def tbl(filas, anchos, bordes, margen=85):
        grid = "".join(f'<w:gridCol w:w="{a}"/>' for a in anchos)
        return (f'<w:tbl><w:tblPr><w:tblW w:w="{sum(anchos)}" w:type="dxa"/><w:tblBorders>{bordes}</w:tblBorders>'
                f'<w:tblLayout w:type="fixed"/><w:tblCellMar><w:left w:w="{margen}" w:type="dxa"/>'
                f'<w:right w:w="{margen}" w:type="dxa"/></w:tblCellMar></w:tblPr><w:tblGrid>{grid}</w:tblGrid>{"".join(filas)}</w:tbl>')
 
    # Barra dorada proporcional al % (una tablita de 2 celdas: llena y vacía).
    def barra(pct, w):
        a = max(int(w * pct / 100), 20)
        vacia = lambda ww, f: (f'<w:tc><w:tcPr><w:tcW w:w="{ww}" w:type="dxa"/><w:shd w:val="clear" w:color="auto" w:fill="{f}"/></w:tcPr>'
                               '<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="120" w:lineRule="exact"/></w:pPr></w:p></w:tc>')
        fila = f'<w:tr><w:trPr><w:trHeight w:val="120" w:hRule="exact"/></w:trPr>{vacia(a, DORADO)}{vacia(w - a, "EFE7DA")}</w:tr>'
        # Una celda de Word siempre debe terminar en párrafo, aunque contenga una tabla.
        return tbl([fila], [a, w - a], SIN, 0) + '<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/></w:pPr></w:p>'
 
    # Tabla de datos: encabezado guinda que se repite en cada hoja y renglones con franja arena.
    def tabla(encabezados, filas, anchos, alin, col_barra=None, porcentajes=None, clave=False):
        if not filas:
            return par(run("Sin registros en el periodo.", 16, color=GRIS), despues=80)
        out = ['<w:tr><w:trPr><w:tblHeader/><w:trHeight w:val="300"/></w:trPr>'
               + "".join(celda(par(run(e, 15, True, "FFFFFF", True), a), w, GUINDA) for e, w, a in zip(encabezados, anchos, alin))
               + "</w:tr>"]
        for i, f in enumerate(filas):
            fondo = ARENA if i % 2 else None
            celdas = []
            for j, (valor, w, a) in enumerate(zip(f, anchos, alin)):
                if j == col_barra:
                    celdas.append(celda(barra(porcentajes[i], w - 170), w, fondo))
                else:
                    resalta = clave and j == 0          # la clave del proyecto va en guinda y negritas
                    celdas.append(celda(par(run(valor, 16, resalta, GUINDA if resalta else None), a), w, fondo))
            out.append('<w:tr><w:trPr><w:cantSplit/><w:trHeight w:val="260"/></w:trPr>' + "".join(celdas) + "</w:tr>")
        return tbl(out, anchos, LINEAS)
 
    def titulo(t, salto=False):
        return par(run(t.upper(), 19, True, GUINDA), antes=200, despues=80, junto=True, salto=salto, borde=DORADO)
 
    # Dos bloques lado a lado (tabla sin bordes de 3 columnas: bloque, espacio, bloque).
    def lado(a, b, wa, hueco=280):
        wb = ANCHO - wa - hueco
        fin = '<w:p><w:pPr><w:spacing w:after="0"/></w:pPr></w:p>'
        return tbl(["<w:tr>" + celda(a + fin, wa, arriba=True) + celda("<w:p/>", hueco) + celda(b + fin, wb, arriba=True) + "</w:tr>"],
                   [wa, hueco, wb], SIN)
 
    def pct(n):
        return round(n / d["total"] * 100) if d["total"] else 0
 
    v = d["ventana"]
    cuerpo = [
        par(run("REPORTE EJECUTIVO DE ACTIVIDADES", 26, True, GUINDA), "center", despues=20),
        par(run("TRAXA · Seguimiento de la agenda de campo del Proyecto Ferroviario", 17, True, DORADO), "center", despues=20),
        par(run(f"Del {v['desde_txt']} al {v['hasta_txt']}", 17, color=GRIS), "center", despues=200),
    ]
 
    # Indicadores: número grande en guinda con su etiqueta abajo.
    kpis = [(d["total"], "Actividades"),
            (len([p for p in d["proyectos"] if p["clave"] != "OTRO"]), "Proyectos ferroviarios"),
            (len(d["estados"]), "Estados"),
            (len(d["dependencias"]), "Dependencias")]
    w = ANCHO // 4
    bordes_kpi = (f'<w:top w:val="single" w:sz="12" w:color="{DORADO}"/><w:left w:val="nil"/>'
                  f'<w:bottom w:val="single" w:sz="4" w:color="{LINEA}"/><w:right w:val="nil"/>'
                  f'<w:insideH w:val="nil"/><w:insideV w:val="single" w:sz="4" w:color="{LINEA}"/>')
    cuerpo.append(tbl(["<w:tr>" + "".join(
        celda(par(run(f"{n:,}", 40, True, GUINDA), "center") + par(run(e.upper(), 13, True, GRIS), "center", despues=40), w, margen=60)
        for n, e in kpis) + "</w:tr>"], [w] * 4, bordes_kpi))
 
    cuerpo.append(titulo("Resumen ejecutivo"))
    cuerpo.append(par(run(d.get("resumen") or _resumen_base(d), 18), "both", linea=276))
 
    cuerpo.append(titulo("Actividades por proyecto ferroviario"))
    cuerpo.append(tabla(["Clave", "Proyecto", "Actividades", "%", "Participación"],
                        [(x["clave"], x["nombre"], x["n"], f"{pct(x['n'])}%", "") for x in d["proyectos"]],
                        [900, 3300, 1250, 800, 2588], ["left", "left", "center", "center", "left"],
                        col_barra=4, porcentajes=[pct(x["n"]) for x in d["proyectos"]], clave=True))
 
    cuerpo.append(titulo("Actividades por categoría", salto=True))
    cats = [(x["nombre"], x["n"]) for x in d["categorias"]]
    if d["sin_categoria"]:
        cats.append(("Sin categoría asignada", d["sin_categoria"]))
    cuerpo.append(tabla(["Categoría", "Conceptos"], cats, [7238, 1600], ["left", "center"]))
 
    # Estado (con barras) a la izquierda; tipo de propiedad y serie de tiempo a la derecha.
    unidad = d["serie"]["unidad"]
    izq = titulo("Distribución por estado") + tabla(
        ["Estado", "Act.", "%", ""], [(x["nombre"], x["n"], f"{pct(x['n'])}%", "") for x in d["estados"]],
        [1700, 800, 700, 1800], ["left", "center", "center", "left"],
        col_barra=3, porcentajes=[pct(x["n"]) for x in d["estados"]])
    der = (titulo("Tipo de propiedad") + tabla(["Tipo", "Act.", "%"],
                                                [(x["nombre"], x["n"], f"{pct(x['n'])}%") for x in d["propiedad"]],
                                                [1558, 1000, 1000], ["left", "center", "center"])
           + titulo(f"Actividades por {unidad}") + tabla([unidad.capitalize(), "Actividades"],
                                                          [(str(x["etiqueta"]).capitalize(), x["n"]) for x in d["serie"]["puntos"]],
                                                          [1558, 2000], ["left", "center"]))
    cuerpo.append(lado(izq, der, 5000))
 
    # Dependencias y empresas lado a lado en hoja nueva (si no hay empresas, dependencias a todo lo ancho).
    deps = [(x["nombre"], x["n"]) for x in d["dependencias"]]
    if d["empresas"]:
        cuerpo.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        cuerpo.append(lado(titulo("Dependencias participantes") + tabla(["Dependencia", "Actividades"], deps, [2700, 1500], ["left", "center"]),
                           titulo("Empresas y supervisión de obra") + tabla(["Participante", "Actividades"],
                                                                           [(x["nombre"], x["n"]) for x in d["empresas"]],
                                                                           [2858, 1500], ["left", "center"]), 4200))
    else:
        cuerpo.append(titulo("Dependencias participantes", salto=True))
        cuerpo.append(tabla(["Dependencia", "Actividades"], deps, [7238, 1600], ["left", "center"]))
 
    cuerpo.append(titulo("Municipios con más actividades"))
    cuerpo.append(tabla(["Municipio", "Actividades"], [(x["nombre"], x["n"]) for x in d["municipios"]],
                        [7238, 1600], ["left", "center"]))
 
    if request.args.get("listado") == "1":
        cuerpo.append(titulo("Listado de actividades", salto=True))
        cuerpo.append(tabla(["Fecha", "Hora", "Proy.", "Municipio", "Actividad"],
                            [(a["fecha"], a["hora"], a["proyecto"], a["municipio"], a["actividad"]) for a in d["actividades"]],
                            [1150, 750, 800, 1700, 4438], ["left", "left", "left", "left", "left"]))
 
    cuerpo.append(par(run(f"Fuente: TRAXA, agenda de campo de la Dirección de Gestión Territorial. Generado el {d['generado']}.", 14, color=GRIS),
                      "right", antes=200))
 
    # Se abre la hoja membretada y se cambia su cuerpo; encabezado, pie y márgenes se quedan.
    plantilla = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plantillas", "hoja_2026.docx")
    doc = Document(plantilla)
    body = doc.element.body
    for hijo in list(body):
        if not hijo.tag.endswith("}sectPr"):
            body.remove(hijo)
    fin = body[-1]                                # sectPr: debe quedar al final del cuerpo
    for hijo in list(parse_xml(f"<w:body {W}>{''.join(cuerpo)}</w:body>")):
        fin.addprevious(hijo)
 
    salida = io.BytesIO()
    doc.save(salida)
    salida.seek(0)
    return salida


# Conecta las rutas del reporte a la app principal.
def registrar(app, nucleo):
    global N
    N = nucleo

    def _armar(con_resumen=True):
        d = datos(*_rango())
        d["resumen"] = resumen(d) if con_resumen else _resumen_base(d)
        return d

    # Página del reporte (se guarda como PDF desde el navegador).
    @app.route("/reporte")
    def reporte_pagina():
        return render_template("reporte.html")

    # API: todos los números del reporte para el rango pedido.
    @app.route("/api/reporte")
    def api_reporte():
        try:
            return jsonify(_armar(request.args.get("resumen") != "0"))
        except ValueError:
            return jsonify({"error": "Fecha inválida en el filtro"}), 400
        except Exception:
            return N._error_api()

    # Descarga del reporte en Word.
    @app.route("/reporte.docx")
    def reporte_word():
        try:
            d = _armar()
            nombre = f"TRAXA_reporte_{d['ventana']['desde_iso']}_a_{d['ventana']['hasta_iso']}.docx"
            return send_file(
                _word(d), as_attachment=True, download_name=nombre,
                mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        except ValueError:
            return "Fecha inválida en el filtro", 400
        except Exception:
            import traceback
            print(traceback.format_exc(), flush=True)
            return "No se pudo generar el Word; revisa el log del servidor.", 500

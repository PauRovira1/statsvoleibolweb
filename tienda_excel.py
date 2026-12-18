"""
El Excel de la tienda.

    armar(pedidos)                       -> Pedidos + Proveedor + Resumen
    armar(pedidos, solo_proveedor=True)  -> Proveedor + Prendas

El completo es para el club: todos los pedidos, con contacto y pagos. El del
proveedor es el que se le manda a la fabrica, y por eso no lleva ni correos,
ni telefonos, ni montos: solo que hay que hacer, de que talla, con que numero
y que nombre.

A la hoja del proveedor entran solo los pedidos con el pago correcto
(verificados o ya entregados): marcar "Correcto" en el admin es lo que manda
un pedido a fabricar.
"""
import io
import time
from datetime import datetime, timedelta, timezone

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

import almacenamiento as alm
import tienda

AZUL = "1F3864"          # los mismos azules de los informes de partido
AZUL_CLARO = "2E5C9A"
GRIS = "D9D9D9"
PESOS = '"$"#,##0'
FECHA = "dd-mm-yyyy hh:mm"

COLOR_ESTADO = {
    "pendiente": "FFF2CC",
    "verificado": "E2F0D9",
    "diferencia": "FCE4D6",
    "rechazado": "EDEDED",
    "entregado": "DDEBF7",
}

ORDEN_PRENDAS = ["Polera de juego", "Polera de entrenamiento con mangas",
                 "Polera de entrenamiento sin mangas", "Short", "Calza"]
ORDEN_CATEGORIAS = [(rama, c) for rama, lista in tienda.CATEGORIAS.items() for c in lista]

_fina = Side(style="thin", color=GRIS)
BORDE = Border(left=_fina, right=_fina, top=_fina, bottom=_fina)


def hora_chile(epoca) -> datetime | None:
    """La fecha del pedido en hora de Chile, sin zona (Excel no las entiende).

    zoneinfo necesita la base de husos horarios, que Windows no trae; ahi se
    usa la hora de la maquina, que en la PC del club ya es la de Chile."""
    if not epoca:
        return None
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromtimestamp(epoca, ZoneInfo("America/Santiago")).replace(tzinfo=None)
    except Exception:          # sin base de husos horarios
        if alm.EN_SERVERLESS:
            return datetime.fromtimestamp(epoca, timezone(timedelta(hours=-3))).replace(tzinfo=None)
        return datetime.fromtimestamp(epoca)


def _encabezado(hoja, fila: int, titulos: list[str]) -> None:
    for columna, titulo in enumerate(titulos, start=1):
        celda = hoja.cell(row=fila, column=columna, value=titulo)
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor=AZUL)
        celda.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        celda.border = BORDE
    hoja.row_dimensions[fila].height = 30


def _titulo(hoja, texto: str, subtitulo: str, ancho: int) -> None:
    hoja.cell(row=1, column=1, value=texto).font = Font(bold=True, size=14, color=AZUL)
    hoja.cell(row=2, column=1, value=subtitulo).font = Font(italic=True, color="666666")
    hoja.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ancho)
    hoja.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ancho)


def _anchos(hoja, anchos: list[int]) -> None:
    for i, ancho in enumerate(anchos, start=1):
        hoja.column_dimensions[get_column_letter(i)].width = ancho


def _fila(hoja, fila: int, valores: list, formatos: dict | None = None) -> None:
    for columna, valor in enumerate(valores, start=1):
        celda = hoja.cell(row=fila, column=columna, value=valor)
        celda.border = BORDE
        celda.alignment = Alignment(vertical="top", wrap_text=isinstance(valor, str) and len(valor) > 30)
        if formatos and columna in formatos:
            celda.number_format = formatos[columna]


def _pagados(pedidos: list[dict]) -> list[dict]:
    return [p for p in pedidos if p.get("estado") in tienda.PAGADOS]


def _orden_categoria(jugador: dict) -> int:
    clave = (jugador["rama"], jugador["categoria"])
    return ORDEN_CATEGORIAS.index(clave) if clave in ORDEN_CATEGORIAS else 999


def _orden_prenda(nombre: str) -> int:
    return ORDEN_PRENDAS.index(nombre) if nombre in ORDEN_PRENDAS else 99


def filas_proveedor(pedidos: list[dict]) -> list[list]:
    """Una fila por prenda y talla de cada jugador con el pago correcto. Si
    alguien pidio dos articulos que traen la misma prenda en la misma talla,
    se suman en una sola fila: al proveedor le importa cuantas hacer."""
    filas = []
    for p in _pagados(pedidos):
        j = p["jugador"]
        juntas: dict[tuple, int] = {}
        for item in p["items"]:
            for prenda in item["prendas"]:
                clave = (prenda["prenda"], prenda["talla"])
                juntas[clave] = juntas.get(clave, 0) + prenda["cantidad"]
        for (prenda, talla), cantidad in juntas.items():
            lleva_estampado = prenda.startswith("Polera")
            filas.append({
                "orden": (_orden_categoria(j), j["numero"], j["nombre"], _orden_prenda(prenda),
                          tienda.TALLAS.index(talla) if talla in tienda.TALLAS else 9),
                "valores": [f"{j['categoria']} {j['rama']}", j["numero"],
                            j["nombre_polera"] if lleva_estampado else "—",
                            prenda, talla, cantidad, j["nombre"], p["codigo"]],
            })
    filas.sort(key=lambda f: f["orden"])
    return [f["valores"] for f in filas]


def hoja_proveedor(libro: Workbook, pedidos: list[dict], primera: bool) -> None:
    hoja = libro.active if primera else libro.create_sheet()
    hoja.title = "Proveedor"
    titulos = ["Categoría", "N°", "Nombre en polera", "Prenda", "Talla", "Cantidad",
               "Jugador(a)", "Código"]
    cuantos = len(_pagados(pedidos))
    _titulo(hoja, "Pedido al proveedor",
            f"Solo pedidos con el pago correcto · {cuantos} pedido{'' if cuantos == 1 else 's'} · "
            f"generado el {hora_chile(time.time()):%d-%m-%Y %H:%M}", len(titulos))
    _encabezado(hoja, 4, titulos)
    fila = 5
    for valores in filas_proveedor(pedidos):
        _fila(hoja, fila, valores)
        for columna in (2, 5, 6):
            hoja.cell(row=fila, column=columna).alignment = Alignment(horizontal="center")
        fila += 1
    if fila == 5:
        hoja.cell(row=5, column=1, value="Todavía no hay pedidos con el pago correcto.").font = \
            Font(italic=True, color="666666")
    _anchos(hoja, [22, 6, 18, 34, 7, 10, 28, 10])
    hoja.freeze_panes = "A5"
    if fila > 5:
        hoja.auto_filter.ref = f"A4:{get_column_letter(len(titulos))}{fila - 1}"


def hoja_prendas(libro: Workbook, pedidos: list[dict], titulo: str = "Prendas") -> int:
    """Cuantas prendas hay que hacer de cada tipo y talla. Devuelve la fila
    donde termino, para seguir escribiendo abajo."""
    hoja = libro.create_sheet(titulo)
    conteo: dict[tuple, int] = {}
    for valores in filas_proveedor(pedidos):
        prenda, talla, cantidad = valores[3], valores[4], valores[5]
        conteo[(prenda, talla)] = conteo.get((prenda, talla), 0) + cantidad

    titulos = ["Prenda"] + tienda.TALLAS + ["Total"]
    _titulo(hoja, "Prendas a fabricar", "Solo pedidos con el pago correcto", len(titulos))
    _encabezado(hoja, 4, titulos)
    prendas = sorted({p for p, _ in conteo}, key=_orden_prenda)
    fila = 5
    for prenda in prendas:
        por_talla = [conteo.get((prenda, t), 0) for t in tienda.TALLAS]
        _fila(hoja, fila, [prenda] + [n or None for n in por_talla] + [sum(por_talla)])
        hoja.cell(row=fila, column=len(titulos)).font = Font(bold=True)
        fila += 1
    if prendas:
        totales = [sum(conteo.get((p, t), 0) for p in prendas) for t in tienda.TALLAS]
        _fila(hoja, fila, ["Total"] + totales + [sum(totales)])
        for columna in range(1, len(titulos) + 1):
            hoja.cell(row=fila, column=columna).font = Font(bold=True)
            hoja.cell(row=fila, column=columna).fill = PatternFill("solid", fgColor="E7E6E6")
        fila += 1
    else:
        hoja.cell(row=5, column=1, value="Todavía no hay pedidos con el pago correcto.").font = \
            Font(italic=True, color="666666")
        fila = 6
    for columna in range(2, len(titulos) + 1):
        for f in range(5, fila):
            hoja.cell(row=f, column=columna).alignment = Alignment(horizontal="center")
    _anchos(hoja, [36] + [8] * len(tienda.TALLAS) + [9])
    return fila


def hoja_pedidos(libro: Workbook, pedidos: list[dict]) -> None:
    hoja = libro.active
    hoja.title = "Pedidos"
    titulos = ["Código", "Fecha", "Estado", "Jugador(a)", "Rama", "Categoría", "N°",
               "Nombre en polera", "Correo", "Teléfono", "Apoderado(a)", "Tel. apoderado",
               "Artículos", "Total pedido", "Monto pagado", "Diferencia", "Medio de pago",
               "Comprobante", "Verificado el", "Nota"]
    _titulo(hoja, "Pedidos de la tienda",
            f"{len(pedidos)} pedidos · generado el {hora_chile(time.time()):%d-%m-%Y %H:%M}",
            len(titulos))
    _encabezado(hoja, 4, titulos)
    formatos = {2: FECHA, 14: PESOS, 15: PESOS, 16: PESOS, 19: FECHA}
    fila = 5
    for p in pedidos:
        j, c = p["jugador"], p["contacto"]
        apoderado = c.get("apoderado") or {}
        pagado = p.get("monto_pagado")
        diferencia = (pagado - p["total"]) if pagado is not None else None
        _fila(hoja, fila, [
            p["codigo"], hora_chile(p.get("creado")), tienda.ESTADOS.get(p.get("estado"), p.get("estado")),
            j["nombre"], j["rama"], j["categoria"], j["numero"], j["nombre_polera"],
            c["correo"], c["telefono"], apoderado.get("nombre", ""), apoderado.get("telefono", ""),
            "\n".join(i["descripcion"] for i in p["items"]), p["total"], pagado, diferencia,
            "Transferencia" if p["pago"]["medio"] == "transferencia" else "Link de pago",
            "Sí" if p["pago"].get("comprobante") else "No",
            hora_chile(p.get("verificado")), p.get("nota") or "",
        ], formatos)
        hoja.cell(row=fila, column=13).alignment = Alignment(wrap_text=True, vertical="top")
        color = COLOR_ESTADO.get(p.get("estado"))
        if color:
            hoja.cell(row=fila, column=3).fill = PatternFill("solid", fgColor=color)
        if diferencia:
            hoja.cell(row=fila, column=16).font = Font(bold=True, color="C00000")
        fila += 1
    _anchos(hoja, [10, 16, 18, 26, 11, 12, 5, 16, 28, 15, 24, 15, 48, 13, 13, 12, 14, 12, 16, 30])
    hoja.freeze_panes = "B5"
    if fila > 5:
        hoja.auto_filter.ref = f"A4:{get_column_letter(len(titulos))}{fila - 1}"


def resumen(libro: Workbook, pedidos: list[dict]) -> None:
    """Abajo de las prendas: cuantos pedidos hay en cada estado y la plata."""
    fila = hoja_prendas(libro, pedidos, "Resumen") + 2
    hoja = libro["Resumen"]
    hoja.cell(row=fila, column=1, value="Pedidos").font = Font(bold=True, size=12, color=AZUL)
    fila += 1
    _encabezado(hoja, fila, ["Estado", "Pedidos", "Monto"])
    fila += 1
    for estado, nombre in tienda.ESTADOS.items():
        del_estado = [p for p in pedidos if p.get("estado") == estado]
        # lo que vale de un pedido pagado es lo que se pago; de uno sin
        # revisar, lo que deberia pagar
        monto = sum((p.get("monto_pagado") or 0) if estado in tienda.PAGADOS else p["total"]
                    for p in del_estado)
        _fila(hoja, fila, [nombre, len(del_estado), monto], {3: PESOS})
        hoja.cell(row=fila, column=1).fill = PatternFill("solid", fgColor=COLOR_ESTADO[estado])
        fila += 1
    recaudado = sum(p.get("monto_pagado") or 0 for p in _pagados(pedidos))
    _fila(hoja, fila, ["Recaudado (pago correcto)", len(_pagados(pedidos)), recaudado], {3: PESOS})
    for columna in (1, 2, 3):
        hoja.cell(row=fila, column=columna).font = Font(bold=True)
    hoja.column_dimensions["C"].width = max(hoja.column_dimensions["C"].width or 0, 14)


def armar(pedidos: list[dict], *, solo_proveedor: bool = False) -> bytes:
    libro = Workbook()
    if solo_proveedor:
        hoja_proveedor(libro, pedidos, primera=True)
        hoja_prendas(libro, pedidos)
    else:
        hoja_pedidos(libro, pedidos)
        hoja_proveedor(libro, pedidos, primera=False)
        resumen(libro, pedidos)
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()

"""
La tienda de camisetas del club: /tienda para pedir y /tienda/admin para
revisar los pagos.

Es un modulo aparte del de las estadisticas a proposito. No comparte la
contraseña (quien carga partidos no tiene por que ver datos de pago), ni los
tokens, ni la carpeta: todo lo de aca vive bajo "tienda/" en el mismo bucket.

Como se guarda:

    tienda/pedidos/<id>.json          un archivo por pedido
    tienda/comprobantes/<clave>.jpg   la foto (o el PDF) de la transferencia

Un archivo por pedido y no una lista unica: dos personas que piden a la vez
escriben cada una el suyo y no se pisan. Para listar se baja solo lo que
cambio desde la ultima vez (se compara el etag del listado).

La foto del comprobante NO pasa por este servidor cuando hay S3: el WAF de
CloudFront corta los cuerpos de mas de 8 KB y una foto pesa megas. El servidor
firma un permiso de un solo uso y el navegador la sube derecho al bucket (ver
almacen_s3.formulario_de_subida). Sin S3 (corriendo en casa) se sube aca con
un PUT firmado, y se guarda en la carpeta del proyecto.

Los precios viven aca y solo aca. La pantalla los muestra, pero el total que
vale es el que se recalcula en el servidor: el que revisa los pagos compara el
comprobante contra ESTE numero.

Variables de entorno:

    VOLEY_CLAVE_TIENDA      la contraseña del admin de la tienda
    VOLEY_TIENDA_LINK_PAGO  el link de pago (Mercado Pago, Flow...). Vacio =
                            solo transferencia.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import almacen_s3 as s3
import almacenamiento as alm

# ======================================================================
# EL CATALOGO
# ======================================================================
#
# PRECIOS TENTATIVOS. Los dos que dio el club son el pack de 2 poleras de
# juego + short (45.990) y la polera de juego sola (19.990); el resto esta
# calculado para que los packs salgan mas baratos que comprar suelto.
#
# "contenido" dice que prendas trae cada articulo, que es lo que termina en la
# hoja del proveedor:
#   juego      polera de juego (lleva numero y nombre)
#   entreno    polera de entrenamiento; con o sin mangas lo elige el comprador
#              en los packs, y viene fijo en las sueltas
#   inferior   short o calza, segun la rama de la categoria
PRODUCTOS = [
    {"id": "pack-juego-short", "nombre": "2 poleras de juego + short/calza",
     "precio": 45990, "contenido": {"juego": 2, "inferior": 1},
     "detalle": "El uniforme de partido completo.", "destacado": True},
    {"id": "pack-completo", "nombre": "2 poleras de juego + entrenamiento + short/calza",
     "precio": 59990, "contenido": {"juego": 2, "entreno": 1, "inferior": 1},
     "detalle": "Todo: uniforme de partido y polera para entrenar."},
    {"id": "pack-juego-entreno", "nombre": "2 poleras de juego + polera de entrenamiento",
     "precio": 49990, "contenido": {"juego": 2, "entreno": 1},
     "detalle": "Las dos de partido y una para entrenar."},
    {"id": "pack-2-juego", "nombre": "2 poleras de juego",
     "precio": 36990, "contenido": {"juego": 2},
     "detalle": "Las dos poleras de partido, sin short."},
    {"id": "polera-juego", "nombre": "Polera de juego",
     "precio": 19990, "contenido": {"juego": 1},
     "detalle": "Una sola polera de partido."},
    {"id": "entreno-mangas", "nombre": "Polera de entrenamiento con mangas",
     "precio": 16990, "contenido": {"entreno": 1}, "entreno_fijo": "mangas",
     "detalle": "Con número y nombre."},
    {"id": "entreno-sin-mangas", "nombre": "Polera de entrenamiento sin mangas",
     "precio": 14990, "contenido": {"entreno": 1}, "entreno_fijo": "sin",
     "detalle": "Con número y nombre."},
    {"id": "inferior", "nombre": "Short / calza",
     "precio": 12990, "contenido": {"inferior": 1},
     "detalle": "Short en la rama masculina, calza en la femenina."},
]
PRODUCTO_POR_ID = {p["id"]: p for p in PRODUCTOS}

TALLAS = ["XS", "S", "M", "L", "XL"]

ENTRENO = {"mangas": "con mangas", "sin": "sin mangas"}

# Las categorias del club. En la rama femenina estan ademas las juveniles.
CATEGORIAS = {
    "Masculino": ["Intermedio", "Avanzado", "Adulto", "TC", "Premier"],
    "Femenino": ["Sub-12", "Sub-14", "Sub-16", "Sub-18",
                 "Intermedio", "Avanzado", "Adulto", "TC", "Premier"],
}
INFERIOR_POR_RAMA = {"Masculino": "Short", "Femenino": "Calza"}

# Guia de tallas TENTATIVA, en centimetros. Se muestra en la pagina y no se
# usa para nada mas: cambiarla no toca ningun pedido.
GUIA_TALLAS = {
    "poleras": {"columnas": ["Ancho (A)", "Largo (B)"],
                "filas": {"XS": [46, 66], "S": [49, 69], "M": [52, 72],
                          "L": [55, 74], "XL": [58, 76]}},
    "short": {"columnas": ["Cintura", "Largo"],
              "filas": {"XS": [34, 38], "S": [36, 40], "M": [38, 42],
                        "L": [40, 44], "XL": [42, 46]}},
    "calza": {"columnas": ["Cintura", "Largo"],
              "filas": {"XS": [30, 24], "S": [32, 25], "M": [34, 26],
                        "L": [36, 27], "XL": [38, 28]}},
}

MAXIMO_NUMERO = 99
LARGO_NOMBRE_POLERA = 14
MAXIMO_CANTIDAD = 10            # de un mismo articulo, en un pedido
MAXIMO_ITEMS = 15               # lineas distintas en un pedido

# DATOS DE EJEMPLO. Mientras DATOS_DE_EJEMPLO sea True la pagina muestra un
# aviso amarillo de que no hay que transferir. Al poner los datos reales,
# pasarlo a False.
DATOS_DE_EJEMPLO = True
TRANSFERENCIA = {
    "titular": "Club Palestino (EJEMPLO)",
    "rut": "11.111.111-1",
    "banco": "Banco de Ejemplo",
    "tipo": "Cuenta corriente",
    "numero": "00-000-00000-00",
    "correo": "tesoreria@ejemplo.cl",
}


def link_de_pago() -> str:
    return str(os.environ.get("VOLEY_TIENDA_LINK_PAGO") or "").strip()


def catalogo() -> dict:
    """Todo lo que la pagina necesita para dibujarse."""
    return {
        "ok": True,
        "productos": PRODUCTOS,
        "tallas": TALLAS,
        "entreno": ENTRENO,
        "categorias": CATEGORIAS,
        "inferior_por_rama": INFERIOR_POR_RAMA,
        "menores": [f"{rama}|{c}" for rama, lista in CATEGORIAS.items()
                    for c in lista if c.startswith("Sub-")],
        "guia_tallas": GUIA_TALLAS,
        "maximo_numero": MAXIMO_NUMERO,
        "largo_nombre": LARGO_NOMBRE_POLERA,
        "maximo_cantidad": MAXIMO_CANTIDAD,
        "transferencia": TRANSFERENCIA,
        "datos_de_ejemplo": DATOS_DE_EJEMPLO,
        "link_pago": link_de_pago(),
        "tipos_comprobante": sorted(TIPOS_COMPROBANTE),
        "maximo_comprobante": MAXIMO_COMPROBANTE,
        "recibe_pedidos": puede_guardar(),
    }


# ======================================================================
# VALIDAR UN PEDIDO
# ======================================================================

class ErrorDePedido(ValueError):
    """Algo del pedido esta mal. El mensaje va tal cual a la pantalla."""


def _texto(valor, largo: int) -> str:
    limpio = unicodedata.normalize("NFC", " ".join(str(valor or "").split()))
    return limpio[:largo]


# Letras (con tildes y ñ), espacios, apostrofo, guion y punto. Lo que se
# estampa en una polera, sin emojis ni simbolos que la fabrica no tiene.
# palabras separadas por un espacio, guion, apostrofo o punto ("J. PÉREZ")
_NOMBRE_POLERA = re.compile(r"^[^\W\d_]+(?:(?:\. ?|[ '\-])[^\W\d_]+)*\.?$", re.UNICODE)
_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def nombre_para_polera(valor) -> str:
    return _texto(valor, 40).upper()


def _telefono(valor, que: str) -> str:
    texto = _texto(valor, 30)
    digitos = re.sub(r"\D", "", texto)
    if not 8 <= len(digitos) <= 15:
        raise ErrorDePedido(f"Revisa el teléfono {que}: tiene que tener entre 8 y 15 dígitos.")
    return texto


def validar_jugador(datos: dict) -> dict:
    nombre = _texto(datos.get("nombre"), 80)
    if len(nombre) < 3:
        raise ErrorDePedido("Falta el nombre completo del jugador o jugadora.")

    rama = str(datos.get("rama") or "").strip()
    categoria = str(datos.get("categoria") or "").strip()
    if categoria not in CATEGORIAS.get(rama, []):
        raise ErrorDePedido("Elige la categoría del club.")

    try:
        numero = int(str(datos.get("numero") or "").strip())
    except ValueError:
        raise ErrorDePedido("Escribe el número de la polera (1 a 99).") from None
    if not 1 <= numero <= MAXIMO_NUMERO:
        raise ErrorDePedido(f"El número tiene que ir de 1 a {MAXIMO_NUMERO}.")

    polera = nombre_para_polera(datos.get("nombre_polera"))
    if not polera:
        raise ErrorDePedido("Falta el nombre que va en la polera.")
    if len(polera) > LARGO_NOMBRE_POLERA:
        raise ErrorDePedido(f"El nombre de la polera puede tener hasta "
                            f"{LARGO_NOMBRE_POLERA} letras.")
    if not _NOMBRE_POLERA.match(polera):
        raise ErrorDePedido("El nombre de la polera solo puede tener letras "
                            "(con tildes y ñ), espacios, guion o apóstrofo.")
    return {"nombre": nombre, "rama": rama, "categoria": categoria,
            "numero": numero, "nombre_polera": polera}


def es_menor(rama: str, categoria: str) -> bool:
    return categoria.startswith("Sub-")


def validar_contacto(datos: dict, jugador: dict) -> dict:
    correo = _texto(datos.get("correo"), 120).lower()
    if not _CORREO.match(correo):
        raise ErrorDePedido("Revisa el correo: no parece un correo válido.")
    telefono = _telefono(datos.get("telefono"), "de contacto")

    apoderado = None
    menor = bool(datos.get("menor")) or es_menor(jugador["rama"], jugador["categoria"])
    if menor:
        nombre = _texto(datos.get("apoderado_nombre"), 80)
        if len(nombre) < 3:
            raise ErrorDePedido("Falta el nombre del apoderado.")
        apoderado = {"nombre": nombre,
                     "telefono": _telefono(datos.get("apoderado_telefono"), "del apoderado")}
    return {"correo": correo, "telefono": telefono, "apoderado": apoderado}


def prendas_del_item(producto: dict, item: dict, rama: str) -> list[dict]:
    """El articulo abierto en prendas sueltas, que es lo que fabrica el
    proveedor: un pack de "2 poleras de juego + short" son 2 poleras de juego
    talla M y 1 short talla S."""
    prendas = []
    for prenda, cuantas in producto["contenido"].items():
        cantidad = cuantas * item["cantidad"]
        if prenda == "juego":
            prendas.append({"prenda": "Polera de juego", "talla": item["talla"],
                            "cantidad": cantidad})
        elif prenda == "entreno":
            prendas.append({"prenda": f"Polera de entrenamiento {ENTRENO[item['entreno']]}",
                            "talla": item["talla"], "cantidad": cantidad})
        elif prenda == "inferior":
            prendas.append({"prenda": INFERIOR_POR_RAMA[rama],
                            "talla": item["talla_inferior"], "cantidad": cantidad})
    return prendas


def describir_item(item: dict) -> str:
    """Una linea legible: "2 poleras de juego + short/calza (poleras M, calza S)"."""
    producto = PRODUCTO_POR_ID[item["producto"]]
    poleras = producto["contenido"].get("juego", 0) + producto["contenido"].get("entreno", 0)
    partes = []
    if item.get("talla"):
        partes.append(f"poleras {item['talla']}" if poleras > 1 else f"talla {item['talla']}")
    if item.get("entreno") and not producto.get("entreno_fijo"):
        partes.append(f"entrenamiento {ENTRENO[item['entreno']]}")
    if item.get("talla_inferior"):
        partes.append(f"talla {item['talla_inferior']}" if not poleras
                      else f"{item.get('inferior', 'short/calza').lower()} {item['talla_inferior']}")
    detalle = f" ({', '.join(partes)})" if partes else ""
    return f"{item['cantidad']} x {item['nombre']}{detalle}"


def validar_items(items, rama: str) -> tuple[list[dict], int]:
    if not isinstance(items, list) or not items:
        raise ErrorDePedido("El pedido está vacío: agrega al menos un artículo.")
    if len(items) > MAXIMO_ITEMS:
        raise ErrorDePedido(f"Son demasiados artículos distintos (máximo {MAXIMO_ITEMS}).")

    limpios, total = [], 0
    for crudo in items:
        crudo = crudo if isinstance(crudo, dict) else {}
        producto = PRODUCTO_POR_ID.get(str(crudo.get("producto") or ""))
        if producto is None:
            raise ErrorDePedido("Hay un artículo que ya no está en la tienda. Recarga la página.")
        try:
            cantidad = int(crudo.get("cantidad") or 0)
        except (TypeError, ValueError):
            cantidad = 0
        if not 1 <= cantidad <= MAXIMO_CANTIDAD:
            raise ErrorDePedido(f"La cantidad de «{producto['nombre']}» tiene que ir "
                                f"de 1 a {MAXIMO_CANTIDAD}.")

        contenido = producto["contenido"]
        item = {"producto": producto["id"], "nombre": producto["nombre"],
                "precio": producto["precio"], "cantidad": cantidad,
                "talla": "", "talla_inferior": "", "entreno": ""}
        if "juego" in contenido or "entreno" in contenido:
            item["talla"] = str(crudo.get("talla") or "")
            if item["talla"] not in TALLAS:
                raise ErrorDePedido(f"Elige la talla de «{producto['nombre']}».")
        if "entreno" in contenido:
            item["entreno"] = producto.get("entreno_fijo") or str(crudo.get("entreno") or "")
            if item["entreno"] not in ENTRENO:
                raise ErrorDePedido(f"Elige si la polera de entrenamiento de "
                                    f"«{producto['nombre']}» es con o sin mangas.")
        if "inferior" in contenido:
            item["inferior"] = INFERIOR_POR_RAMA[rama]
            # en el pedido ya se sabe la rama: "2 poleras de juego + calza"
            item["nombre"] = (item["inferior"] if contenido == {"inferior": 1}
                              else producto["nombre"].replace("short/calza", item["inferior"].lower()))
            item["talla_inferior"] = str(crudo.get("talla_inferior") or "")
            if item["talla_inferior"] not in TALLAS:
                raise ErrorDePedido(f"Elige la talla del {item['inferior'].lower()} "
                                    f"de «{producto['nombre']}».")
        item["subtotal"] = producto["precio"] * cantidad
        item["prendas"] = prendas_del_item(producto, item, rama)
        item["descripcion"] = describir_item(item)
        total += item["subtotal"]
        limpios.append(item)
    return limpios, total


# ======================================================================
# GUARDAR Y LEER
# ======================================================================

PREFIJO_PEDIDOS = "tienda/pedidos/"
PREFIJO_COMPROBANTES = "tienda/comprobantes/"

TIPOS_COMPROBANTE = {
    "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
    "image/heic": "heic", "image/heif": "heif", "application/pdf": "pdf",
}
TIPO_POR_EXTENSION = {ext: tipo for tipo, ext in TIPOS_COMPROBANTE.items()}
MAXIMO_COMPROBANTE = 10 * 1024 * 1024

_ID = re.compile(r"^\d{8}-[A-Z0-9]{6}$")
_CLAVE_COMPROBANTE = re.compile(
    r"^tienda/comprobantes/\d{8}-[A-Za-z0-9_-]{12}\.(jpg|png|webp|heic|heif|pdf)$")


def en_s3() -> bool:
    return s3.hay_s3()


def puede_guardar() -> bool:
    """Si un pedido que entra ahora va a seguir estando manana.

    Alojado y sin S3 lo unico que hay es /tmp, que se borra solo: ahi la
    tienda NO recibe pedidos, porque perder el pedido de alguien que ya
    transfirio es mucho peor que decirle que intente despues."""
    return en_s3() or not alm.EN_SERVERLESS


def _carpeta(prefijo: str) -> Path:
    return alm.CARPETA_ESCRITURA / prefijo.rstrip("/")


def _escribir_local(ruta: Path, contenido: bytes) -> None:
    alm.carpeta_lista(ruta.parent)
    temporal = ruta.with_name(ruta.name + ".escribiendo")
    temporal.write_bytes(contenido)
    temporal.replace(ruta)           # aparece entero o no aparece


_candado = threading.Lock()
# clave del pedido en S3 -> (etag, pedido). Es por instancia: cada Lambda que
# atiende arma el suyo, y como se compara contra el etag del listado nunca
# contesta algo viejo.
_cache: dict[str, tuple[str, dict]] = {}
_ultimo_listado: tuple[float, list[dict]] | None = None
SEGUNDOS_DE_CACHE = 15


def nuevo_id(ahora: float | None = None) -> str:
    fecha = datetime.fromtimestamp(ahora or time.time(), timezone.utc).strftime("%Y%m%d")
    # sin 0/O ni 1/I: el codigo se dicta por telefono
    letras = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return f"{fecha}-{''.join(secrets.choice(letras) for _ in range(6))}"


def guardar_pedido(pedido: dict) -> None:
    """Escribe (o pisa) un pedido. Levanta si no se pudo: el que llama tiene
    que poder decirle a la persona que su pedido NO quedo."""
    global _ultimo_listado
    clave = f"{PREFIJO_PEDIDOS}{pedido['id']}.json"
    crudo = json.dumps(pedido, ensure_ascii=False, indent=1).encode("utf-8")
    if en_s3():
        subido = s3.subir(clave, crudo, "application/json; charset=utf-8")
        with _candado:
            _cache[clave] = (subido.get("etag", ""), pedido)
            _ultimo_listado = None
        return
    if not puede_guardar():
        raise ErrorDePedido("La tienda no tiene dónde guardar pedidos en este momento.")
    _escribir_local(_carpeta(PREFIJO_PEDIDOS) / f"{pedido['id']}.json", crudo)
    with _candado:
        _ultimo_listado = None


def leer_pedido(id_: str) -> dict | None:
    id_ = str(id_ or "").strip()
    if not _ID.match(id_):
        return None
    if en_s3():
        try:
            crudo = s3.bajar(f"{PREFIJO_PEDIDOS}{id_}.json")
        except s3.ErrorDeS3 as error:
            if error.codigo in (403, 404):
                return None
            raise
        return json.loads(crudo.decode("utf-8"))
    ruta = _carpeta(PREFIJO_PEDIDOS) / f"{id_}.json"
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def listar_pedidos(*, refrescar: bool = True) -> list[dict]:
    """Todos los pedidos, el mas nuevo primero.

    Con refrescar=False vale un listado de hace unos segundos: es para el
    aviso de numeros repetidos de la pagina publica, que no tiene por que
    costar una consulta a S3 cada vez que alguien cambia la categoria."""
    global _ultimo_listado
    if not refrescar:
        with _candado:
            if _ultimo_listado and time.monotonic() - _ultimo_listado[0] < SEGUNDOS_DE_CACHE:
                return _ultimo_listado[1]

    if en_s3():
        objetos = [o for o in s3.listar(PREFIJO_PEDIDOS) if o["pathname"].endswith(".json")]
        with _candado:
            faltan = [o for o in objetos
                      if _cache.get(o["pathname"], ("",))[0] != o["etag"]]

        def bajar(objeto):
            crudo = s3.bajar(objeto["pathname"])
            return objeto, json.loads(crudo.decode("utf-8"))

        if faltan:
            with ThreadPoolExecutor(max_workers=min(16, len(faltan))) as grupo:
                bajados = list(grupo.map(bajar, faltan))
            with _candado:
                for objeto, pedido in bajados:
                    _cache[objeto["pathname"]] = (objeto["etag"], pedido)
        with _candado:
            vigentes = {o["pathname"] for o in objetos}
            for clave in [c for c in _cache if c not in vigentes]:
                _cache.pop(clave)
            pedidos = [_cache[o["pathname"]][1] for o in objetos if o["pathname"] in _cache]
    else:
        pedidos = []
        carpeta = _carpeta(PREFIJO_PEDIDOS)
        if carpeta.is_dir():
            for ruta in carpeta.glob("*.json"):
                try:
                    pedidos.append(json.loads(ruta.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue

    pedidos.sort(key=lambda p: p.get("creado") or 0, reverse=True)
    with _candado:
        _ultimo_listado = (time.monotonic(), pedidos)
    return pedidos


def comprobante_existe(clave: str) -> bool:
    if en_s3():
        return s3.cabeza(clave) is not None
    return (alm.CARPETA_ESCRITURA / clave).is_file()


# ======================================================================
# FIRMAS: el admin, las subidas y las descargas sin S3
# ======================================================================
#
# Todo se firma con HMAC y nada se guarda, igual que los tokens de la carga
# (ver servidor_voley): en Lambda dos pedidos seguidos caen en instancias
# distintas. Cada firma lleva delante para que es ("admin|", "subir|"...):
# asi un token del admin no sirve como permiso de subida ni al reves, y
# tampoco sirve el de la pantalla de carga.

CLAVE_LOCAL = "tienda"          # solo corriendo en casa y sin VOLEY_CLAVE_TIENDA
HORAS_DE_TOKEN = 12


def clave_tienda() -> str:
    """La contraseña del admin. Alojado no hay valor por defecto: sin la
    variable el admin queda cerrado, que es mejor que abierto con una clave
    que esta escrita en un repositorio publico."""
    clave = str(os.environ.get("VOLEY_CLAVE_TIENDA") or "").strip().strip("\"' ")
    if clave:
        return clave
    return "" if alm.EN_SERVERLESS else CLAVE_LOCAL


def _secreto() -> bytes:
    return (os.environ.get("VOLEY_SECRETO") or clave_tienda() or "sin-clave").encode("utf-8")


def _firma(texto: str) -> str:
    return hmac.new(_secreto(), f"tienda|{texto}".encode("utf-8"), hashlib.sha256).hexdigest()


def _vigente(vence) -> bool:
    return str(vence or "").isdigit() and time.time() < int(vence)


def abrir_sesion(clave) -> dict:
    esperada = clave_tienda()
    if not esperada:
        return {"ok": False, "mensaje": "Falta configurar VOLEY_CLAVE_TIENDA en el servidor."}
    if not secrets.compare_digest(str(clave or ""), esperada):
        time.sleep(1)              # un intento por segundo
        return {"ok": False, "mensaje": "Contraseña incorrecta."}
    vence = str(int(time.time()) + HORAS_DE_TOKEN * 3600)
    return {"ok": True, "token": f"{vence}.{_firma('admin|' + vence)}"}


def token_valido(token) -> bool:
    vence, _, firma = str(token or "").partition(".")
    if not firma or not _vigente(vence) or not clave_tienda():
        return False
    return hmac.compare_digest(firma, _firma("admin|" + vence))


def permiso_de_subida(tipo, tamano) -> dict:
    """El permiso para subir UN comprobante. Lo pide la pagina publica, sin
    clave: cualquiera que este haciendo un pedido tiene que poder subir."""
    tipo = str(tipo or "").lower().strip()
    extension = TIPOS_COMPROBANTE.get(tipo)
    if extension is None:
        raise ErrorDePedido("El comprobante tiene que ser una foto (JPG, PNG, HEIC) o un PDF.")
    try:
        tamano = int(tamano or 0)
    except (TypeError, ValueError):
        tamano = 0
    if not 0 < tamano <= MAXIMO_COMPROBANTE:
        raise ErrorDePedido(f"El comprobante puede pesar hasta "
                            f"{MAXIMO_COMPROBANTE // (1024 * 1024)} MB.")
    if not puede_guardar():
        raise ErrorDePedido("La tienda no puede recibir comprobantes en este momento.")

    fecha = datetime.now(timezone.utc).strftime("%Y%m%d")
    azar = base64.urlsafe_b64encode(secrets.token_bytes(9)).decode("ascii")
    clave = f"{PREFIJO_COMPROBANTES}{fecha}-{azar}.{extension}"

    if en_s3():
        url, campos = s3.formulario_de_subida(clave, tipo, MAXIMO_COMPROBANTE, 900)
        return {"ok": True, "modo": "s3", "url": url, "campos": campos, "clave": clave}

    vence = str(int(time.time()) + 900)
    firma = _firma(f"subir|{clave}|{tipo}|{vence}")
    url = (f"/api/tienda/comprobante?clave={quote(clave)}&tipo={quote(tipo)}"
           f"&vence={vence}&firma={firma}")
    return {"ok": True, "modo": "local", "url": url, "clave": clave}


def recibir_comprobante_local(consulta: dict, contenido: bytes) -> dict:
    """El PUT de la subida sin S3. Revisa que el permiso sea el que se firmo."""
    clave, tipo = consulta.get("clave", ""), consulta.get("tipo", "")
    vence, firma = consulta.get("vence", ""), consulta.get("firma", "")
    esperada = _firma(f"subir|{clave}|{tipo}|{vence}")
    if not (_vigente(vence) and hmac.compare_digest(str(firma), esperada)
            and _CLAVE_COMPROBANTE.match(clave)):
        return {"ok": False, "mensaje": "El permiso para subir venció. Vuelve a intentarlo."}
    if not 0 < len(contenido) <= MAXIMO_COMPROBANTE:
        return {"ok": False, "mensaje": "El comprobante es demasiado grande."}
    _escribir_local(alm.CARPETA_ESCRITURA / clave, contenido)
    return {"ok": True}


def url_del_comprobante(clave: str) -> str:
    """Donde el admin puede ver el comprobante durante los proximos minutos."""
    if not clave:
        return ""
    if en_s3():
        return s3.url_firmada(clave, 900)
    vence = str(int(time.time()) + 900)
    return (f"/api/tienda/archivo?clave={quote(clave)}&vence={vence}"
            f"&firma={_firma(f'ver|{clave}|{vence}')}")


def leer_comprobante_local(consulta: dict) -> tuple[bytes, str] | None:
    clave, vence, firma = consulta.get("clave", ""), consulta.get("vence", ""), consulta.get("firma", "")
    if not (_vigente(vence) and _CLAVE_COMPROBANTE.match(clave)
            and hmac.compare_digest(str(firma), _firma(f"ver|{clave}|{vence}"))):
        return None
    ruta = alm.CARPETA_ESCRITURA / clave
    if not ruta.is_file():
        return None
    return ruta.read_bytes(), TIPO_POR_EXTENSION.get(ruta.suffix.lstrip("."), "application/octet-stream")


# ======================================================================
# LO QUE HACE CADA RUTA
# ======================================================================

ESTADOS = {
    "pendiente": "Por revisar",
    "verificado": "Pago correcto",
    "diferencia": "Monto no coincide",
    "rechazado": "Rechazado",
    "entregado": "Entregado",
}
# los que pagaron bien: son los que van a la hoja del proveedor
PAGADOS = ("verificado", "entregado")


def crear_pedido(datos: dict, ahora: float | None = None) -> dict:
    """Valida, recalcula el total y guarda. Devuelve el pedido guardado."""
    if str(datos.get("sitio_web") or "").strip():
        # el campo trampa: invisible para una persona, los bots lo llenan
        raise ErrorDePedido("No se pudo enviar el pedido.")
    jugador = validar_jugador(datos.get("jugador") or {})
    contacto = validar_contacto(datos.get("contacto") or {}, jugador)
    items, total = validar_items(datos.get("items"), jugador["rama"])

    visto = datos.get("total_visto")
    if visto is not None and str(visto).strip() != str(total):
        raise ErrorDePedido("Los precios cambiaron mientras hacías el pedido. "
                            "Recarga la página para ver el total actualizado.")

    pago = datos.get("pago") or {}
    medio = str(pago.get("medio") or "transferencia")
    comprobante = str(pago.get("comprobante") or "")
    if medio == "link":
        if not link_de_pago():
            raise ErrorDePedido("El pago con link todavía no está disponible.")
    elif medio != "transferencia":
        raise ErrorDePedido("Elige cómo vas a pagar.")
    if medio == "transferencia" and not comprobante:
        raise ErrorDePedido("Falta adjuntar el comprobante de la transferencia.")
    if comprobante:
        if not _CLAVE_COMPROBANTE.match(comprobante) or not comprobante_existe(comprobante):
            raise ErrorDePedido("No encontramos el comprobante. Vuelve a adjuntarlo.")

    ahora = ahora or time.time()
    id_ = nuevo_id(ahora)
    pedido = {
        "id": id_,
        "codigo": id_.split("-")[1],
        "creado": ahora,
        "jugador": jugador,
        "contacto": contacto,
        "items": items,
        "total": total,
        "pago": {"medio": medio, "comprobante": comprobante},
        "estado": "pendiente",
        "monto_pagado": None,
        "nota": "",
        "verificado": None,
        "historial": [{"cuando": ahora, "estado": "pendiente", "quien": "comprador"}],
    }
    guardar_pedido(pedido)
    return pedido


def cambiar_estado(datos: dict, ahora: float | None = None) -> dict:
    """Lo que hace el admin con un pedido: marcarlo correcto, con
    diferencia, rechazado, entregado o devolverlo a revisar."""
    pedido = leer_pedido(datos.get("id"))
    if pedido is None:
        raise ErrorDePedido("Ese pedido no existe.")
    estado = str(datos.get("estado") or "")
    if estado not in ESTADOS:
        raise ErrorDePedido("Estado desconocido.")

    monto = datos.get("monto_pagado")
    if monto in (None, ""):
        monto = pedido.get("monto_pagado")
    else:
        try:
            monto = int(re.sub(r"\D", "", str(monto)) or "x")
        except ValueError:
            raise ErrorDePedido("El monto tiene que ser un número en pesos.") from None

    if estado == "verificado":
        if monto is None:
            raise ErrorDePedido("Escribe el monto que dice el comprobante.")
        if monto != pedido["total"]:
            raise ErrorDePedido(f"El comprobante dice ${monto:,} y el pedido es de "
                                f"${pedido['total']:,}. Usa «Monto no coincide».".replace(",", "."))
    if estado == "diferencia":
        if monto is None:
            raise ErrorDePedido("Escribe el monto que dice el comprobante.")
        if monto == pedido["total"]:
            raise ErrorDePedido("El monto coincide con el total: márcalo como correcto.")
    if estado == "entregado" and pedido["estado"] not in PAGADOS:
        raise ErrorDePedido("Solo se entrega un pedido con el pago correcto.")

    ahora = ahora or time.time()
    nota = _texto(datos.get("nota"), 500) if "nota" in datos else pedido.get("nota", "")
    pedido["estado"] = estado
    pedido["monto_pagado"] = monto
    pedido["nota"] = nota
    if estado == "verificado" and not pedido.get("verificado"):
        pedido["verificado"] = ahora
    if estado in ("pendiente", "rechazado", "diferencia"):
        pedido["verificado"] = None
    pedido.setdefault("historial", []).append(
        {"cuando": ahora, "estado": estado, "monto": monto, "nota": nota, "quien": "admin"})
    guardar_pedido(pedido)
    return pedido


def numeros_ocupados(rama: str, categoria: str) -> list[int]:
    """Los numeros ya pedidos en esa categoria (sin los rechazados). Es un
    aviso y no un bloqueo: los numeros los define el entrenador."""
    return sorted({p["jugador"]["numero"] for p in listar_pedidos(refrescar=False)
                   if p["jugador"]["rama"] == rama and p["jugador"]["categoria"] == categoria
                   and p.get("estado") != "rechazado"})


def repetidos(pedidos: list[dict]) -> dict[str, list[str]]:
    """{id: [codigos de los otros pedidos con el mismo numero y categoria]}."""
    grupos: dict[tuple, list[dict]] = {}
    for p in pedidos:
        if p.get("estado") == "rechazado":
            continue
        j = p["jugador"]
        # el mismo jugador puede hacer dos pedidos: eso no es un numero repetido
        grupos.setdefault((j["rama"], j["categoria"], j["numero"]), []).append(p)
    salida = {}
    for grupo in grupos.values():
        personas = {g["jugador"]["nombre"].casefold() for g in grupo}
        if len(personas) < 2:
            continue
        for p in grupo:
            salida[p["id"]] = [g["codigo"] for g in grupo
                               if g["jugador"]["nombre"].casefold() != p["jugador"]["nombre"].casefold()]
    return salida


def pedidos_para_admin() -> dict:
    pedidos = listar_pedidos()
    choques = repetidos(pedidos)
    salida = []
    for p in pedidos:
        salida.append({**p,
                       "comprobante_url": url_del_comprobante(p["pago"].get("comprobante", "")),
                       "numero_repetido": choques.get(p["id"], [])})
    return {"ok": True, "pedidos": salida, "estados": ESTADOS,
            "almacen": "s3" if en_s3() else "disco"}


def atender(metodo: str, ruta: str, consulta: dict, datos: dict | None,
            cabeceras, cuerpo: bytes = b"") -> tuple[int, object]:
    """Atiende /api/tienda/*. Devuelve (codigo, respuesta).

    La respuesta es un dict (va como JSON) o una tupla (bytes, tipo, nombre)
    para lo que se descarga: el Excel y, sin S3, el comprobante."""
    admin = token_valido(cabeceras.get("X-Clave-Tienda"))
    datos = datos or {}
    try:
        if metodo == "GET" and ruta == "/api/tienda/catalogo":
            return 200, catalogo()
        if metodo == "GET" and ruta == "/api/tienda/numeros":
            return 200, {"ok": True, "ocupados": numeros_ocupados(
                consulta.get("rama", ""), consulta.get("categoria", ""))}
        if metodo == "POST" and ruta == "/api/tienda/subida":
            return 200, permiso_de_subida(datos.get("tipo"), datos.get("tamano"))
        if metodo == "PUT" and ruta == "/api/tienda/comprobante":
            if en_s3():
                return 404, {"ok": False, "mensaje": "No existe"}
            respuesta = recibir_comprobante_local(consulta, cuerpo)
            return (200 if respuesta["ok"] else 403), respuesta
        if metodo == "POST" and ruta == "/api/tienda/pedido":
            pedido = crear_pedido(datos)
            return 200, {"ok": True, "codigo": pedido["codigo"], "total": pedido["total"],
                         "items": [i["descripcion"] for i in pedido["items"]]}
        if metodo == "POST" and ruta == "/api/tienda/clave":
            return 200, abrir_sesion(datos.get("clave", ""))
        if metodo == "GET" and ruta == "/api/tienda/sesion":
            return 200, {"ok": True, "autorizado": admin}
        if metodo == "GET" and ruta == "/api/tienda/archivo":
            leido = None if en_s3() else leer_comprobante_local(consulta)
            if leido is None:
                return 404, {"ok": False, "mensaje": "El enlace venció. Actualiza la lista."}
            return 200, (leido[0], leido[1], None)

        if ruta in ("/api/tienda/pedidos", "/api/tienda/estado", "/api/tienda/excel"):
            if not admin:
                return 401, {"ok": False, "clave": True, "mensaje": "Hace falta la contraseña."}
            if metodo == "GET" and ruta == "/api/tienda/pedidos":
                return 200, pedidos_para_admin()
            if metodo == "POST" and ruta == "/api/tienda/estado":
                pedido = cambiar_estado(datos)
                return 200, {"ok": True, "pedido": {
                    **pedido, "comprobante_url": url_del_comprobante(pedido["pago"].get("comprobante", ""))},
                    "mensaje": f"Pedido {pedido['codigo']}: {ESTADOS[pedido['estado']].lower()}."}
            if metodo == "GET" and ruta == "/api/tienda/excel":
                import tienda_excel
                proveedor = consulta.get("solo") == "proveedor"
                cuerpo_xlsx = tienda_excel.armar(listar_pedidos(), solo_proveedor=proveedor)
                hora = tienda_excel.hora_chile(time.time())
                nombre = (f"{'Pedido_proveedor' if proveedor else 'Pedidos_tienda'}_"
                          f"{hora:%Y-%m-%d_%H%M}.xlsx")
                return 200, (cuerpo_xlsx,
                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             nombre)
    except ErrorDePedido as error:
        return 200, {"ok": False, "mensaje": str(error)}
    except (s3.ErrorDeS3, OSError) as error:
        alm._anotar_error(f"tienda: {error}")
        return 200, {"ok": False, "mensaje": "No se pudo hablar con el almacenamiento. "
                                             "Intenta de nuevo en un momento."}
    except ImportError:
        return 200, {"ok": False, "mensaje": "Falta openpyxl para armar el Excel."}
    return 404, {"ok": False, "mensaje": "No existe"}

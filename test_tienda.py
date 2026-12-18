"""Pruebas de la tienda (tienda.py, tienda_excel.py y sus rutas).

Lo que importa que no se rompa:

* que el total lo calcule el servidor y no lo que diga el navegador;
* que "Correcto" solo se pueda marcar con el monto exacto, porque eso es lo
  que manda el pedido a la hoja del proveedor;
* que la contraseña del admin sea otra que la de la carga, y que un token no
  sirva para otra cosa que para lo que se firmo;
* que las firmas de S3 sean las de AWS (se prueba contra su ejemplo publicado);
* que el Excel del proveedor no lleve correos ni telefonos.

Nada toca el proyecto: cada prueba escribe en una carpeta temporal.
"""

import base64
import hashlib
import hmac
import io
import json
import os
import shutil
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

import almacen_s3 as s3
import almacenamiento as alm
import tienda
from test_almacen_s3 import ENTORNO as ENTORNO_S3, S3Simulado

try:
    import openpyxl
except ImportError:          # el Excel se prueba solo si esta instalado
    openpyxl = None


SIN_S3 = {"VOLEY_S3_BUCKET": "", "AWS_ACCESS_KEY_ID": "", "AWS_SECRET_ACCESS_KEY": "",
          "AWS_SESSION_TOKEN": "", "VOLEY_CLAVE_TIENDA": "clave-de-ventas",
          "VOLEY_SECRETO": "secreto-de-prueba", "VOLEY_TIENDA_LINK_PAGO": ""}


def jugador(**cambios):
    datos = {"nombre": "Camila Peña Ibáñez", "rama": "Femenino", "categoria": "Sub-14",
             "numero": 7, "nombre_polera": "peña"}
    datos.update(cambios)
    return datos


def contacto(**cambios):
    datos = {"correo": "Familia@Ejemplo.cl", "telefono": "+56 9 1111 2222",
             "apoderado_nombre": "Apoderada de Prueba", "apoderado_telefono": "+56 9 3333 4444"}
    datos.update(cambios)
    return datos


PACK_COMPLETO = {"producto": "pack-completo", "cantidad": 2, "talla": "M",
                 "entreno": "sin", "talla_inferior": "S"}


class BaseTienda(unittest.TestCase):
    """Corriendo en casa: sin S3 y con todo en una carpeta temporal."""

    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.carpeta, True)
        for parche in (
            mock.patch.dict(os.environ, SIN_S3),
            mock.patch.object(alm, "CARPETA_ESCRITURA", self.carpeta),
            mock.patch.object(alm, "EN_SERVERLESS", False),
            mock.patch.object(tienda.time, "sleep"),   # la espera tras una clave mala
        ):
            parche.start()
            self.addCleanup(parche.stop)
        tienda._cache.clear()
        tienda._ultimo_listado = None
        self.addCleanup(tienda._cache.clear)

    def subir(self, tipo="image/jpeg", contenido=b"\xff\xd8\xff foto") -> str:
        """Sube un comprobante como lo hace la pagina sin S3. Devuelve su clave."""
        permiso = tienda.permiso_de_subida(tipo, len(contenido))
        self.assertEqual(permiso["modo"], "local")
        consulta = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(permiso["url"]).query))
        self.assertTrue(tienda.recibir_comprobante_local(consulta, contenido)["ok"])
        return permiso["clave"]

    def datos_de_pedido(self, **cambios):
        if "pago" not in cambios:
            cambios["pago"] = {"medio": "transferencia", "comprobante": self.subir()}
        datos = {"jugador": jugador(), "contacto": contacto(), "items": [dict(PACK_COMPLETO)],
                 "total_visto": 2 * 59990}
        datos.update(cambios)
        return datos

    def pedido(self, **cambios) -> dict:
        return tienda.crear_pedido(self.datos_de_pedido(**cambios))


# ----------------------------------------------------------------------
# Lo que escribe la persona
# ----------------------------------------------------------------------

class TestJugador(unittest.TestCase):

    def test_el_nombre_de_la_polera_va_en_mayusculas_con_tildes_y_enie(self):
        self.assertEqual(tienda.validar_jugador(jugador())["nombre_polera"], "PEÑA")
        for escrito, queda in (("josé", "JOSÉ"), ("d'angelo", "D'ANGELO"),
                               ("de la fuente", "DE LA FUENTE"), ("  muñoz  ", "MUÑOZ"),
                               ("ana-maría", "ANA-MARÍA"), ("j. pérez", "J. PÉREZ")):
            with self.subTest(escrito):
                self.assertEqual(tienda.validar_jugador(jugador(nombre_polera=escrito))["nombre_polera"],
                                 queda)

    def test_el_nombre_de_la_polera_no_lleva_numeros_ni_simbolos(self):
        for malo in ("CAMI7", "PEÑA!", "", "   ", "--", "A" * 15, "<b>X</b>"):
            with self.subTest(malo):
                with self.assertRaises(tienda.ErrorDePedido):
                    tienda.validar_jugador(jugador(nombre_polera=malo))

    def test_el_numero_va_de_1_a_99(self):
        self.assertEqual(tienda.validar_jugador(jugador(numero="7"))["numero"], 7)
        self.assertEqual(tienda.validar_jugador(jugador(numero=99))["numero"], 99)
        for malo in (0, 100, -1, "", "siete", None, "7.5"):
            with self.subTest(malo):
                with self.assertRaises(tienda.ErrorDePedido):
                    tienda.validar_jugador(jugador(numero=malo))

    def test_la_categoria_tiene_que_ser_de_esa_rama(self):
        tienda.validar_jugador(jugador(rama="Masculino", categoria="Premier"))
        tienda.validar_jugador(jugador(rama="Femenino", categoria="Sub-12"))
        for rama, categoria in (("Masculino", "Sub-14"), ("Femenino", "Juvenil"),
                                ("Mixto", "Adulto"), ("", "")):
            with self.subTest(rama=rama, categoria=categoria):
                with self.assertRaises(tienda.ErrorDePedido):
                    tienda.validar_jugador(jugador(rama=rama, categoria=categoria))

    def test_el_nombre_completo_hace_falta(self):
        with self.assertRaises(tienda.ErrorDePedido):
            tienda.validar_jugador(jugador(nombre=" a "))


class TestContacto(unittest.TestCase):

    def test_en_las_sub_el_apoderado_es_obligatorio(self):
        menor = tienda.validar_jugador(jugador())
        with self.assertRaises(tienda.ErrorDePedido):
            tienda.validar_contacto(contacto(apoderado_nombre=""), menor)
        with self.assertRaises(tienda.ErrorDePedido):
            tienda.validar_contacto(contacto(apoderado_telefono="12"), menor)
        datos = tienda.validar_contacto(contacto(), menor)
        self.assertEqual(datos["apoderado"]["nombre"], "Apoderada de Prueba")
        self.assertEqual(datos["correo"], "familia@ejemplo.cl")

    def test_un_adulto_no_necesita_apoderado_salvo_que_se_marque_menor(self):
        adulto = tienda.validar_jugador(jugador(rama="Masculino", categoria="Adulto"))
        sin = contacto(apoderado_nombre="", apoderado_telefono="")
        self.assertIsNone(tienda.validar_contacto(sin, adulto)["apoderado"])
        with self.assertRaises(tienda.ErrorDePedido):
            tienda.validar_contacto({**sin, "menor": True}, adulto)

    def test_correo_y_telefono_se_revisan(self):
        adulto = tienda.validar_jugador(jugador(rama="Masculino", categoria="TC"))
        for malo in ({"correo": "sin-arroba"}, {"correo": "a@b"}, {"telefono": "1234"},
                     {"telefono": "1" * 16}):
            with self.subTest(malo):
                with self.assertRaises(tienda.ErrorDePedido):
                    tienda.validar_contacto(contacto(**malo), adulto)


# ----------------------------------------------------------------------
# Articulos y plata
# ----------------------------------------------------------------------

class TestArticulos(unittest.TestCase):

    def test_los_precios_que_dio_el_club(self):
        self.assertEqual(tienda.PRODUCTO_POR_ID["pack-juego-short"]["precio"], 45990)
        self.assertEqual(tienda.PRODUCTO_POR_ID["polera-juego"]["precio"], 19990)

    def test_el_total_se_calcula_aca_y_no_se_cree_el_precio_que_viene(self):
        items, total = tienda.validar_items(
            [{**PACK_COMPLETO, "precio": 1, "subtotal": 1},
             {"producto": "inferior", "cantidad": 1, "talla_inferior": "XS"}], "Femenino")
        self.assertEqual(total, 2 * 59990 + 12990)
        self.assertEqual([i["subtotal"] for i in items], [2 * 59990, 12990])

    def test_short_o_calza_segun_la_rama(self):
        items, _ = tienda.validar_items(
            [{"producto": "pack-juego-short", "cantidad": 1, "talla": "M", "talla_inferior": "S"},
             {"producto": "inferior", "cantidad": 1, "talla_inferior": "S"}], "Femenino")
        self.assertEqual(items[0]["nombre"], "2 poleras de juego + calza")
        self.assertEqual(items[1]["nombre"], "Calza")
        items, _ = tienda.validar_items(
            [{"producto": "inferior", "cantidad": 1, "talla_inferior": "L"}], "Masculino")
        self.assertEqual(items[0]["nombre"], "Short")
        self.assertEqual(items[0]["descripcion"], "1 x Short (talla L)")

    def test_cada_articulo_se_abre_en_las_prendas_que_fabrica_el_proveedor(self):
        items, _ = tienda.validar_items([dict(PACK_COMPLETO)], "Femenino")
        self.assertEqual(items[0]["prendas"], [
            {"prenda": "Polera de juego", "talla": "M", "cantidad": 4},
            {"prenda": "Polera de entrenamiento sin mangas", "talla": "M", "cantidad": 2},
            {"prenda": "Calza", "talla": "S", "cantidad": 2},
        ])

    def test_la_polera_de_entrenamiento_suelta_ya_dice_que_manga_es(self):
        items, _ = tienda.validar_items(
            [{"producto": "entreno-mangas", "cantidad": 1, "talla": "L", "entreno": "sin"}],
            "Masculino")
        self.assertEqual(items[0]["entreno"], "mangas")
        self.assertEqual(items[0]["prendas"][0]["prenda"], "Polera de entrenamiento con mangas")

    def test_lo_que_falta_o_sobra_se_rechaza(self):
        malos = {
            "vacio": [],
            "no es lista": "pack-completo",
            "producto que no existe": [{"producto": "taza", "cantidad": 1}],
            "sin talla": [{**PACK_COMPLETO, "talla": ""}],
            "talla rara": [{**PACK_COMPLETO, "talla": "XXXL"}],
            "sin manga": [{**PACK_COMPLETO, "entreno": ""}],
            "sin talla de abajo": [{**PACK_COMPLETO, "talla_inferior": ""}],
            "cantidad 0": [{**PACK_COMPLETO, "cantidad": 0}],
            "cantidad 11": [{**PACK_COMPLETO, "cantidad": 11}],
            "demasiadas lineas": [dict(PACK_COMPLETO, cantidad=1)] * (tienda.MAXIMO_ITEMS + 1),
        }
        for caso, items in malos.items():
            with self.subTest(caso):
                with self.assertRaises(tienda.ErrorDePedido):
                    tienda.validar_items(items, "Femenino")

    def test_el_catalogo_tiene_lo_que_la_pagina_necesita(self):
        with mock.patch.dict(os.environ, SIN_S3), mock.patch.object(alm, "EN_SERVERLESS", False):
            datos = tienda.catalogo()
        for clave in ("productos", "tallas", "categorias", "guia_tallas", "transferencia",
                      "link_pago", "recibe_pedidos"):
            self.assertIn(clave, datos)
        self.assertTrue(datos["recibe_pedidos"])
        self.assertEqual(datos["link_pago"], "")


# ----------------------------------------------------------------------
# Hacer un pedido
# ----------------------------------------------------------------------

class TestPedido(BaseTienda):

    def test_el_pedido_queda_guardado_con_su_codigo(self):
        pedido = self.pedido()
        self.assertRegex(pedido["id"], r"^\d{8}-[A-HJ-NP-Z2-9]{6}$")
        self.assertEqual(pedido["codigo"], pedido["id"][-6:])
        self.assertEqual(pedido["total"], 2 * 59990)
        self.assertEqual(pedido["estado"], "pendiente")
        self.assertEqual(tienda.leer_pedido(pedido["id"]), pedido)
        self.assertEqual([p["id"] for p in tienda.listar_pedidos()], [pedido["id"]])
        self.assertTrue((self.carpeta / "tienda" / "pedidos" / f"{pedido['id']}.json").is_file())

    def test_si_el_total_cambio_se_avisa(self):
        with self.assertRaisesRegex(tienda.ErrorDePedido, "precios cambiaron"):
            self.pedido(total_visto=100)
        self.assertEqual(tienda.listar_pedidos(), [])

    def test_la_transferencia_necesita_el_comprobante_subido(self):
        with self.assertRaisesRegex(tienda.ErrorDePedido, "comprobante"):
            self.pedido(pago={"medio": "transferencia", "comprobante": ""})
        inventado = "tienda/comprobantes/20261218-AAAAAAAAAAAA.jpg"
        with self.assertRaisesRegex(tienda.ErrorDePedido, "No encontramos"):
            self.pedido(pago={"medio": "transferencia", "comprobante": inventado})
        for raro in ("../servidor_voley.py", "tienda/pedidos/x.json", "/etc/passwd"):
            with self.subTest(raro):
                with self.assertRaises(tienda.ErrorDePedido):
                    self.pedido(pago={"medio": "transferencia", "comprobante": raro})

    def test_el_link_de_pago_solo_si_esta_configurado(self):
        with self.assertRaisesRegex(tienda.ErrorDePedido, "link"):
            self.pedido(pago={"medio": "link"})
        with mock.patch.dict(os.environ, {"VOLEY_TIENDA_LINK_PAGO": "https://pago.ejemplo/x"}):
            pedido = self.pedido(pago={"medio": "link"})
        self.assertEqual(pedido["pago"], {"medio": "link", "comprobante": ""})

    def test_el_campo_trampa_frena_a_los_bots(self):
        with self.assertRaises(tienda.ErrorDePedido):
            self.pedido(sitio_web="http://spam")

    def test_alojado_sin_s3_no_se_reciben_pedidos(self):
        # /tmp de Lambda se borra solo: mejor no recibir que perder un pago
        with mock.patch.object(alm, "EN_SERVERLESS", True):
            self.assertFalse(tienda.catalogo()["recibe_pedidos"])
            with self.assertRaises(tienda.ErrorDePedido):
                tienda.permiso_de_subida("image/png", 100)


class TestSubidaSinS3(BaseTienda):

    def test_tipos_y_tamanos(self):
        for tipo in ("image/jpeg", "image/png", "image/heic", "application/pdf"):
            with self.subTest(tipo):
                self.assertTrue(tienda.permiso_de_subida(tipo, 1000)["ok"])
        for tipo, tamano in (("text/html", 10), ("image/svg+xml", 10), ("image/png", 0),
                             ("image/png", tienda.MAXIMO_COMPROBANTE + 1)):
            with self.subTest(tipo=tipo, tamano=tamano):
                with self.assertRaises(tienda.ErrorDePedido):
                    tienda.permiso_de_subida(tipo, tamano)

    def test_el_permiso_sirve_solo_para_esa_clave_y_hasta_que_vence(self):
        permiso = tienda.permiso_de_subida("image/png", 10)
        consulta = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(permiso["url"]).query))
        otra = {**consulta, "clave": consulta["clave"].replace(".png", ".pdf")}
        self.assertFalse(tienda.recibir_comprobante_local(otra, b"x")["ok"])
        vencido = {**consulta, "vence": str(int(time.time()) - 1)}
        self.assertFalse(tienda.recibir_comprobante_local(vencido, b"x")["ok"])
        demasiado = b"x" * (tienda.MAXIMO_COMPROBANTE + 1)
        self.assertFalse(tienda.recibir_comprobante_local(consulta, demasiado)["ok"])
        self.assertTrue(tienda.recibir_comprobante_local(consulta, b"x")["ok"])

    def test_el_admin_ve_el_comprobante_con_un_enlace_firmado(self):
        clave = self.subir(contenido=b"\xff\xd8\xff la foto")
        url = tienda.url_del_comprobante(clave)
        consulta = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.assertEqual(tienda.leer_comprobante_local(consulta), (b"\xff\xd8\xff la foto", "image/jpeg"))
        self.assertIsNone(tienda.leer_comprobante_local({**consulta, "firma": "0" * 64}))
        self.assertIsNone(tienda.leer_comprobante_local({**consulta, "vence": "1"}))


# ----------------------------------------------------------------------
# El admin
# ----------------------------------------------------------------------

class TestEstados(BaseTienda):

    def test_correcto_solo_con_el_monto_exacto(self):
        pedido = self.pedido()
        with self.assertRaisesRegex(tienda.ErrorDePedido, "Monto no coincide"):
            tienda.cambiar_estado({"id": pedido["id"], "estado": "verificado", "monto_pagado": 100000})
        with self.assertRaisesRegex(tienda.ErrorDePedido, "monto"):
            tienda.cambiar_estado({"id": pedido["id"], "estado": "verificado"})
        listo = tienda.cambiar_estado({"id": pedido["id"], "estado": "verificado",
                                       "monto_pagado": "$119.980"})
        self.assertEqual(listo["estado"], "verificado")
        self.assertEqual(listo["monto_pagado"], 119980)
        self.assertIsNotNone(listo["verificado"])
        self.assertEqual(tienda.leer_pedido(pedido["id"])["estado"], "verificado")

    def test_monto_no_coincide_anota_lo_pagado(self):
        pedido = self.pedido()
        with self.assertRaisesRegex(tienda.ErrorDePedido, "correcto"):
            tienda.cambiar_estado({"id": pedido["id"], "estado": "diferencia", "monto_pagado": 119980})
        listo = tienda.cambiar_estado({"id": pedido["id"], "estado": "diferencia",
                                       "monto_pagado": "100.000", "nota": "falta 19.980"})
        self.assertEqual((listo["estado"], listo["monto_pagado"], listo["nota"]),
                         ("diferencia", 100000, "falta 19.980"))
        self.assertIsNone(listo["verificado"])

    def test_solo_se_entrega_lo_pagado(self):
        pedido = self.pedido()
        with self.assertRaises(tienda.ErrorDePedido):
            tienda.cambiar_estado({"id": pedido["id"], "estado": "entregado"})
        tienda.cambiar_estado({"id": pedido["id"], "estado": "verificado", "monto_pagado": 119980})
        listo = tienda.cambiar_estado({"id": pedido["id"], "estado": "entregado"})
        self.assertEqual(listo["estado"], "entregado")
        self.assertEqual(listo["monto_pagado"], 119980)     # se conserva

    def test_volver_a_revisar_borra_la_verificacion_y_todo_queda_en_el_historial(self):
        pedido = self.pedido()
        tienda.cambiar_estado({"id": pedido["id"], "estado": "verificado", "monto_pagado": 119980})
        listo = tienda.cambiar_estado({"id": pedido["id"], "estado": "pendiente"})
        self.assertIsNone(listo["verificado"])
        self.assertEqual([h["estado"] for h in listo["historial"]],
                         ["pendiente", "verificado", "pendiente"])

    def test_pedidos_y_estados_que_no_existen(self):
        pedido = self.pedido()
        for datos in ({"id": "20261218-ZZZZZZ", "estado": "verificado"},
                      {"id": "../../secreto", "estado": "verificado"},
                      {"id": pedido["id"], "estado": "borrado"},
                      {"id": pedido["id"], "estado": "diferencia", "monto_pagado": "mucho"}):
            with self.subTest(datos):
                with self.assertRaises(tienda.ErrorDePedido):
                    tienda.cambiar_estado(datos)


class TestNumeros(BaseTienda):

    def test_mismo_numero_en_la_misma_categoria_se_avisa(self):
        uno = self.pedido()
        otro = self.pedido(jugador=jugador(nombre="Josefa Rojas", nombre_polera="rojas"),
                           items=[{"producto": "polera-juego", "cantidad": 1, "talla": "S"}],
                           total_visto=19990)
        # la misma persona con un segundo pedido no es un numero repetido
        self.pedido(items=[{"producto": "polera-juego", "cantidad": 1, "talla": "S"}],
                    total_visto=19990)
        # otra categoria tampoco
        self.pedido(jugador=jugador(nombre="Otra", categoria="Sub-16", nombre_polera="otra"))

        choques = tienda.repetidos(tienda.listar_pedidos())
        self.assertEqual(choques[uno["id"]], [otro["codigo"]])
        self.assertIn(uno["codigo"], choques[otro["id"]])
        self.assertEqual(tienda.numeros_ocupados("Femenino", "Sub-14"), [7])
        self.assertEqual(tienda.numeros_ocupados("Masculino", "Sub-14"), [])

        # un pedido rechazado libera el numero
        tienda.cambiar_estado({"id": otro["id"], "estado": "rechazado"})
        self.assertNotIn(uno["id"], tienda.repetidos(tienda.listar_pedidos()))


class TestContrasena(BaseTienda):

    def test_la_clave_abre_y_el_token_vale(self):
        self.assertFalse(tienda.abrir_sesion("otra")["ok"])
        self.assertFalse(tienda.abrir_sesion("")["ok"])
        sesion = tienda.abrir_sesion("clave-de-ventas")
        self.assertTrue(sesion["ok"])
        self.assertTrue(tienda.token_valido(sesion["token"]))

    def test_un_token_cambiado_o_vencido_no_vale(self):
        token = tienda.abrir_sesion("clave-de-ventas")["token"]
        vence, firma = token.split(".")
        self.assertFalse(tienda.token_valido(f"{int(vence) + 999}.{firma}"))
        self.assertFalse(tienda.token_valido(f"{vence}.{'0' * 64}"))
        self.assertFalse(tienda.token_valido(""))
        self.assertFalse(tienda.token_valido(None))
        viejo = str(int(time.time()) - 10)
        self.assertFalse(tienda.token_valido(f"{viejo}.{tienda._firma('admin|' + viejo)}"))

    def test_un_permiso_de_subida_no_sirve_de_token(self):
        # cada firma lleva delante para que es
        vence = str(int(time.time()) + 600)
        self.assertFalse(tienda.token_valido(f"{vence}.{tienda._firma('subir|' + vence)}"))

    def test_alojado_sin_la_variable_el_admin_queda_cerrado(self):
        sin = {**SIN_S3, "VOLEY_CLAVE_TIENDA": ""}
        with mock.patch.dict(os.environ, sin), mock.patch.object(alm, "EN_SERVERLESS", True):
            self.assertIn("VOLEY_CLAVE_TIENDA", tienda.abrir_sesion("tienda")["mensaje"])
            vence = str(int(time.time()) + 600)
            self.assertFalse(tienda.token_valido(f"{vence}.{tienda._firma('admin|' + vence)}"))
        # en casa, sin la variable, vale la de prueba
        with mock.patch.dict(os.environ, sin):
            self.assertTrue(tienda.abrir_sesion(tienda.CLAVE_LOCAL)["ok"])


class TestRutas(BaseTienda):

    def atender(self, metodo, ruta, datos=None, token="", consulta=None, cuerpo=b""):
        cabeceras = {"X-Clave-Tienda": token} if token else {}
        return tienda.atender(metodo, ruta, consulta or {}, datos, cabeceras, cuerpo)

    def test_lo_del_admin_pide_la_contrasena(self):
        for metodo, ruta in (("GET", "/api/tienda/pedidos"), ("POST", "/api/tienda/estado"),
                             ("GET", "/api/tienda/excel")):
            with self.subTest(ruta):
                codigo, respuesta = self.atender(metodo, ruta, {}, token="123.abc")
                self.assertEqual(codigo, 401)
                self.assertTrue(respuesta["clave"])

    def test_el_recorrido_completo(self):
        codigo, catalogo = self.atender("GET", "/api/tienda/catalogo")
        self.assertEqual(codigo, 200)
        self.assertTrue(catalogo["productos"])

        codigo, permiso = self.atender("POST", "/api/tienda/subida",
                                       {"tipo": "application/pdf", "tamano": 9})
        consulta = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(permiso["url"]).query))
        codigo, subida = self.atender("PUT", "/api/tienda/comprobante", consulta=consulta,
                                      cuerpo=b"%PDF-1.4 x")
        self.assertEqual((codigo, subida["ok"]), (200, True))

        codigo, creado = self.atender("POST", "/api/tienda/pedido", self.datos_de_pedido(
            pago={"medio": "transferencia", "comprobante": permiso["clave"]}))
        self.assertTrue(creado["ok"], creado)
        self.assertEqual(creado["total"], 119980)

        _, ocupados = self.atender("GET", "/api/tienda/numeros",
                                   consulta={"rama": "Femenino", "categoria": "Sub-14"})
        self.assertEqual(ocupados["ocupados"], [7])

        _, sesion = self.atender("POST", "/api/tienda/clave", {"clave": "clave-de-ventas"})
        token = sesion["token"]
        _, lista = self.atender("GET", "/api/tienda/pedidos", token=token)
        self.assertEqual(lista["almacen"], "disco")
        (pedido,) = lista["pedidos"]
        self.assertEqual(pedido["codigo"], creado["codigo"])
        self.assertIn("/api/tienda/archivo?", pedido["comprobante_url"])

        archivo = urllib.parse.parse_qsl(urllib.parse.urlsplit(pedido["comprobante_url"]).query)
        codigo, (contenido, tipo, _) = self.atender("GET", "/api/tienda/archivo",
                                                   consulta=dict(archivo))
        self.assertEqual((codigo, contenido, tipo), (200, b"%PDF-1.4 x", "application/pdf"))

        _, cambio = self.atender("POST", "/api/tienda/estado", {
            "id": pedido["id"], "estado": "verificado", "monto_pagado": "119980"}, token=token)
        self.assertTrue(cambio["ok"], cambio)
        self.assertIn("pago correcto", cambio["mensaje"])

        if openpyxl is not None:
            codigo, (xlsx, tipo, nombre) = self.atender("GET", "/api/tienda/excel", token=token,
                                                        consulta={"solo": "proveedor"})
            self.assertEqual(codigo, 200)
            self.assertTrue(xlsx.startswith(b"PK"))
            self.assertTrue(nombre.startswith("Pedido_proveedor_"))

    def test_un_error_de_validacion_vuelve_como_mensaje(self):
        codigo, respuesta = self.atender("POST", "/api/tienda/pedido", {"jugador": {}})
        self.assertEqual(codigo, 200)
        self.assertFalse(respuesta["ok"])
        self.assertTrue(respuesta["mensaje"])

    def test_sin_s3_la_ruta_de_subida_local_existe_y_con_s3_no(self):
        with mock.patch.object(tienda, "en_s3", return_value=True):
            codigo, _ = self.atender("PUT", "/api/tienda/comprobante", consulta={}, cuerpo=b"x")
        self.assertEqual(codigo, 404)


# ----------------------------------------------------------------------
# El Excel
# ----------------------------------------------------------------------

@unittest.skipIf(openpyxl is None, "falta openpyxl")
class TestExcel(BaseTienda):

    def setUp(self):
        super().setUp()
        import tienda_excel
        self.excel = tienda_excel
        self.pagado = self.pedido()
        tienda.cambiar_estado({"id": self.pagado["id"], "estado": "verificado", "monto_pagado": 119980})
        self.pendiente = self.pedido(
            jugador=jugador(rama="Masculino", categoria="TC", nombre="Tomás Fuentes",
                            numero=12, nombre_polera="fuentes"),
            items=[{"producto": "pack-juego-short", "cantidad": 1, "talla": "L", "talla_inferior": "L"}],
            total_visto=45990)

    def libro(self, **opciones):
        return openpyxl.load_workbook(io.BytesIO(
            self.excel.armar(tienda.listar_pedidos(), **opciones)))

    @staticmethod
    def filas(hoja, desde=5):
        return [fila for fila in hoja.iter_rows(min_row=desde, values_only=True)
                if any(v is not None for v in fila)]

    def test_las_tres_hojas(self):
        libro = self.libro()
        self.assertEqual(libro.sheetnames, ["Pedidos", "Proveedor", "Resumen"])
        self.assertEqual(len(self.filas(libro["Pedidos"])), 2)

    def test_al_proveedor_va_solo_lo_pagado_y_por_prenda(self):
        filas = self.filas(self.libro()["Proveedor"])
        self.assertEqual([f[:6] for f in filas], [
            ("Sub-14 Femenino", 7, "PEÑA", "Polera de juego", "M", 4),
            ("Sub-14 Femenino", 7, "PEÑA", "Polera de entrenamiento sin mangas", "M", 2),
            ("Sub-14 Femenino", 7, "—", "Calza", "S", 2),
        ])
        self.assertNotIn("Tomás Fuentes", [f[6] for f in filas])

    def test_el_excel_del_proveedor_no_lleva_datos_de_contacto(self):
        libro = self.libro(solo_proveedor=True)
        self.assertEqual(libro.sheetnames, ["Proveedor", "Prendas"])
        celdas = {str(v) for hoja in libro for fila in hoja.iter_rows(values_only=True)
                  for v in fila if v is not None}
        for privado in ("familia@ejemplo.cl", "+56 9 1111 2222", "Apoderada de Prueba", "119980"):
            self.assertFalse(any(privado in c for c in celdas), privado)

    def test_sin_pedidos_no_se_cae(self):
        libro = openpyxl.load_workbook(io.BytesIO(self.excel.armar([])))
        self.assertEqual(libro.sheetnames, ["Pedidos", "Proveedor", "Resumen"])


# ----------------------------------------------------------------------
# Las firmas de S3
# ----------------------------------------------------------------------

def _clave_aws(secreto, dia, region, servicio="s3"):
    """La derivacion de AWS escrita aparte, para no probar el codigo contra si mismo."""
    k = hmac.new(("AWS4" + secreto).encode(), dia.encode(), hashlib.sha256).digest()
    for parte in (region, servicio, "aws4_request"):
        k = hmac.new(k, parte.encode(), hashlib.sha256).digest()
    return k


EJEMPLO_AWS = {"VOLEY_S3_BUCKET": "examplebucket", "VOLEY_S3_REGION": "us-east-1",
               "AWS_ACCESS_KEY_ID": "AKIAIOSFODNN7EXAMPLE",
               "AWS_SECRET_ACCESS_KEY": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
               "AWS_SESSION_TOKEN": ""}


class TestFirmasS3(unittest.TestCase):

    def test_url_firmada_igual_al_ejemplo_de_aws(self):
        # "Authenticating Requests: Using Query Parameters", ejemplo de GET /test.txt
        with mock.patch.dict(os.environ, EJEMPLO_AWS), \
             mock.patch.object(s3, "anfitrion", return_value="examplebucket.s3.amazonaws.com"):
            url = s3.url_firmada("test.txt", 86400, momento="20130524T000000Z")
        partes = urllib.parse.urlsplit(url)
        consulta = dict(urllib.parse.parse_qsl(partes.query))
        self.assertEqual(partes.netloc + partes.path, "examplebucket.s3.amazonaws.com/test.txt")
        self.assertEqual(consulta["X-Amz-Signature"],
                         "aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")
        self.assertEqual(consulta["X-Amz-Credential"],
                         "AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request")

    def test_url_firmada_lleva_el_token_del_rol(self):
        with mock.patch.dict(os.environ, {**EJEMPLO_AWS, "AWS_SESSION_TOKEN": "tok/en+="}):
            url = s3.url_firmada("tienda/comprobantes/a.jpg", 900)
        self.assertEqual(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
                         ["X-Amz-Security-Token"], "tok/en+=")

    def test_el_formulario_de_subida_limita_clave_tipo_y_tamano(self):
        with mock.patch.dict(os.environ, {**EJEMPLO_AWS, "AWS_SESSION_TOKEN": "sesion"}):
            url, campos = s3.formulario_de_subida("tienda/comprobantes/x.png", "image/png",
                                                  1000, 900, momento="20261218T120000Z")
        self.assertEqual(url, "https://examplebucket.s3.us-east-1.amazonaws.com/")
        politica = json.loads(base64.b64decode(campos["policy"]))
        self.assertEqual(politica["expiration"], "2026-12-18T12:15:00Z")
        condiciones = politica["conditions"]
        for esperada in ({"bucket": "examplebucket"}, {"key": "tienda/comprobantes/x.png"},
                         {"Content-Type": "image/png"}, {"x-amz-security-token": "sesion"},
                         ["content-length-range", 1, 1000]):
            self.assertIn(esperada, condiciones)
        # cada campo que se manda esta en la politica, si no S3 rechaza la subida
        for nombre, valor in campos.items():
            if nombre not in ("policy", "x-amz-signature"):
                self.assertIn({nombre: valor}, condiciones)
        firma = hmac.new(_clave_aws(EJEMPLO_AWS["AWS_SECRET_ACCESS_KEY"], "20261218", "us-east-1"),
                         campos["policy"].encode(), hashlib.sha256).hexdigest()
        self.assertEqual(campos["x-amz-signature"], firma)


class TestTiendaConS3(BaseTienda):
    """Lo mismo, guardando en un bucket simulado."""

    def setUp(self):
        super().setUp()
        parche = mock.patch.dict(os.environ, {**ENTORNO_S3, "VOLEY_CLAVE_TIENDA": "clave-de-ventas"})
        parche.start()
        self.addCleanup(parche.stop)
        self.bucket = S3Simulado()
        parche = mock.patch.object(s3.urllib.request, "urlopen", self.bucket.urlopen)
        parche.start()
        self.addCleanup(parche.stop)

    def subir(self, tipo="image/jpeg", contenido=b"\xff\xd8\xff foto") -> str:
        """Lo que haria el navegador con el formulario firmado: subir derecho al bucket."""
        permiso = tienda.permiso_de_subida(tipo, len(contenido))
        self.assertEqual(permiso["modo"], "s3")
        self.bucket.archivos[permiso["clave"]] = (contenido, "etag-comprobante")
        return permiso["clave"]

    def test_pedido_y_comprobante_quedan_en_el_bucket(self):
        permiso = tienda.permiso_de_subida("image/jpeg", 2000)
        self.assertEqual(permiso["modo"], "s3")
        self.assertEqual(permiso["campos"]["key"], permiso["clave"])
        # lo que haria el navegador con el formulario firmado
        self.bucket.archivos[permiso["clave"]] = (b"foto", "etag-foto")

        pedido = tienda.crear_pedido(self.datos_de_pedido(
            pago={"medio": "transferencia", "comprobante": permiso["clave"]}))
        self.assertIn(f"tienda/pedidos/{pedido['id']}.json", self.bucket.archivos)
        self.assertEqual(tienda.leer_pedido(pedido["id"])["total"], 119980)

        tienda._cache.clear()
        (leido,) = tienda.listar_pedidos()
        self.assertEqual(leido["id"], pedido["id"])

        url = tienda.pedidos_para_admin()["pedidos"][0]["comprobante_url"]
        self.assertTrue(url.startswith("https://voley-prueba.s3.us-east-1.amazonaws.com/tienda/comprobantes/"))
        self.assertIn("X-Amz-Signature=", url)

    def test_un_comprobante_que_no_se_subio_no_cuenta(self):
        permiso = tienda.permiso_de_subida("image/jpeg", 2000)
        with self.assertRaisesRegex(tienda.ErrorDePedido, "No encontramos"):
            tienda.crear_pedido(self.datos_de_pedido(
                pago={"medio": "transferencia", "comprobante": permiso["clave"]}))

    def test_el_listado_baja_solo_lo_que_cambio(self):
        primero = tienda.crear_pedido(self.datos_de_pedido())
        tienda.listar_pedidos()
        antes = self.bucket.cuenta["GET"]
        tienda.listar_pedidos()
        self.assertEqual(self.bucket.cuenta["GET"], antes)      # nada nuevo, nada que bajar
        tienda.cambiar_estado({"id": primero["id"], "estado": "rechazado"})
        tienda._cache.clear()
        self.assertEqual(tienda.listar_pedidos()[0]["estado"], "rechazado")


if __name__ == "__main__":
    unittest.main()


# ----------------------------------------------------------------------
# Por el servidor, como llega desde Lambda
# ----------------------------------------------------------------------

from test_lambda_handler import BaseLambda, evento  # noqa: E402
import lambda_handler as lh  # noqa: E402


class TestEnLambda(BaseLambda):

    def setUp(self):
        super().setUp()
        for parche in (mock.patch.dict(os.environ, SIN_S3),
                       mock.patch.object(tienda.time, "sleep")):
            parche.start()
            self.addCleanup(parche.stop)
        tienda._cache.clear()
        tienda._ultimo_listado = None

    def pedir(self, metodo, ruta, *, cuerpo=None, consulta="", clave_tienda=""):
        cabeceras = {"x-clave-tienda": clave_tienda} if clave_tienda else {}
        return lh.handler(evento(metodo, ruta, cuerpo=cuerpo, consulta=consulta,
                                 cabeceras=cabeceras))

    def test_las_paginas_se_sirven(self):
        for ruta, busca in (("/tienda", "Tienda del club"), ("/tienda/", "Tienda del club"),
                            ("/tienda/admin", "Admin de la tienda")):
            with self.subTest(ruta):
                respuesta = self.pedir("GET", ruta)
                self.assertEqual(respuesta["statusCode"], 200)
                self.assertIn(busca, respuesta["body"])
        for ruta in ("/tienda.css", "/tienda-comun.js", "/tienda.js", "/tienda-admin.js"):
            with self.subTest(ruta):
                self.assertEqual(self.pedir("GET", ruta)["statusCode"], 200)
        self.assertIn('href="/tienda"', self.pedir("GET", "/")["body"])

    def test_la_clave_de_la_carga_no_abre_la_tienda(self):
        token_carga = self.entrar()
        respuesta = self.pedir("GET", "/api/tienda/pedidos", clave_tienda=token_carga)
        self.assertEqual(respuesta["statusCode"], 401)
        respuesta = self.pedir("POST", "/api/tienda/clave", cuerpo={"clave": "test123"})
        self.assertFalse(json.loads(respuesta["body"])["ok"])

    def test_el_excel_viaja_en_base64(self):
        token = json.loads(self.pedir("POST", "/api/tienda/clave",
                                      cuerpo={"clave": "clave-de-ventas"})["body"])["token"]
        respuesta = self.pedir("GET", "/api/tienda/excel", clave_tienda=token)
        self.assertEqual(respuesta["statusCode"], 200)
        if openpyxl is not None:
            self.assertTrue(respuesta["isBase64Encoded"])
            self.assertTrue(base64.b64decode(respuesta["body"]).startswith(b"PK"))
            self.assertIn("attachment", respuesta["headers"].get("Content-Disposition", ""))

    def test_el_catalogo_y_un_pedido_comprimido(self):
        respuesta = self.pedir("GET", "/api/tienda/catalogo")
        self.assertTrue(json.loads(respuesta["body"])["productos"])
        # la pagina manda el cuerpo en gzip+base64 por el WAF de 8 KB
        import gzip
        comprimido = {"z": base64.b64encode(gzip.compress(json.dumps({"jugador": {}}).encode())).decode()}
        respuesta = self.pedir("POST", "/api/tienda/pedido", cuerpo=comprimido)
        self.assertEqual(json.loads(respuesta["body"])["mensaje"],
                         "Falta el nombre completo del jugador o jugadora.")

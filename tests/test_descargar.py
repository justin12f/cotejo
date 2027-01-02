"""Pruebas del descargador: sin red y sin necesitar obscura instalado.

Lo que devuelve el falso es lo observado con `obscura mcp` 0.3.0;
`test_obscura_real.py` comprueba que siga siendo así.
"""

import json
import subprocess
import sys
from email.message import Message
from http.client import InvalidURL
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from cotejo import descargar
from cotejo.descargar import ErrorDescarga, obscura

URL = "https://ejemplo.mx/nota"
HTML = "<!DOCTYPE html>\n<html><head></head><body><p>hola</p></body></html>\n"


ROBOTS = "https://ejemplo.mx/robots.txt"


def estado_http(url, codigo):
    return HTTPError(url, codigo, "error", Message(), BytesIO(b""))


@pytest.fixture
def ejecutar(monkeypatch):
    """Reemplaza la ejecución de obscura y anota cada llamada."""

    class Falso:
        codigo, error, excepcion = 0, "", None
        salida = None  # si no es None, sustituye a toda la respuesta
        html, estado = HTML, 200
        documento = None  # URL que acabó cargando, si no es la pedida
        fallos = ()  # llamadas que obscura responde con error

        def __init__(self):
            self.llamadas = []

        def __call__(self, comando, entrada):
            self.llamadas.append((comando, entrada))
            if self.excepcion:
                raise self.excepcion
            salida = self.salida
            if salida is None:
                salida = self.respuestas(self.pedida())
            return subprocess.CompletedProcess(
                comando, self.codigo, salida, self.error
            )

        def mensajes(self):
            entrada = self.llamadas[-1][1]
            return [json.loads(linea) for linea in entrada.splitlines()]

        def pedida(self):
            [url] = [
                m["params"]["arguments"]["url"]
                for m in self.mensajes()
                if m.get("params", {}).get("name") == "browser_navigate"
            ]
            return url

        def respuestas(self, url):
            """Responde a cada llamada con el id que traía."""
            documento = self.documento or url
            textos = {
                "browser_navigate": f"Navigated to {documento} — \"Nota\"",
                "browser_evaluate": self.html,
                "espera": "",
                "browser_network_requests": (
                    f"[{self.estado}] GET {documento} (170B)\n"
                    "[404] GET https://ejemplo.mx/e.css (9B)"
                ),
            }
            lineas = []
            for mensaje in self.mensajes():
                if "id" not in mensaje:
                    continue
                if mensaje["method"] != "tools/call":
                    resultado = {"protocolVersion": "2024-11-05"}
                else:
                    nombre = mensaje["params"]["name"]
                    if "Promise" in mensaje["params"]["arguments"].get("expression", ""):
                        nombre = "espera"
                    resultado = {
                        "content": [{"type": "text", "text": textos[nombre]}]
                    }
                    if nombre in self.fallos:
                        resultado["isError"] = True
                lineas.append(
                    json.dumps({"jsonrpc": "2.0", "id": mensaje["id"],
                                "result": resultado}, ensure_ascii=False)
                )
            return "\n".join(lineas) + "\n"

    falso = Falso()
    monkeypatch.setattr(descargar, "_ejecutar", falso)
    return falso


def test_devuelve_el_html_de_obscura(ejecutar):
    assert obscura(URL) == HTML

    ((comando, _),) = ejecutar.llamadas
    assert comando[:5] == ["obscura", "mcp", "--user-agent", "cotejo/0.1", "--proxy"]
    assert comando[5].startswith("http://127.0.0.1:")
    assert len(comando) == 6
    assert ejecutar.pedida() == URL


# El caso del informe: la comprobación recibe 200 y obscura, un bloqueo.
@pytest.mark.parametrize("estado", [403, 429, 503])
def test_un_bloqueo_solo_a_obscura_es_un_error(ejecutar, estado):
    ejecutar.estado = estado

    with pytest.raises(ErrorDescarga, match=str(estado)) as error:
        obscura(URL)

    assert error.value.estado == estado


def test_una_redireccion_solo_a_obscura_es_un_error(ejecutar):
    ejecutar.documento = "https://ejemplo.mx/"

    with pytest.raises(ErrorDescarga, match="otra página.*https://ejemplo.mx/"):
        obscura(URL)


def test_los_separadores_de_linea_unicode_no_parten_la_respuesta(ejecutar):
    ejecutar.html = "<p>uno\u2028dos\u2029tres\u0085cuatro</p>"

    assert obscura(URL) == ejecutar.html


def test_una_pagina_reescrita_por_javascript_se_acepta(ejecutar):
    ejecutar.html = "<html><head><title>(3) Otro título</title></head></html>"

    assert obscura(URL) == ejecutar.html


@pytest.mark.parametrize(
    "fallo", ["browser_navigate", "browser_evaluate", "browser_network_requests"]
)
def test_un_error_de_obscura_lanza_error(ejecutar, fallo):
    ejecutar.fallos = (fallo,)

    with pytest.raises(ErrorDescarga, match="obscura falló"):
        obscura(URL)


def test_si_la_espera_se_agota_se_toma_el_html_que_haya(ejecutar):
    ejecutar.fallos = ("espera",)

    assert obscura(URL) == HTML


@pytest.mark.parametrize("salida", ["", "no es json\n", "[]\n", '{"id": 1}\n'])
def test_salida_ininteligible_lanza_error(ejecutar, salida):
    ejecutar.salida = salida

    with pytest.raises(ErrorDescarga, match="obscura"):
        obscura(URL)


def test_sin_estado_http_lanza_error(ejecutar):
    ejecutar.estado = "?"

    with pytest.raises(ErrorDescarga, match="estado"):
        obscura(URL)


def test_salida_distinta_de_cero_lanza_error(ejecutar):
    ejecutar.codigo = 1

    with pytest.raises(ErrorDescarga, match="código 1"):
        obscura(URL)


@pytest.mark.parametrize("html", ["", " \n"])
def test_pagina_vacia_lanza_error(ejecutar, html):
    ejecutar.html = html

    with pytest.raises(ErrorDescarga, match="vacía"):
        obscura(URL)


@pytest.mark.parametrize(
    "excepcion",
    [
        FileNotFoundError("obscura"),
        PermissionError("obscura"),
        subprocess.TimeoutExpired("obscura", 60),
        ValueError("embedded null byte"),
    ],
)
def test_fallo_al_ejecutar_lanza_error(ejecutar, excepcion):
    ejecutar.excepcion = excepcion

    with pytest.raises(ErrorDescarga) as error:
        obscura(URL)

    assert error.value.__cause__ is excepcion


@pytest.mark.parametrize(
    "url",
    ["", "-h", "--stealth", "file:///etc/passwd", "ftp://ejemplo.mx/a",
     "ejemplo.mx/nota", "http:nota"],
)
def test_solo_acepta_http_y_https(ejecutar, url):
    with pytest.raises(ErrorDescarga):
        obscura(url)

    assert ejecutar.llamadas == []


def test_el_esquema_no_distingue_mayusculas(ejecutar):
    assert obscura("HTTP://ejemplo.mx/nota") == HTML


def test_comprueba_antes_de_bajar_sin_leer_el_cuerpo(red, ejecutar):
    obscura(URL)

    assert red.peticiones == [
        (ROBOTS, "cotejo/0.1", 20), (URL, "cotejo/0.1", 20),
    ]
    pagina = red.respuestas[0]
    assert pagina.leidos == 0
    assert pagina.closed


# Con un error no hace falta abrir el navegador.
@pytest.mark.parametrize("codigo", [400, 401, 403, 404, 429, 500, 503])
def test_estado_de_error_no_ejecuta_obscura(red, ejecutar, codigo):
    red.errores[URL] = estado_http(URL, codigo)

    with pytest.raises(ErrorDescarga, match=str(codigo)):
        obscura(URL)

    assert ejecutar.llamadas == []


@pytest.mark.parametrize(
    "excepcion",
    [URLError("sin red"), TimeoutError(), InvalidURL("puerto"),
     ValueError("url"), RuntimeError("inesperado")],
)
def test_fallo_en_la_comprobacion_lanza_error(red, ejecutar, excepcion):
    red.errores[URL] = excepcion

    with pytest.raises(ErrorDescarga) as error:
        obscura(URL)

    assert error.value.__cause__ is excepcion
    assert ejecutar.llamadas == []


def test_url_imposible_lanza_error(ejecutar):
    with pytest.raises(ErrorDescarga):
        obscura("http://[")


def test_codifica_los_caracteres_no_ascii(red, ejecutar):
    obscura("https://ejemplo.mx/año?q=a%20b&r=é")

    codificada = "https://ejemplo.mx/a%C3%B1o?q=a%20b&r=%C3%A9"
    assert red.urls()[1] == codificada
    assert ejecutar.pedida() == codificada


def test_pausa_entre_robots_la_comprobacion_y_obscura(red, ejecutar, reloj):
    red.cuerpos[ROBOTS] = b"User-agent: *\nCrawl-delay: 7\n"

    obscura(URL)

    assert reloj.pausas == [7, 7]
    assert ejecutar.llamadas


def test_un_comodin_de_robots_se_respeta_antes_de_pedir(red, ejecutar):
    red.cuerpos[ROBOTS] = b"User-agent: *\nDisallow: /*ta$\n"

    with pytest.raises(ErrorDescarga, match="robots"):
        obscura(URL)

    assert red.urls() == [ROBOTS]


def test_una_redireccion_a_la_misma_pagina_se_sigue(red, ejecutar):
    final = "https://www.ejemplo.mx/nota/?utm_source=rss"
    red.destinos[URL] = final

    obscura(URL)

    assert red.urls() == [ROBOTS, URL, "https://www.ejemplo.mx/robots.txt"]
    assert ejecutar.pedida() == final


def test_una_redireccion_a_otra_pagina_no_ejecuta_obscura(red, ejecutar):
    red.destinos[URL] = "https://ejemplo.mx/"

    with pytest.raises(ErrorDescarga, match="otra página.*https://ejemplo.mx/"):
        obscura(URL)

    assert ejecutar.llamadas == []


def test_redireccion_a_ruta_prohibida_no_ejecuta_obscura(red, ejecutar):
    final = "https://www.ejemplo.mx/nota"
    red.destinos[URL] = final
    red.cuerpos["https://www.ejemplo.mx/robots.txt"] = (
        b"\xef\xbb\xbfUser-agent: *\nDisallow: /nota\n"
    )

    with pytest.raises(ErrorDescarga, match="robots"):
        obscura(URL)

    assert ejecutar.llamadas == []


@pytest.mark.parametrize(
    "final, misma",
    [
        ("http://ejemplo.mx/nota", True),
        ("https://www.ejemplo.mx/nota/", True),
        ("https://editorial.ejemplo.mx/nota", True),
        ("https://ejemplo.mx:443/nota#inicio", True),
        ("https://ejemplo.mx/nota?utm_medium=rss", True),
        ("https://ejemplo.mx/%6Eota", True),
        ("https://ejemplo.mx/", False),
        ("https://ejemplo.mx/nota-2", False),
        ("https://ejemplo.mx/nota?id=7", False),
        ("https://otro.mx/nota", False),
        ("https://otroejemplo.mx/nota", False),
    ],
)
def test_misma_pagina(final, misma):
    assert descargar._misma_pagina(URL, final) is misma
    assert descargar._misma_pagina(final, URL) is misma


def test_una_url_prohibida_no_se_pide(red, ejecutar):
    red.cuerpos[ROBOTS] = b"User-agent: *\nDisallow: /nota\n"

    with pytest.raises(ErrorDescarga, match="robots"):
        obscura(URL)

    assert red.urls() == [ROBOTS]
    assert ejecutar.llamadas == []


def test_redireccion_fuera_de_http_lanza_error(red, ejecutar):
    red.destinos[URL] = "ftp://ejemplo.mx/nota"

    with pytest.raises(ErrorDescarga):
        obscura(URL)

    assert ejecutar.llamadas == []


def test_reglas_propias_del_agente(red, ejecutar):
    red.cuerpos[ROBOTS] = b"User-agent: cotejo\nDisallow: /\n"

    with pytest.raises(ErrorDescarga, match="robots"):
        obscura(URL)


@pytest.mark.parametrize(
    "fallo",
    [401, 403, 429, 500, URLError("sin red"), TimeoutError(), RuntimeError()],
)
def test_robots_inaccesible_prohibe(red, ejecutar, fallo):
    if isinstance(fallo, int):
        fallo = estado_http(ROBOTS, fallo)
    red.errores[ROBOTS] = fallo

    with pytest.raises(ErrorDescarga, match="robots"):
        obscura(URL)

    assert ejecutar.llamadas == []


@pytest.mark.parametrize("codigo", [None, 403])
def test_robots_se_pide_una_vez_por_servidor(red, ejecutar, codigo):
    if codigo:
        red.errores[ROBOTS] = estado_http(ROBOTS, codigo)

    for url in (URL, "https://EJEMPLO.mx/otra"):
        try:
            obscura(url)
        except ErrorDescarga:
            assert codigo

    assert red.urls().count(ROBOTS) == 1


def test_un_fallo_pasajero_de_robots_no_queda_en_cache(red, ejecutar):
    red.errores[ROBOTS] = URLError("sin red")
    with pytest.raises(ErrorDescarga):
        obscura(URL)

    del red.errores[ROBOTS]

    assert obscura(URL) == HTML


@pytest.mark.parametrize("codigo", [403, 429])
def test_el_error_conserva_el_estado_http(red, ejecutar, codigo):
    red.errores[URL] = estado_http(URL, codigo)

    with pytest.raises(ErrorDescarga) as error:
        obscura(URL)

    assert error.value.estado == codigo


def test_un_429_en_robots_conserva_el_estado_y_no_queda_en_cache(red, ejecutar):
    red.errores[ROBOTS] = estado_http(ROBOTS, 429)
    with pytest.raises(ErrorDescarga, match="robots") as error:
        obscura(URL)

    assert error.value.estado == 429
    assert ejecutar.llamadas == []

    del red.errores[ROBOTS]
    assert obscura(URL) == HTML


def python(guion, entrada=""):
    return descargar._ejecutar([sys.executable, "-c", guion], entrada)


def test_ejecutar_devuelve_salida_codigo_y_final_de_los_avisos():
    proceso = python(
        "import sys; print(input()); print('a' * 300_000 + 'fin', file=sys.stderr);"
        "sys.exit(4)",
        "año\n",
    )

    assert (proceso.stdout, proceso.returncode) == ("año\n", 4)
    assert proceso.stderr.strip().endswith("fin")
    assert len(proceso.stderr) < 10_000


def test_ejecutar_tolera_que_no_lea_la_entrada():
    assert python("import os; os._exit(3)", "x" * 1_000_000).returncode == 3


def test_ejecutar_corta_una_salida_sin_fin(monkeypatch, tope_memoria):
    monkeypatch.setattr(descargar, "MAXIMO_SALIDA", 1_000_000)

    with pytest.raises(ValueError, match="demasiados datos"):
        python("while True: print('x' * 1000)")


def test_ejecutar_tiene_plazo(monkeypatch):
    monkeypatch.setattr(descargar, "ESPERA_SEGUNDOS", 0.3)

    with pytest.raises(subprocess.TimeoutExpired):
        python("import time; print('algo', flush=True); time.sleep(60)")


def test_ejecutar_limita_la_memoria(monkeypatch):
    monkeypatch.setattr(descargar, "MEMORIA", 200 * 1024**2)

    # input(): el límite llega antes que la entrada.
    proceso = python("input(); bytearray(400 * 1024**2)", "ya\n")

    assert "MemoryError" in proceso.stderr


def test_ejecutar_no_pasa_credenciales_ni_abre_otra_salida(monkeypatch):
    for nombre in ("COTEJO_DB", "no_proxy", "HTTPS_PROXY", "OBSCURA_ALLOW_PRIVATE_NETWORK"):
        monkeypatch.setenv(nombre, "valor")

    entorno = python("import os; print(list(os.environ))").stdout

    assert "PATH" in entorno
    assert not any(x in entorno for x in ("COTEJO", "proxy", "PROXY", "PRIVATE"))


def test_una_redireccion_interna_no_llega_a_pedirse(servir, ejecutar):
    sitio, interno = servir(), servir(publico=False)
    sitio.rutas["/robots.txt"] = lambda p: p.responder(b"")
    sitio.rutas["/nota"] = lambda p: p.responder(
        estado=302, Location=f"{interno.base}/accion"
    )

    with pytest.raises(ErrorDescarga, match="pública"):
        obscura(f"{sitio.base}/nota")

    assert interno.pedidas == []
    assert ejecutar.llamadas == []

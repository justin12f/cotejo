"""Pruebas del descargador: sin red y sin necesitar obscura instalado.

Lo que devuelve el falso es lo observado con obscura 0.3.0.
"""

import subprocess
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


class Respuesta(BytesIO):
    def __init__(self, url, cuerpo=b""):
        super().__init__(cuerpo)
        self.url = url
        self.leidos = 0

    def read(self, *args):
        datos = super().read(*args)
        self.leidos += len(datos)
        return datos

    def geturl(self):
        return self.url


@pytest.fixture(autouse=True)
def red(monkeypatch):
    """Reemplaza urlopen: ninguna prueba toca la red."""

    class Falsa:
        def __init__(self):
            self.peticiones = []
            self.respuestas = []
            self.errores = {}      # url -> excepción
            self.destinos = {}     # url -> url final tras redirecciones
            self.cuerpos = {}      # url -> bytes

        def __call__(self, peticion, timeout):
            url = peticion.full_url
            self.peticiones.append(
                (url, peticion.get_header("User-agent"), timeout)
            )
            if url in self.errores:
                raise self.errores[url]
            if url.endswith("/robots.txt") and url not in self.cuerpos:
                raise estado_http(url, 404)
            respuesta = Respuesta(
                self.destinos.get(url, url),
                self.cuerpos.get(url, b"<html>hola</html>"),
            )
            self.respuestas.append(respuesta)
            return respuesta

        def urls(self):
            return [url for url, _, _ in self.peticiones]

    falsa = Falsa()
    monkeypatch.setattr(descargar, "urlopen", falsa)
    monkeypatch.setattr(descargar, "_cache_robots", {})
    return falsa


@pytest.fixture
def ejecutar(monkeypatch):
    """Reemplaza subprocess.run y anota cada llamada."""

    class Falso:
        codigo, salida, error, excepcion = 0, HTML, "", None

        def __init__(self):
            self.llamadas = []

        def __call__(self, comando, **opciones):
            self.llamadas.append((comando, opciones))
            if self.excepcion:
                raise self.excepcion
            return subprocess.CompletedProcess(
                comando, self.codigo, self.salida, self.error
            )

    falso = Falso()
    monkeypatch.setattr(subprocess, "run", falso)
    return falso


def test_devuelve_el_html_y_respeta_robots(ejecutar):
    assert obscura(URL) == HTML

    ((comando, opciones),) = ejecutar.llamadas
    assert comando == [
        "obscura", "fetch", "--obey-robots", "--user-agent", "cotejo/0.1",
        "--dump", "html", "-q", URL,
    ]
    assert opciones["timeout"] == 60
    assert not opciones.get("shell")


def test_prohibido_por_robots_lanza_error(ejecutar):
    ejecutar.codigo, ejecutar.salida = 1, ""
    ejecutar.error = (
        f"Error: Failed to navigate to {URL}: "
        f"Network error: Blocked by robots.txt: {URL}\n"
    )

    with pytest.raises(ErrorDescarga, match="Blocked by robots.txt"):
        obscura(URL)


def test_salida_distinta_de_cero_sin_mensaje_lanza_error(ejecutar):
    ejecutar.codigo = 1

    with pytest.raises(ErrorDescarga, match="código 1"):
        obscura(URL)


@pytest.mark.parametrize("salida", ["", " \n"])
def test_salida_vacia_lanza_error(ejecutar, salida):
    ejecutar.salida = salida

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


# obscura 0.3.0 sale con 0 ante estos estados: hay que detectarlos antes.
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
    assert ejecutar.llamadas[0][0][-1] == codificada


def test_baja_la_url_final_y_revisa_sus_reglas(red, ejecutar):
    final = "https://otro.mx/nota-final"
    red.destinos[URL] = final

    obscura(URL)

    assert red.urls() == [ROBOTS, URL, "https://otro.mx/robots.txt"]
    assert ejecutar.llamadas[0][0][-1] == final
    assert "--obey-robots" in ejecutar.llamadas[0][0]


def test_redireccion_a_ruta_prohibida_no_ejecuta_obscura(red, ejecutar):
    red.destinos[URL] = "https://ejemplo.mx/privado/x"
    red.cuerpos[ROBOTS] = b"\xef\xbb\xbfUser-agent: *\nDisallow: /privado\n"

    with pytest.raises(ErrorDescarga, match="robots"):
        obscura(URL)

    assert ejecutar.llamadas == []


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


def test_robots_ilegible_para_el_analizador_prohibe(red, ejecutar, monkeypatch):
    def fallar(self, lineas):
        raise ValueError("roto")

    monkeypatch.setattr(descargar.RobotFileParser, "parse", fallar)
    red.cuerpos[ROBOTS] = b"x"

    with pytest.raises(ErrorDescarga):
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

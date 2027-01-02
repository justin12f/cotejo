"""Pruebas de robots.txt y del ritmo de peticiones. Sin red."""

from contextlib import suppress
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from cotejo import cortesia
from cotejo.aislar import aislar
from cotejo.cortesia import (
    ErrorDescarga, Reglas, SitioOmitido, abrir, exigir_permiso, turno,
)

URL = "https://ejemplo.mx/nota"
ROBOTS = "https://ejemplo.mx/robots.txt"


def reglas(texto):
    return Reglas(texto)


@pytest.mark.parametrize(
    "texto, ruta, permitida",
    [
        ("", "/nota", True),
        ("User-agent: *\nDisallow:", "/nota", True),
        ("User-agent: *\nDisallow: /", "/nota", False),
        ("User-agent: *\nDisallow: /privado", "/privado/x", False),
        ("User-agent: *\nDisallow: /privado", "/otra", True),
        ("User-agent: otro\nDisallow: /", "/nota", True),
        # El grupo propio sustituye al general.
        ("User-agent: *\nDisallow: /\nUser-agent: cotejo\nDisallow: /x", "/nota", True),
        ("User-agent: Cotejo/0.1\nDisallow: /", "/nota", False),
        ("User-agent: otro\nUser-agent: cotejo\nDisallow: /", "/nota", False),
        # Dos grupos para el mismo agente se suman.
        ("User-agent: *\nDisallow: /a\n\nUser-agent: *\nDisallow: /b", "/b", False),
        ("User-agent: *\nUser-agent: cotejo\nDisallow: /a", "/a", False),
        ("User-agent: cotejo\nUser-agent: cotejo\nDisallow: /a", "/a", False),
        # Comodines, que robotparser no entiende.
        ("User-agent: *\nDisallow: /*.pdf$", "/a/b.pdf", False),
        ("User-agent: *\nDisallow: /*.pdf$", "/a/b.pdf?x=1", True),
        ("User-agent: *\nDisallow: /*?print", "/nota?print=1", False),
        ("User-agent: *\nDisallow: */feed", "/mx/feed/", False),
        ("User-agent: *\nDisallow: /a*b*b$", "/ab", True),
        # Gana la regla más larga; en empate, Allow.
        ("User-agent: *\nDisallow: /wp\nAllow: /wp/nota", "/wp/nota", True),
        ("User-agent: *\nAllow: /\nDisallow: /nota", "/nota", False),
        ("User-agent: *\nDisallow: /nota\nAllow: /nota", "/nota", True),
        # Distintas formas de escribir la misma ruta.
        ("User-agent: *\nDisallow: /año", "/a%c3%b1o", False),
        ("User-agent: *\nDisallow: /%7Eana", "/~ana", False),
        ("User-agent: * # todos\nDisallow: /x # no\n", "/x", False),
    ],
)
def test_reglas(texto, ruta, permitida):
    assert reglas(texto).permite("https://ejemplo.mx" + ruta) is permitida


@pytest.mark.parametrize(
    "texto, pausa",
    [
        ("", 0),
        ("User-agent: *\nCrawl-delay: 10", 10),
        ("User-agent: *\nCrawl-delay: 1.5", 1.5),
        ("User-agent: *\nCrawl-delay: 10\nUser-agent: cotejo\nCrawl-delay: 4", 4),
        ("User-agent: otro\nCrawl-delay: 10", 0),
        ("User-agent: *\nCrawl-delay: mucho", 0),
        ("User-agent: *\nCrawl-delay: inf", 0),
        ("User-agent: *\nCrawl-delay: -3", 0),
    ],
)
def test_crawl_delay(texto, pausa):
    assert reglas(texto).pausa == pausa


def test_dos_segundos_entre_peticiones_al_mismo_sitio(red, reloj):
    for url in (URL, "https://EJEMPLO.mx/otra", "https://otro.mx/x"):
        with abrir(url):
            pass

    assert reloj.pausas == [2]
    assert red.agentes == {"cotejo/0.1"}


def test_la_pausa_cuenta_desde_que_termina_la_peticion_anterior(reloj):
    with turno(URL):
        reloj.ahora += 30
    reloj.ahora += 0.5
    with turno(URL):
        pass

    assert reloj.pausas == [1.5]


def test_una_peticion_fallida_tambien_cuenta(red, reloj):
    red.errores[URL] = URLError("sin red")
    for _ in range(2):
        with suppress(URLError), abrir(URL):
            pass

    assert reloj.pausas == [2]


@pytest.mark.parametrize("declarada, pausa", [("10", 10), ("1", 2)])
def test_se_respeta_crawl_delay_si_pide_mas(red, reloj, declarada, pausa):
    red.cuerpos[ROBOTS] = f"User-agent: *\nCrawl-delay: {declarada}".encode()
    exigir_permiso(URL)

    with abrir(URL):
        pass

    assert red.urls() == [ROBOTS, URL]
    assert reloj.pausas == [pausa]


def test_tras_redirigir_tambien_cuenta_el_sitio_final(red, reloj):
    red.destinos[URL] = "https://www.ejemplo.mx/nota"
    with abrir(URL):
        pass
    with turno("https://www.ejemplo.mx/nota"):
        pass

    assert reloj.pausas == [2]


@pytest.mark.parametrize(
    "fallo", [401, 403, 500, URLError("sin red"), TimeoutError(), RuntimeError()]
)
def test_robots_inaccesible_prohibe(red, fallo):
    if isinstance(fallo, int):
        fallo = HTTPError(ROBOTS, fallo, "error", Message(), BytesIO(b""))
    red.errores[ROBOTS] = fallo

    with pytest.raises(ErrorDescarga, match="robots"):
        exigir_permiso(URL)


def test_robots_se_pide_una_vez_por_servidor(red):
    for _ in range(2):
        exigir_permiso(URL)

    assert red.urls() == [ROBOTS]


def _permite(mitad):
    texto = "user-agent:cotejo\n" * mitad + "disallow:/x\n" * mitad
    return Reglas(texto).permite(URL)


def test_un_robots_repetitivo_no_agota_la_memoria():
    # 300 KB. En otro proceso y con tope: si falla, no se lleva la máquina.
    assert aislar(_permite, 10_000, plazo=20, memoria=300 * 1024**2) is True


def test_con_demasiadas_reglas_no_se_pide_nada():
    texto = "User-agent: *\n" + "Allow: /\n" * (cortesia.MAXIMO_REGLAS + 1)

    assert not reglas(texto).permite(URL)
    # Las de otros agentes no cuentan.
    assert reglas(texto.replace("*", "otro", 1)).permite(URL)


@pytest.mark.parametrize("declarada", ["60.5", "999999999"])
def test_un_sitio_que_pide_demasiada_pausa_se_omite(red, reloj, declarada):
    red.cuerpos[ROBOTS] = f"User-agent: *\nCrawl-delay: {declarada}".encode()

    for _ in range(2):
        with pytest.raises(SitioOmitido, match="esperar"):
            exigir_permiso(URL)

    assert red.urls() == [ROBOTS]
    assert reloj.pausas == []


def test_la_pausa_maxima_se_respeta(red, reloj):
    red.cuerpos[ROBOTS] = b"User-agent: *\nCrawl-delay: 60"
    exigir_permiso(URL)
    with abrir(URL):
        pass

    assert reloj.pausas == [60]


def test_nunca_se_duerme_mas_del_maximo(red, reloj):
    """Un destino de redirección se conoce cuando ya se le pidió algo."""
    red.cuerpos[ROBOTS] = b"User-agent: *\nCrawl-delay: 999999999"
    with pytest.raises(SitioOmitido):
        exigir_permiso(URL)
    with turno(URL):
        pass

    assert reloj.pausas == [60]

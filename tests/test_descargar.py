"""Pruebas del descargador: sin red y sin necesitar obscura instalado.

Lo que devuelve el falso es lo observado con obscura 0.3.0.
"""

import subprocess

import pytest

from cotejo.descargar import ErrorDescarga, obscura

URL = "https://ejemplo.mx/nota"
HTML = "<!DOCTYPE html>\n<html><head></head><body><p>hola</p></body></html>\n"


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
        "obscura", "fetch", "--obey-robots", "--dump", "html", "-q", URL,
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


def test_un_403_no_se_distingue_de_una_pagina_normal(ejecutar):
    # Limitación de obscura 0.3.0: ante un 403 (igual 401, 404, 429 o 500)
    # sale con 0, entrega el HTML de error y no informa el estado.
    ejecutar.salida = "<!DOCTYPE html>\n<html><body>error 403</body></html>\n"

    assert obscura(URL) == ejecutar.salida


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

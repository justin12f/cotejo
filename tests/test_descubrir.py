import io
from email.message import Message
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from cotejo import descubrir as modulo
from cotejo.descubrir import ErrorFuente, descubrir, normalizar
from cotejo.modelos import Fuente

DATOS = Path(__file__).resolve().parent / "datos"
FUENTE = Fuente("Ejemplo", "https://medio.example/feed")


def servir(monkeypatch, archivo):
    """Sustituye la descarga por el contenido de un archivo de muestra."""
    contenido = (DATOS / archivo).read_bytes()
    monkeypatch.setattr(modulo, "_bajar", lambda url: contenido)


@pytest.mark.parametrize(
    "url, esperada",
    [
        (
            "https://a.example/n?utm_source=x&utm_campaign=y",
            "https://a.example/n",
        ),
        ("https://a.example/n?fbclid=1&gclid=2", "https://a.example/n"),
        ("https://a.example/n#seccion", "https://a.example/n"),
        ("HTTPS://A.Example/Ruta/Nota", "https://a.example/Ruta/Nota"),
        (
            "https://a.example/n?id=7&utm_medium=rss&q=a%20b+c&vacio=",
            "https://a.example/n?id=7&q=a%20b+c&vacio=",
        ),
    ],
)
def test_normalizar(url, esperada):
    assert normalizar(url) == esperada


def test_descubrir_normaliza_sin_repetir_y_en_orden(monkeypatch):
    servir(monkeypatch, "rss_ejemplo.xml")

    assert descubrir(FUENTE) == [
        "https://medio.example/notas/segunda",
        "https://medio.example/notas/Primera?id=7",
    ]


def test_descubrir_acepta_rss_levemente_mal_formado(monkeypatch):
    servir(monkeypatch, "rss_defectuoso.xml")

    assert descubrir(FUENTE) == ["https://medio.example/notas/agua"]


@pytest.mark.parametrize("archivo", ["rss_roto.xml", "rss_vacio.xml"])
def test_rss_roto_o_vacio_lanza_error_fuente(monkeypatch, archivo):
    servir(monkeypatch, archivo)

    with pytest.raises(ErrorFuente, match="Ejemplo"):
        descubrir(FUENTE)


ROBOTS = "https://medio.example/robots.txt"


def servir_en_red(red):
    red.cuerpos[FUENTE.rss] = (DATOS / "rss_ejemplo.xml").read_bytes()


def test_consulta_robots_y_espera_antes_de_pedir_el_rss(red, reloj):
    servir_en_red(red)

    assert len(descubrir(FUENTE)) == 2

    assert red.peticiones == [
        (ROBOTS, "cotejo/0.1", 20), (FUENTE.rss, "cotejo/0.1", 20),
    ]
    assert reloj.pausas == [2]


def test_un_rss_prohibido_por_robots_no_se_pide(red):
    servir_en_red(red)
    red.cuerpos[ROBOTS] = b"User-agent: *\nDisallow: /feed\n"

    with pytest.raises(ErrorFuente, match="Ejemplo.*robots.txt no permite"):
        descubrir(FUENTE)

    assert red.urls() == [ROBOTS]


def test_un_rss_que_redirige_a_una_ruta_prohibida_se_descarta(red):
    servir_en_red(red)
    red.destinos[FUENTE.rss] = "https://medio.example/privado"
    red.cuerpos[ROBOTS] = b"User-agent: *\nDisallow: /privado\n"

    with pytest.raises(ErrorFuente, match="robots.txt no permite"):
        descubrir(FUENTE)


@pytest.mark.parametrize("url", [ROBOTS, FUENTE.rss])
def test_un_429_conserva_el_estado(red, url):
    red.errores[url] = HTTPError(url, 429, "demasiadas", Message(), io.BytesIO())

    with pytest.raises(ErrorFuente) as error:
        descubrir(FUENTE)

    assert error.value.estado == 429


@pytest.mark.parametrize(
    "error",
    [
        URLError("sin red"),
        HTTPError(FUENTE.rss, 500, "error interno", Message(), io.BytesIO()),
        TimeoutError("tardó demasiado"),
        IncompleteRead(b""),
    ],
)
def test_fallo_de_descarga_lanza_error_fuente(red, error):
    red.errores[FUENTE.rss] = error

    with pytest.raises(ErrorFuente, match="Ejemplo"):
        descubrir(FUENTE)


def test_error_del_lector_de_rss_lanza_error_fuente(monkeypatch):
    servir(monkeypatch, "rss_entidad_invalida.xml")

    with pytest.raises(ErrorFuente, match="Ejemplo: RSS ilegible"):
        descubrir(FUENTE)

"""Descubrimiento de notas a partir del RSS de cada fuente."""

import unicodedata
from http.client import HTTPException
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit

import feedparser

from cotejo.aislar import aislar
from cotejo.cortesia import ErrorDescarga, abrir, exigir_permiso
from cotejo.modelos import Fuente

RASTREO = ("fbclid", "gclid")
MAXIMO_RSS = 5_000_000  # bytes
MAXIMO_ENLACES = 500  # por RSS: los primeros
MAXIMO_URL = 2048  # caracteres; más no caben en el índice de Postgres
PLAZO_LECTOR = 30  # segundos para interpretar el RSS
MEMORIA_LECTOR = 512 * 1024**2  # bytes


class ErrorFuente(Exception):
    """El RSS de una fuente no se pudo bajar o no trae notas.

    `estado`: el HTTP, si el sitio respondió con un error.
    """

    def __init__(self, mensaje: str, estado: int | None = None):
        super().__init__(mensaje)
        self.estado = estado


def normalizar(url: str) -> str:
    """Quita rastreo y fragmento; pone esquema y servidor en minúsculas."""
    partes = urlsplit(url)
    usuario, arroba, servidor = partes.netloc.rpartition("@")
    # Los parámetros se filtran sin decodificarlos, para no alterar los demás.
    consulta = "&".join(
        parametro
        for parametro in partes.query.split("&")
        if not _es_rastreo(parametro.partition("=")[0])
    )
    return urlunsplit((
        partes.scheme.lower(),
        usuario + arroba + servidor.lower(),
        partes.path,
        consulta,
        "",
    ))


def _es_rastreo(nombre: str) -> bool:
    return nombre.startswith("utm_") or nombre in RASTREO


def _bajar(url: str) -> bytes:
    exigir_permiso(url)
    with abrir(url) as respuesta:
        contenido = respuesta.read(MAXIMO_RSS + 1)
        final = respuesta.geturl()
    exigir_permiso(final)
    if len(contenido) > MAXIMO_RSS:
        raise ValueError(f"pasa de {MAXIMO_RSS} bytes")
    return contenido


def _archivable(enlace: str) -> bool:
    """Sin caracteres que una base no pueda guardar ni una URL deba llevar."""
    return (
        enlace.startswith(("http://", "https://"))
        and len(enlace) <= MAXIMO_URL
        and not any(unicodedata.category(letra) in ("Cc", "Cs") for letra in enlace)
    )


def _leer(contenido: bytes) -> tuple[list[str], str]:
    """Enlaces del RSS y, si no hay, el motivo."""
    # Como flujo: feedparser puede tomar unos bytes sueltos por URL o archivo.
    canal = feedparser.parse(BytesIO(contenido))

    # dict conserva el orden de llegada y descarta repetidos.
    enlaces = {}
    for entrada in canal.entries:
        try:
            enlace = normalizar(entrada.get("link", ""))
        except ValueError:  # URL imposible de leer: se omite solo esa nota
            continue
        if _archivable(enlace):
            enlaces[enlace] = None
            if len(enlaces) == MAXIMO_ENLACES:
                break
    return list(enlaces), str(canal.get("bozo_exception", "sin notas"))


def descubrir(fuente: Fuente) -> list[str]:
    """Enlaces de las notas del RSS, normalizados, sin repetir y en orden."""
    try:
        contenido = _bajar(fuente.rss)
    except ErrorDescarga as error:  # robots.txt
        raise ErrorFuente(f"{fuente.nombre}: {error}", error.estado) from error
    except (OSError, HTTPException, ValueError) as error:
        estado = None
        if isinstance(error, HTTPError):
            estado = error.code
            error.close()
        raise ErrorFuente(
            f"{fuente.nombre}: no se pudo bajar el RSS: {error}", estado
        ) from error

    try:
        enlaces, motivo = aislar(
            _leer, contenido, plazo=PLAZO_LECTOR, memoria=MEMORIA_LECTOR
        )
    except Exception as error:  # entradas hostiles hacen fallar a feedparser
        raise ErrorFuente(f"{fuente.nombre}: RSS ilegible: {error}") from error

    if not enlaces:
        raise ErrorFuente(f"{fuente.nombre}: RSS sin enlaces ({motivo})")
    return enlaces

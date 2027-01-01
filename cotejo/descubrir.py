"""Descubrimiento de notas a partir del RSS de cada fuente."""

from http.client import HTTPException
from io import BytesIO
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

import feedparser

from cotejo.modelos import Fuente

AGENTE = "cotejo/0.1"
ESPERA_SEGUNDOS = 20
RASTREO = ("fbclid", "gclid")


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
    peticion = Request(url, headers={"User-Agent": AGENTE})
    with urlopen(peticion, timeout=ESPERA_SEGUNDOS) as respuesta:
        return respuesta.read()


def descubrir(fuente: Fuente) -> list[str]:
    """Enlaces de las notas del RSS, normalizados, sin repetir y en orden."""
    try:
        contenido = _bajar(fuente.rss)
    except (OSError, HTTPException, ValueError) as error:
        raise ErrorFuente(
            f"{fuente.nombre}: no se pudo bajar el RSS: {error}",
            getattr(error, "code", None),  # solo HTTPError lo tiene
        ) from error

    # Como flujo: feedparser puede tomar unos bytes sueltos por URL o archivo.
    try:
        canal = feedparser.parse(BytesIO(contenido))
    except Exception as error:  # entradas hostiles hacen fallar a feedparser
        raise ErrorFuente(f"{fuente.nombre}: RSS ilegible: {error}") from error

    # dict conserva el orden de llegada y descarta repetidos.
    enlaces = {}
    for entrada in canal.entries:
        try:
            enlace = normalizar(entrada.get("link", ""))
        except ValueError:  # URL imposible de leer: se omite solo esa nota
            continue
        if enlace.startswith(("http://", "https://")):
            enlaces[enlace] = None

    if not enlaces:
        motivo = canal.get("bozo_exception", "sin notas")
        raise ErrorFuente(f"{fuente.nombre}: RSS sin enlaces ({motivo})")
    return list(enlaces)

"""Trato con los sitios: identificarse, respetar robots.txt y no ir deprisa.

Toda petición de Cotejo a un medio pasa por aquí, también las del navegador.
"""

import math
import re
import string
import time
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request

from cotejo.red import urlopen

NOMBRE = "cotejo"
AGENTE = f"{NOMBRE}/0.1"
PAUSA_SEGUNDOS = 2
ESPERA_SEGUNDOS = 20
TAMANO_ROBOTS = 500 * 1024
MAXIMO_REGLAS = 20_000
# A un sitio que pida más no se le visita: se respeta sin detener la ronda.
MAXIMO_CRAWL_DELAY = 60


class ErrorDescarga(Exception):
    """La página no se pudo bajar. `estado`: el HTTP, si el sitio respondió."""

    def __init__(self, mensaje: str, estado: int | None = None):
        super().__init__(mensaje)
        self.estado = estado


class SitioOmitido(ErrorDescarga):
    """El sitio pide una pausa mayor que la máxima: no se le visita."""


def _uniforme(ruta: str) -> str:
    """Una sola forma de escribir cada ruta: `%7e` y `~`, `ñ` y `%C3%B1`."""
    def decodificar(codigo: re.Match) -> str:
        letra = chr(int(codigo[1], 16))
        libre = letra.isascii() and (letra.isalnum() or letra in "-._~")
        return letra if libre else codigo[0].upper()

    return re.sub("%([0-9a-fA-F]{2})", decodificar, quote(ruta, safe=string.punctuation))


def _coincide(patron: str, ruta: str) -> bool:
    """`*` es cualquier texto y un `$` final ancla; sin él basta el comienzo."""
    anclado = patron.endswith("$")
    primero, *resto = patron.removesuffix("$").split("*")
    if not ruta.startswith(primero):
        return False
    if anclado and not resto:
        return ruta == primero
    desde = len(primero)
    ultimo = resto.pop() if anclado else ""
    # Trozo a trozo y sin expresiones regulares: un patrón hostil no se atasca.
    for trozo in resto:
        lugar = ruta.find(trozo, desde)
        if lugar < 0:
            return False
        desde = lugar + len(trozo)
    return ruta.endswith(ultimo) and len(ruta) - len(ultimo) >= desde


class Reglas:
    """Lo que un robots.txt pide a cotejo, según el RFC 9309.

    No se usa `urllib.robotparser` porque no entiende los comodines.
    `pausa`: los segundos de `Crawl-delay`, o 0 si no lo pide.
    Con más de MAXIMO_REGLAS no se puede saber qué pide: se toma por prohibido.
    """

    def __init__(self, texto: str):
        # Reglas (permite, patrón) y pausas de los dos agentes que importan.
        grupos: dict[str, tuple[list[tuple[bool, str]], list[float]]] = {}
        agentes: set[str] = set()
        cuantas = 0
        cabecera = False  # la línea anterior era un User-agent
        for linea in texto.splitlines():
            campo, dos_puntos, valor = linea.partition("#")[0].partition(":")
            campo, valor = campo.strip().lower(), valor.strip()
            if not dos_puntos:
                continue
            if campo == "user-agent":
                if not cabecera:
                    agentes = set()
                cabecera = True
                agente = valor.partition("/")[0].strip().lower()
                if agente in (NOMBRE, "*"):
                    agentes.add(agente)
                    grupos.setdefault(agente, ([], []))
            elif campo in ("allow", "disallow"):
                cabecera = False
                if valor and agentes:  # «Disallow:» vacío no prohíbe nada
                    cuantas += 1
                    if cuantas > MAXIMO_REGLAS:
                        self._reglas, self.pausa = [(False, "")], 0
                        return
                    regla = (campo == "allow", _uniforme(valor))
                    for agente in agentes:
                        grupos[agente][0].append(regla)
            elif campo == "crawl-delay":
                cabecera = False
                try:
                    segundos = float(valor)
                except ValueError:
                    continue
                if math.isfinite(segundos) and segundos > 0:
                    for agente in agentes:
                        grupos[agente][1].append(segundos)

        self._reglas, pausas = grupos.get(NOMBRE) or grupos.get("*") or ([], [])
        self.pausa = max(pausas, default=0)

    def permite(self, url: str) -> bool:
        partes = urlsplit(url)
        ruta = _uniforme(partes.path or "/")
        if partes.query:
            ruta += "?" + _uniforme(partes.query)
        # Gana el patrón más largo y, en empate, Allow.
        aplicables = [
            (len(patron), permite)
            for permite, patron in self._reglas
            if _coincide(patron, ruta)
        ]
        return max(aplicables, default=(0, True))[1]


# Durante la vida del proceso. Reglas por servidor; None: todo prohibido.
_cache_robots: dict[tuple[str, str], Reglas | None] = {}
# Cuándo terminó la última petición a cada sitio.
_ultimas: dict[str, float] = {}


def _servidor(url: str) -> tuple[str, str]:
    partes = urlsplit(url)
    return partes.scheme.lower(), partes.netloc.lower()


@contextmanager
def turno(url: str) -> Iterator[None]:
    """Espera lo debido desde la última petición a ese sitio y anota esta."""
    clave = _servidor(url)
    sitio = clave[1]
    if sitio in _ultimas:
        reglas = _cache_robots.get(clave)
        pausa = max(PAUSA_SEGUNDOS, min(reglas.pausa, MAXIMO_CRAWL_DELAY) if reglas else 0)
        falta = _ultimas[sitio] + pausa - time.monotonic()
        if falta > 0:
            time.sleep(falta)
    try:
        yield
    finally:
        _ultimas[sitio] = time.monotonic()


@contextmanager
def abrir(url: str) -> Iterator:
    """Respuesta de `url`, pedida a su turno y a nombre de cotejo."""
    peticion = Request(url, headers={"User-Agent": AGENTE})
    with turno(url), urlopen(peticion, timeout=ESPERA_SEGUNDOS) as respuesta:
        try:
            yield respuesta
        finally:
            # Una redirección también le pidió algo al sitio de destino.
            _ultimas[_servidor(respuesta.geturl())[1]] = time.monotonic()


def _robots(url: str) -> Reglas | None:
    """Reglas del servidor de `url`, o None si no se puede entrar."""
    clave = _servidor(url)
    if clave in _cache_robots:
        return _cache_robots[clave]

    try:
        with abrir(f"{clave[0]}://{clave[1]}/robots.txt") as respuesta:
            texto = respuesta.read(TAMANO_ROBOTS).decode("utf-8-sig", "replace")
        reglas = Reglas(texto)
    except HTTPError as error:
        error.close()
        if error.code == 404:
            reglas = Reglas("")  # sin robots.txt todo está permitido
        elif error.code in (401, 403):
            reglas = None
        elif error.code == 429:  # quien llama debe dejar de pedir; sin caché
            raise ErrorDescarga(
                f"{url}: robots.txt respondió 429", error.code
            ) from error
        else:
            return None  # puede ser pasajero: no se guarda
    except Exception:
        return None

    _cache_robots[clave] = reglas
    return reglas


def exigir_permiso(url: str) -> None:
    """Lanza ErrorDescarga si robots.txt no permite pedir `url`."""
    reglas = _robots(url)
    if reglas is None:
        raise ErrorDescarga(f"{url}: sin acceso a robots.txt, no se pide nada")
    if reglas.pausa > MAXIMO_CRAWL_DELAY:
        raise SitioOmitido(
            f"{url}: robots.txt pide esperar {reglas.pausa:g} s entre peticiones y el"
            f" máximo es {MAXIMO_CRAWL_DELAY}: no se visita"
        )
    if not reglas.permite(url):
        raise ErrorDescarga(f"{url}: robots.txt no permite bajarla")

"""Descarga de páginas con obscura, respetando robots.txt."""

import string
import subprocess
from collections.abc import Callable
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser

from cotejo.descubrir import AGENTE

ESPERA_SEGUNDOS = 60
ESPERA_PREVIA_SEGUNDOS = 20
TAMANO_ROBOTS = 500 * 1024

# Recibe una URL y devuelve el HTML de la página.
Descargador = Callable[[str], str]


class ErrorDescarga(Exception):
    """La página no se pudo bajar. `estado`: el HTTP, si el sitio respondió."""

    def __init__(self, mensaje: str, estado: int | None = None):
        super().__init__(mensaje)
        self.estado = estado


# Reglas por servidor durante la vida del proceso; None: todo prohibido.
_cache_robots: dict[tuple[str, str], RobotFileParser | None] = {}


def _abrir(url: str):
    peticion = Request(url, headers={"User-Agent": AGENTE})
    return urlopen(peticion, timeout=ESPERA_PREVIA_SEGUNDOS)


def _es_web(url: str) -> bool:
    return url.lower().startswith(("http://", "https://"))


def _robots(url: str) -> RobotFileParser | None:
    """Reglas del servidor de `url`, o None si no se puede entrar."""
    partes = urlsplit(url)
    clave = (partes.scheme.lower(), partes.netloc.lower())
    if clave in _cache_robots:
        return _cache_robots[clave]

    reglas = RobotFileParser()
    try:
        with _abrir(f"{clave[0]}://{clave[1]}/robots.txt") as respuesta:
            texto = respuesta.read(TAMANO_ROBOTS).decode("utf-8-sig", "replace")
        reglas.parse(texto.splitlines())
    except HTTPError as error:
        error.close()
        if error.code == 404:
            reglas.parse([])  # sin robots.txt todo está permitido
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


def _exigir_permiso(url: str) -> None:
    reglas = _robots(url)
    if reglas is None or not reglas.can_fetch(AGENTE, url):
        raise ErrorDescarga(f"{url}: robots.txt no permite bajarla")


def _comprobar(url: str) -> str:
    """URL final de la página, si responde bien y robots.txt la permite.

    obscura no informa el estado HTTP ni revisa robots.txt tras redirigir.
    """
    try:
        # Solo se codifica lo que no es ASCII, como las tildes de una ruta.
        codificada = quote(url, safe=string.punctuation)
        _exigir_permiso(codificada)  # antes de pedir la página
        with _abrir(codificada) as respuesta:
            final = respuesta.geturl()
        if not _es_web(final):
            raise ErrorDescarga(f"{url}: redirige fuera de http: {final!r}")
        _exigir_permiso(final)
    except ErrorDescarga:
        raise
    except Exception as error:
        estado = None
        if isinstance(error, HTTPError):
            estado = error.code
            error.close()
        raise ErrorDescarga(
            f"{url}: no se pudo comprobar: {error}", estado
        ) from error
    return final


def obscura(url: str) -> str:
    """HTML de la página según `obscura fetch`.

    No se disfraza ni usa proxies: si el sitio bloquea, se respeta.
    Antes revisa robots.txt, pide la página con urllib para descartar errores
    HTTP y vuelve a revisarlo en la URL final, que es la que recibe obscura.
    """
    # También impide que una URL se tome como opción del comando.
    if not _es_web(url):
        raise ErrorDescarga(f"{url!r}: solo se admiten URL http y https")
    url = _comprobar(url)

    comando = [
        "obscura", "fetch", "--obey-robots", "--user-agent", AGENTE,
        "--dump", "html", "-q", url,
    ]
    try:
        proceso = subprocess.run(
            comando,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=ESPERA_SEGUNDOS,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise ErrorDescarga(f"{url}: no se pudo bajar: {error}") from error

    if proceso.returncode != 0:
        motivo = proceso.stderr.strip() or f"código {proceso.returncode}"
        raise ErrorDescarga(f"{url}: obscura falló: {motivo}")
    if not proceso.stdout.strip():
        raise ErrorDescarga(f"{url}: respuesta vacía")
    return proceso.stdout

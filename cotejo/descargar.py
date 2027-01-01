"""Descarga de páginas con obscura, respetando robots.txt."""

import string
import subprocess
from collections.abc import Callable
from urllib.error import HTTPError
from urllib.parse import quote

from cotejo.cortesia import AGENTE, ErrorDescarga, abrir, exigir_permiso, turno

ESPERA_SEGUNDOS = 60

# Recibe una URL y devuelve el HTML de la página.
Descargador = Callable[[str], str]


def _es_web(url: str) -> bool:
    return url.lower().startswith(("http://", "https://"))


def _comprobar(url: str) -> str:
    """URL final de la página, si responde bien y robots.txt la permite.

    obscura no informa el estado HTTP ni revisa robots.txt tras redirigir.
    """
    try:
        # Solo se codifica lo que no es ASCII, como las tildes de una ruta.
        codificada = quote(url, safe=string.punctuation)
        exigir_permiso(codificada)  # antes de pedir la página
        with abrir(codificada) as respuesta:
            final = respuesta.geturl()
        if not _es_web(final):
            raise ErrorDescarga(f"{url}: redirige fuera de http: {final!r}")
        exigir_permiso(final)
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
        with turno(url):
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

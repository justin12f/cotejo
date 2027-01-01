"""Descarga de páginas con obscura, respetando robots.txt."""

import subprocess
from collections.abc import Callable

ESPERA_SEGUNDOS = 60

# Recibe una URL y devuelve el HTML de la página.
Descargador = Callable[[str], str]


class ErrorDescarga(Exception):
    """La página no se pudo bajar."""


def obscura(url: str) -> str:
    """HTML de la página según `obscura fetch`.

    No se disfraza ni usa proxies: si el sitio bloquea, se respeta.
    Limitaciones de obscura 0.3.0: no informa el estado HTTP (un 403 o un 404
    llegan como una página normal) y solo consulta robots.txt para la URL
    pedida, no para el destino de una redirección.
    """
    # También impide que una URL se tome como opción del comando.
    if not url.lower().startswith(("http://", "https://")):
        raise ErrorDescarga(f"{url!r}: solo se admiten URL http y https")

    comando = [
        "obscura", "fetch", "--obey-robots", "--dump", "html", "-q", url,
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

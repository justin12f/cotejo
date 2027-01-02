"""Direcciones que no se vuelven a capturar.

De cada una se guarda un hash, no la dirección: suele excluirse justo lo que
alguien pidió retirar.
"""

import hashlib
from urllib.parse import unquote, urlsplit

from cotejo.descubrir import normalizar

PUERTOS = {"http": 80, "https": 443}


def _canonica(url: str) -> str:
    """La misma para las formas habituales de escribir una dirección.

    No distingue esquema, `www.`, puerto por omisión, `/` final, codificación,
    rastreo ni fragmento. Otro subdominio (`m.`) sí es otra dirección.
    """
    partes = urlsplit(normalizar(url))
    servidor = (partes.hostname or "").rstrip(".").removeprefix("www.")
    if partes.port not in (None, PUERTOS.get(partes.scheme)):
        servidor += f":{partes.port}"
    return "\n".join((servidor, unquote(partes.path).rstrip("/"), unquote(partes.query)))


def clave(url: str) -> str:
    """Hash de la dirección, en hexadecimal."""
    try:
        canonica = _canonica(url)
    except ValueError:  # no se puede interpretar: vale tal cual
        canonica = url
    return hashlib.sha256(canonica.encode("utf-8", "surrogatepass")).hexdigest()

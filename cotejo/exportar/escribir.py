"""Escritura atómica: el archivo aparece entero o no aparece."""

import os
import tempfile
from pathlib import Path


def _permisos() -> int:
    mascara = os.umask(0)
    os.umask(mascara)
    return 0o666 & ~mascara


def escribir(ruta: str | Path, contenido: str, sobrescribir: bool = False) -> None:
    """Escribe en un temporal al lado y lo pone en su sitio.

    Sin `sobrescribir`, lanza `FileExistsError` si ya hay algo en `ruta`.
    """
    ruta = Path(ruta)
    datos = contenido.encode("utf-8")
    descriptor, temporal = tempfile.mkstemp(
        dir=ruta.parent, prefix=f".{ruta.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "wb") as archivo:
            os.fchmod(archivo.fileno(), _permisos())  # mkstemp lo deja en 0600
            archivo.write(datos)
            archivo.flush()
            os.fsync(archivo.fileno())
        if sobrescribir:
            os.replace(temporal, ruta)
            return
        try:
            os.link(temporal, ruta)  # falla si existe, sin carrera posible
        except FileExistsError:
            raise
        except OSError:  # sistema de archivos sin enlaces duros
            with open(ruta, "xb"):  # reserva el nombre
                pass
            os.replace(temporal, ruta)
    finally:
        Path(temporal).unlink(missing_ok=True)

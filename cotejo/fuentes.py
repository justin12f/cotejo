"""Lectura de la lista de fuentes."""

import tomllib
from pathlib import Path

from cotejo.modelos import Fuente


def leer_fuentes(ruta: str | Path) -> list[Fuente]:
    """Lee las tablas [[fuente]] de un archivo TOML."""
    with open(ruta, "rb") as archivo:
        datos = tomllib.load(archivo)
    return [Fuente(**fuente) for fuente in datos["fuente"]]

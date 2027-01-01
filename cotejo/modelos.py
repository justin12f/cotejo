"""Tipos de datos compartidos."""

from dataclasses import dataclass
from datetime import datetime


@dataclass
class Fuente:
    """Medio que se captura por su RSS."""

    nombre: str
    rss: str
    descargador: str = "obscura"


@dataclass
class Nota:
    """Nota ya descargada y limpia."""

    url: str
    fuente: str
    titulo: str
    texto: str
    autor: str | None
    fecha_declarada: datetime | None
    visto_en: datetime  # con zona horaria (UTC)
    hash: str

"""Tipos de datos compartidos."""

from dataclasses import dataclass
from datetime import date, datetime


@dataclass
class Fuente:
    """Medio que se captura por su RSS."""

    nombre: str
    rss: str
    descargador: str = "obscura"
    archivo: str | None = None  # sitemap con lo antiguo; ver `cotejo.historico`
    archivo_incluye: str | None = None  # expresión: qué mapas del índice seguir
    archivo_servidor: str | None = None  # el público, si el sitemap da otro


@dataclass
class Nota:
    """Nota ya descargada y limpia."""

    url: str
    fuente: str
    titulo: str
    texto: str
    autor: str | None
    fecha_declarada: datetime | date | None  # date: el medio no dio la hora
    visto_en: datetime  # con zona horaria (UTC)
    hash: str


def leer_fecha_declarada(texto: str | None) -> datetime | date | None:
    """Inversa de `isoformat`: sin hora vuelve como `date`."""
    if not texto:
        return None
    return (datetime if "T" in texto else date).fromisoformat(texto)

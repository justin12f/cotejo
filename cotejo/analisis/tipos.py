"""Lo que el análisis guarda y lee del almacén."""

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Edicion:
    """Una versión que sustituyó a otra de la misma dirección."""

    id: int
    anterior_id: int
    url: str
    fuente: str
    titulo: str
    titulo_anterior: str
    visto_en: datetime  # cuándo vimos el cambio, no cuándo lo hizo el medio
    version: int

    @property
    def cambio_titulo(self) -> bool:
        return self.titulo != self.titulo_anterior


@dataclass
class Ausencia:
    """Un tiempo en que una nota archivada respondió 404 o 410."""

    id: int  # de la última versión que se guardó
    url: str
    fuente: str
    titulo: str
    estado: int  # el de la última visita
    primera: datetime  # primera visita en que no estaba
    ultima: datetime
    veces: int  # visitas seguidas en que no estaba
    vuelta: datetime | None  # cuándo la vimos de nuevo


@dataclass
class Afirmacion:
    """Un trozo literal de una nota que afirma algo comprobable."""

    tipo: str  # "hecho" o "atribucion"
    cita: str


@dataclass
class Extraccion:
    """Lo que salió de pedirle al modelo las afirmaciones de una nota."""

    nota: int
    modelo: str
    cuando: datetime
    afirmaciones: list[Afirmacion] = field(default_factory=list)
    fallos: int = 0  # respuestas inservibles; 0 si salió bien
    tokens_entrada: int = 0
    tokens_cache: int = 0  # de los de entrada
    tokens_salida: int = 0


@dataclass
class Comparacion:
    """Disputas de una historia, tal como las agrupó el modelo.

    Cada disputa es {"asunto": str, "posturas": [[[nota, posición], ...], ...]}:
    la posición es la de la afirmación en la extracción de esa nota.
    """

    historia: int
    notas: list[int] = field(default_factory=list)  # las que se compararon
    disputas: list[dict] = field(default_factory=list)
    modelo: str | None = None
    cuando: datetime | None = None  # None si aún no ha salido bien ninguna
    fallidas: list[int] = field(default_factory=list)  # notas del último fallo
    fallos: int = 0  # respuestas inservibles con esas notas

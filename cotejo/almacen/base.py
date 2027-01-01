"""Interfaz común de los almacenes."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from cotejo.modelos import Nota


@dataclass
class Fila:
    """Resultado de una búsqueda."""

    id: int
    url: str
    fuente: str
    titulo: str
    visto_en: datetime
    original_id: int | None  # None si no está enlazada a otra nota
    tipo: str | None  # "copia" o "parecida"; None sin enlace
    version: int  # 1 es la primera que se guardó de esa URL
    versiones: int  # cuántas hay de esa URL
    primera_id: int  # id de la versión 1


class Almacen(Protocol):
    def guardar(self, nota: Nota) -> int:
        """Guarda la nota; si su hash es el de la última versión, devuelve ese id."""

    def versiones(self, url: str) -> list[Nota]:
        """Versiones de una URL, de la más antigua a la más nueva."""

    def id_ultima(self, url: str) -> int | None:
        """Id de la versión más nueva de una URL."""

    def por_hash(self, h: str) -> int | None:
        """Id de la primera nota vista con ese hash."""

    def enlazar(self, id: int, original_id: int, tipo: str, puntaje: float) -> None:
        """Registra que una nota es copia o parecida a otra."""

    def guardar_vector(self, id: int, vector: list[float]) -> None:
        """Guarda el vector y su modelo; sin vector queda pendiente."""

    def vectores_recientes(self, dias: int) -> list[tuple[int, list[float]]]:
        """Vectores del modelo actual de las notas vistas en los últimos `dias` días."""

    def marcar_visto(self, id: int, cuando: datetime) -> None:
        """Anota la última visita a la URL de la nota."""

    def por_revisar(self, ahora: datetime) -> list[str]:
        """URLs vistas hace menos de 48 h y sin visita desde hace 6 h o más."""

    def buscar(self, texto: str) -> list[Fila]:
        """Busca en título y texto; ordena por `visto_en` ascendente."""

    def historia(self, texto: str) -> list[Fila]:
        """Como `buscar`, más las otras versiones de cada URL que coincide."""

    def registrar_error(self, fuente: str, mensaje: str) -> None:
        """Guarda un error de captura."""

    def cerrar(self) -> None:
        """Libera la conexión."""

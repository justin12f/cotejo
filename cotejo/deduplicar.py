"""Deduplicación: compara una nota con lo ya archivado."""

import math

from cotejo.almacen.base import Almacen
from cotejo.embeddings import Embeber
from cotejo.modelos import Nota

UMBRAL_PARECIDA = 0.92
DIAS_PARECIDA = 7


def coseno(
    a: list[float],
    b: list[float],
    norma_a: float | None = None,
    norma_b: float | None = None,
) -> float:
    """Coseno de dos vectores; las normas, si ya están calculadas."""
    # Vectores de distinto tamaño (otro modelo) no se comparan.
    if len(a) != len(b):
        return 0.0
    if norma_a is None:
        norma_a = math.hypot(*a)
    if norma_b is None:
        norma_b = math.hypot(*b)
    normas = norma_a * norma_b
    return math.sumprod(a, b) / normas if normas else 0.0


def clasificar(
    nota: Nota, almacen: Almacen, embeber: Embeber
) -> tuple[str, int | None, float]:
    """Etiqueta, id de la nota relacionada y puntaje. Llamar antes de guardar.

    - "igual": misma URL y mismo texto que su última versión; no se guarda.
    - "version": misma URL con otro texto (aunque vuelva a uno anterior).
    - "copia": otra URL con el mismo texto; apunta a la primera vista.
    - "parecida": coseno alto con una nota reciente de otra URL.
    - "nueva": nada de lo anterior, o sin vector para comparar.
    """
    versiones = almacen.versiones(nota.url)
    if versiones:
        ultima = almacen.id_ultima(nota.url)
        if versiones[-1].hash == nota.hash:
            return "igual", ultima, 1.0
        return "version", ultima, 0.0

    # Desde aquí la URL no está archivada: todo lo que coincida es de otra.
    original = almacen.por_hash(nota.hash)
    if original is not None:
        return "copia", original, 1.0

    vector = embeber(nota.texto)
    if vector is not None:
        puntaje, parecida = max(
            (
                (coseno(vector, otro), id)
                for id, otro in almacen.vectores_recientes(DIAS_PARECIDA)
            ),
            default=(0.0, None),
        )
        if puntaje >= UMBRAL_PARECIDA:
            return "parecida", parecida, puntaje

    return "nueva", None, 0.0

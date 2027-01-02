"""Variantes del agrupamiento de `cotejo.agrupar` para compararlas.

Todo se calcula sobre matrices de parecido entre notas (de Gram: cosenos). La
media, la mezcla y el centrado de vectores se pueden hacer directamente ahí.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta

from evaluacion.datos import NotaEval

Matriz = list[list[float]]


@dataclass(frozen=True)
class Opcion:
    regla: str  # "centroide", "media" o "completo"
    umbral: float
    dias: int | None = None  # entre fechas declaradas
    entidades: float | None = None  # parecido medio de entidades mínimo


def _normalizar(g: Matriz) -> Matriz:
    normas = [math.sqrt(max(g[i][i], 0)) or 1.0 for i in range(len(g))]
    return [[x / (a * b) for x, b in zip(fila, normas)] for fila, a in zip(g, normas)]


def gram(vectores: list[list[float]]) -> Matriz:
    return _normalizar([[math.sumprod(a, b) for b in vectores] for a in vectores])


def centrar(g: Matriz) -> Matriz:
    """Como restar a cada vector la media de todos y volver a normalizar."""
    n = len(g)
    medias = [sum(fila) / n for fila in g]
    total = sum(medias) / n
    return _normalizar([
        [x - medias[i] - medias[j] + total for j, x in enumerate(fila)]
        for i, fila in enumerate(g)
    ])


def mezclar(partes: list[tuple[float, Matriz]]) -> Matriz:
    n = len(partes[0][1])
    return [
        [sum(p * g[i][j] for p, g in partes) for j in range(n)] for i in range(n)
    ]


def entidades(texto: str) -> set[str]:
    """Palabras con mayúscula que no abren frase: aproxima los nombres propios."""
    halladas = set()
    for frase in re.split(r"[.!?:;\n«»“”\"¿¡|]+", texto):
        for palabra in re.findall(r"\w+", frase)[1:]:
            if palabra[0].isupper() and len(palabra) > 2:
                halladas.add(palabra.casefold())
    return halladas


def palabras(texto: str) -> set[str]:
    return {p for p in re.findall(r"[^\W\d_]{4,}", texto.casefold())}


def gram_entidades(conjuntos: list[set[str]]) -> Matriz:
    """Coseno entre conjuntos de palabras, pesando más las raras (IDF)."""
    n = len(conjuntos)
    veces = Counter(p for c in conjuntos for p in c)
    peso = {p: math.log(n / v) ** 2 for p, v in veces.items()}
    g = _normalizar([
        [sum(peso[p] for p in a & b) for b in conjuntos] for a in conjuntos
    ])
    for i in range(n):
        g[i][i] = 1.0
    return g


def _parecido(regla: str, fila: list[float], grupo: list[int], suma: float) -> float:
    if regla == "completo":
        return min(fila[j] for j in grupo)
    total = sum(fila[j] for j in grupo)
    if regla == "media":
        return total / len(grupo)
    return total / math.sqrt(suma) if suma > 0 else 0.0


def agrupar_con(
    notas: list[NotaEval], g: Matriz, opcion: Opcion, g_entidades: Matriz | None = None
) -> dict[int, int]:
    """{nota: historia}, en el mismo orden y con las mismas reglas que `agrupar`.

    Solo cambian el parecido con una historia y los filtros de `opcion`. La
    ventana de `agrupar` (por fecha de captura) no se aplica.
    """
    ventana = None if opcion.dias is None else timedelta(days=opcion.dias)
    grupos: dict[int, list[int]] = {}
    sumas: dict[int, float] = {}  # cuadrado de la norma de la suma de vectores
    fechas: dict[int, list] = {}
    asignada: dict[int, int] = {}

    def cabe(i: int, historia: int) -> bool:
        fecha = notas[i].declarada
        if ventana is not None and fecha is not None and fechas[historia]:
            desde, hasta = min(fechas[historia]), max(fechas[historia])
            if not desde - ventana <= fecha <= hasta + ventana:
                return False
        if opcion.entidades is not None:
            grupo = grupos[historia]
            media = sum(g_entidades[i][j] for j in grupo) / len(grupo)
            return media >= opcion.entidades
        return True

    for i, nota in enumerate(notas):
        historia = asignada.get(nota.raiz)
        if historia is None:
            puntaje, historia = max(
                (
                    (_parecido(opcion.regla, g[i], grupo, sumas[id]), id)
                    for id, grupo in grupos.items()
                    if cabe(i, id)
                ),
                key=lambda par: par[0],
                default=(0.0, None),
            )
            if historia is None or puntaje < opcion.umbral:
                historia = nota.id
        grupo = grupos.setdefault(historia, [])
        sumas[historia] = (
            sumas.get(historia, 0.0) + g[i][i] + 2 * sum(g[i][j] for j in grupo)
        )
        grupo.append(i)
        fechas.setdefault(historia, [])
        if nota.declarada is not None:
            fechas[historia].append(nota.declarada)
        asignada[nota.id] = historia
    return asignada

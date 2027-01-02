"""Compara variantes del agrupamiento con las etiquetas de `etiquetas.json`.

    python -m evaluacion.comparar --db COPIA.db --cache vectores.json

Solo lee la base. Pide a Ollama (local) los vectores de título y entradilla y
los guarda en `--cache`. El umbral y la variante se eligen con las historias de
la mitad de ajuste; se informa lo que dan en la de prueba.
"""

import argparse
import multiprocessing
from dataclasses import dataclass
from pathlib import Path

from cotejo.agrupar import UMBRAL_TEMA
from cotejo.embeddings import embeber
from evaluacion.agrupadores import (
    Matriz, Opcion, agrupar_con, centrar, entidades, gram, gram_entidades, mezclar,
    palabras,
)
from evaluacion.datos import NotaEval, entradilla, leer_notas, vectores_con_cache
from evaluacion.etiquetas import Etiquetas, leer, repartir
from evaluacion.medidas import bcubed, mezcladas, pares

REPARTOS = 201  # el 0 es el principal; los demás miden cuánto depende del sorteo
UMBRALES = [n / 100 for n in range(10, 92, 2)]
REGLAS = ("centroide", "media", "completo")
# (días entre fechas declaradas, parecido mínimo de entidades)
FILTROS = [(None, None), (2, None), (7, None), (None, 0.05), (None, 0.10)]

# Criterio para cambiar los valores de `agrupar.py`, fijado antes de ver
# resultados: las cuatro condiciones a la vez, todas fuera de la mitad de ajuste
# salvo la última, que mira el archivo entero.
GANANCIA_MINIMA = 0.05  # de F1, en la prueba principal
REPARTOS_A_FAVOR = 0.95  # parte de los otros sorteos en que también gana


@dataclass
class Resultado:
    matriz: str
    opcion: Opcion
    ajuste: list[float]  # F1 en la mitad de ajuste de cada reparto
    prueba: list[float]
    principal: tuple[float, float, float]  # P, R y F1 de prueba del reparto 0
    mezcla: tuple[int, int]  # historias de 2+ medios mezcladas, y cuántas hay
    mayor: int  # notas de la historia más grande
    todo: tuple[float, float, float] = (0.0, 0.0, 0.0)  # P, R y F1 del archivo
    pares: tuple[int, int, int] = (0, 0, 0)

    @property
    def familia(self) -> tuple:
        o = self.opcion
        return self.matriz, o.regla, o.dias, o.entidades


def elegir(resultados: list[Resultado], reparto: int) -> Resultado:
    """El mejor en la mitad de ajuste; si empatan, el primero."""
    return max(resultados, key=lambda r: r.ajuste[reparto])


def conviene(actual: Resultado, otro: Resultado, ganancias: list[float]) -> bool:
    """El criterio de arriba. `ganancias`: F1 de prueba en los demás repartos."""
    return (
        otro.prueba[0] - actual.prueba[0] >= GANANCIA_MINIMA
        and sum(g > 0 for g in ganancias) >= REPARTOS_A_FAVOR * len(ganancias)
        and otro.principal[0] >= actual.principal[0]
        and otro.mezcla[0] * actual.mezcla[1] < actual.mezcla[0] * otro.mezcla[1]
    )


def matrices_de(notas: list[NotaEval], vectores, cache: Path) -> dict[str, Matriz]:
    """De la más simple a la más compleja: en los empates gana la primera."""
    cuerpo = gram(vectores)
    inicio = gram(vectores_con_cache([entradilla(n) for n in notas], embeber, cache))
    textos = [f"{n.titulo}\n{n.texto}" for n in notas]
    nombres = gram_entidades([entidades(t) for t in textos])
    lexico = gram_entidades([palabras(t) for t in textos])
    return {
        "cuerpo": cuerpo,
        "entradilla": inicio,
        "cuerpo+entradilla": mezclar([(0.5, cuerpo), (0.5, inicio)]),
        "cuerpo centrado": centrar(cuerpo),
        "entradilla centrada": centrar(inicio),
        "ambos centrados": mezclar([(0.5, centrar(cuerpo)), (0.5, centrar(inicio))]),
        "entidades": nombres,
        "palabras": lexico,
        "cuerpo+entidades": mezclar([(0.7, cuerpo), (0.3, nombres)]),
        "entradilla+entidades": mezclar([(0.7, inicio), (0.3, nombres)]),
        "ambos centrados+entidades": mezclar([
            (0.35, centrar(cuerpo)), (0.35, centrar(inicio)), (0.3, nombres)
        ]),
    }


_contexto: tuple = ()


def _preparar(*contexto) -> None:
    global _contexto
    _contexto = contexto


def _uno(tarea: tuple[str, Opcion]) -> Resultado:
    nombre, opcion = tarea
    notas, matrices, etiquetas, repartos = _contexto
    asignada = agrupar_con(notas, matrices[nombre], opcion, matrices["entidades"])
    ajuste, prueba = [], []
    for a, p in repartos:
        ajuste.append(bcubed(asignada, etiquetas, a)[2])
        prueba.append(bcubed(asignada, etiquetas, p)[2])
    todas = set(asignada)
    return Resultado(
        nombre, opcion, ajuste, prueba,
        bcubed(asignada, etiquetas, repartos[0][1]),
        mezcladas(asignada, etiquetas, {n.id: n.medio for n in notas}),
        max(list(asignada.values()).count(h) for h in set(asignada.values())),
        bcubed(asignada, etiquetas, todas),
        pares(asignada, etiquetas, todas),
    )


def evaluar(
    notas: list[NotaEval],
    matrices: dict[str, Matriz],
    etiquetas: Etiquetas,
    repartos: int = REPARTOS,
    procesos: int = 8,
) -> tuple[Resultado, list[Resultado]]:
    """Lo que hace hoy `agrupar` y todas las variantes."""
    sorteos = [repartir(etiquetas, [n.id for n in notas], s) for s in range(repartos)]
    tareas = [
        (nombre, Opcion(regla, umbral, dias, minimo))
        for nombre in matrices
        for dias, minimo in FILTROS
        for regla in REGLAS
        for umbral in UMBRALES
    ]
    contexto = (notas, matrices, etiquetas, sorteos)
    # fork: las matrices se comparten sin copiarlas.
    with multiprocessing.get_context("fork").Pool(
        procesos, _preparar, contexto
    ) as grupo:
        resultados = grupo.map(_uno, tareas, chunksize=16)
    _preparar(*contexto)
    return _uno(("cuerpo", Opcion("centroide", UMBRAL_TEMA))), resultados


def sensibilidad(
    asignada: dict[int, int], etiquetas: Etiquetas, grandes: int = 2
) -> list[tuple[float, float, float]]:
    """P, R y F1 del archivo: tal cual; sin las historias más grandes; y con
    las dudosas contadas como distintas."""
    todas = set(asignada)
    mayores = sorted(etiquetas.historias, key=len, reverse=True)[:grandes]
    return [
        bcubed(asignada, etiquetas, todas),
        bcubed(asignada, etiquetas, todas - {id for h in mayores for id in h}),
        bcubed(asignada, Etiquetas(etiquetas.historias, []), todas),
    ]


def detalle(notas, matrices, etiquetas) -> None:
    """Umbral por umbral, sobre el archivo entero: describe, no elige."""
    medios = {n.id: n.medio for n in notas}
    for nombre in ("cuerpo", "entradilla", "entidades", "entradilla+entidades"):
        print(f"\n{nombre}, centroide (archivo entero)\n")
        print("| Umbral | P | R | F1 | F1 sin las 2 mayores | F1 dudosas = distintas"
              " | Mezcladas |\n|---|---|---|---|---|---|---|")
        for umbral in UMBRALES:
            asignada = agrupar_con(
                notas, matrices[nombre], Opcion("centroide", umbral)
            )
            todo, sin, no = sensibilidad(asignada, etiquetas)
            if todo[2] < 0.5:
                continue
            a, b = mezcladas(asignada, etiquetas, medios)
            print(f"| {umbral:.2f} | {todo[0]:.3f} | {todo[1]:.3f} | {todo[2]:.3f}"
                  f" | {sin[2]:.3f} | {no[2]:.3f} | {a}/{b} |")


def _linea(r: Resultado, extra: str = "") -> str:
    o = r.opcion
    filtro = f"{o.dias} días" if o.dias else f"ent {o.entidades}" if o.entidades else "-"
    p, a, f = r.principal
    return (
        f"| {r.matriz} | {o.regla} | {filtro} | {o.umbral:.2f} | {r.ajuste[0]:.3f}"
        f" | {p:.3f} | {a:.3f} | {f:.3f} | {r.mezcla[0]}/{r.mezcla[1]} | {r.mayor} |{extra}"
    )


def _ganancias(actual: Resultado, grupo: list[Resultado]) -> list[float]:
    """Por reparto (sin el principal): elegir en ajuste y comparar en prueba."""
    return [
        elegir(grupo, s).prueba[s] - actual.prueba[s]
        for s in range(1, len(actual.prueba))
    ]


def informe(actual: Resultado, resultados: list[Resultado]) -> None:
    familias: dict[tuple, list[Resultado]] = {}
    for r in resultados:
        familias.setdefault(r.familia, []).append(r)
    print("| Parecido | Regla | Filtro | Umbral | F1 ajuste | P | R | F1 prueba"
          " | Mezcladas | Mayor | Gana en | Ganancia mediana |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    print(_linea(actual, " (actual) | |"))
    elegidas = sorted(
        (elegir(g, 0) for g in familias.values()), key=lambda r: -r.ajuste[0]
    )
    for r in elegidas:
        g = sorted(_ganancias(actual, familias[r.familia]))
        print(_linea(r, f" {sum(x > 0 for x in g)}/{len(g)} | {g[len(g) // 2]:+.3f} |"))

    mejor = elegir(resultados, 0)
    ganancias = _ganancias(actual, resultados)
    print("\nElegida entre todas en ajuste:", _linea(mejor))
    print(f"Repartos en que gana: {sum(g > 0 for g in ganancias)}/{len(ganancias)}")
    for nombre, r in ("actual", actual), ("elegida", mejor):
        print(f"Archivo entero, {nombre}: P R F1 = "
              + " ".join(f"{x:.3f}" for x in r.todo)
              + f"; pares bien, mal, faltan = {r.pares}")
    print("Criterio de cambio:", "se cumple" if conviene(actual, mejor, ganancias)
          else "no se cumple")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--db", required=True, type=Path)
    p.add_argument("--cache", required=True, type=Path,
                   help="archivo de vectores de entradilla, fuera del repositorio")
    p.add_argument("--detalle", action="store_true",
                   help="solo la tabla por umbral, sin elegir nada")
    a = p.parse_args()
    etiquetas, base = leer()
    notas, vectores = leer_notas(a.db, base)
    matrices = matrices_de(notas, vectores, a.cache)
    if a.detalle:
        detalle(notas, matrices, etiquetas)
        return
    actual, resultados = evaluar(notas, matrices, etiquetas)
    informe(actual, resultados)


if __name__ == "__main__":
    main()

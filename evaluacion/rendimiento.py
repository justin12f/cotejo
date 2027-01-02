"""Mide `agrupar`, `sellar` y `verificar` con notas sintéticas.

    python -m evaluacion.rendimiento 1000 5000

Los vectores son al azar; 27 de cada 100 notas repiten, con ruido, el de una
historia de los últimos 3 días: la proporción de la muestra real.
"""

import argparse
import json
import random
import resource
import tempfile
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter

from cotejo.agrupar import agrupar
from cotejo.almacen.sqlite import AlmacenSQLite
from cotejo.embeddings import modelo_actual
from cotejo.sello import sellar, verificar

INICIO = datetime(2027, 1, 1, tzinfo=timezone.utc)
SIGUEN = 0.27
RUIDO = 0.55  # da cosenos de ~0.77 entre notas de una historia
TEXTO = "x" * 3000


def _vector(azar: random.Random, dimension: int) -> list[float]:
    escala = dimension ** -0.5
    return [azar.gauss(0, escala) for _ in range(dimension)]


def _sintetica(azar, recientes, cuando, dimension) -> list[float]:
    while recientes and recientes[0][0] < cuando - timedelta(days=3):
        recientes.pop(0)
    if recientes and azar.random() < SIGUEN:
        centro = azar.choice(recientes)[1]
        ruido = _vector(azar, dimension)
        return [c + RUIDO * r for c, r in zip(centro, ruido)]
    centro = _vector(azar, dimension)
    recientes.append((cuando, centro))
    return centro


def _insertar(almacen, desde, cuantas, por_dia, dimension, azar, recientes) -> None:
    def filas():
        for i in range(desde, desde + cuantas):
            cuando = INICIO + timedelta(days=i / por_dia)
            vector = _sintetica(azar, recientes, cuando, dimension)
            yield (
                i + 1, f"https://ejemplo.mx/{i}", f"Medio {i % 15}", f"Título {i}",
                TEXTO, cuando.isoformat(timespec="microseconds"), f"{i:064x}",
                json.dumps(vector), modelo_actual(),
            )

    with almacen._db as db:  # de una vez: guardar nota por nota no se mide
        db.executemany(
            "INSERT INTO notas (id, url, fuente, titulo, texto, visto_en, hash,"
            " vector, modelo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            filas(),
        )


def _cronometrar(funcion: Callable[[], object]) -> float:
    inicio = perf_counter()
    funcion()
    return perf_counter() - inicio


def medir(
    tamanos: list[int],
    carpeta: Path | None = None,
    por_dia: int = 300,
    nuevas: int = 300,
    dimension: int = 1024,
    con_agrupar: bool = True,
) -> list[dict]:
    """Segundos de cada operación por tamaño; no deja archivos."""
    resultados = []
    for n in tamanos:
        with tempfile.TemporaryDirectory(dir=carpeta) as temporal:
            almacen = AlmacenSQLite(Path(temporal) / "sintetica.db")
            try:
                azar, recientes = random.Random(n), []
                _insertar(almacen, 0, n, por_dia, dimension, azar, recientes)
                fila = {"notas": n}
                if con_agrupar:
                    fila["agrupar_todo"] = _cronometrar(lambda: agrupar(almacen))
                fila["sellar_todo"] = _cronometrar(lambda: sellar(almacen))
                _insertar(almacen, n, nuevas, por_dia, dimension, azar, recientes)
                if con_agrupar:
                    fila["agrupar_nuevas"] = _cronometrar(lambda: agrupar(almacen))
                fila["sellar_nuevas"] = _cronometrar(lambda: sellar(almacen))
                fila["verificar"] = _cronometrar(lambda: verificar(almacen))
                # Máximo del proceso hasta aquí: una sola talla por ejecución
                # si se quiere la memoria de esa talla.
                fila["memoria_mb"] = (
                    resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
                )
            finally:
                almacen.cerrar()
        resultados.append(fila)
    return resultados


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("notas", type=int, nargs="+")
    p.add_argument("--carpeta", type=Path, help="dónde crear la base temporal")
    p.add_argument("--por-dia", type=int, default=300)
    p.add_argument("--nuevas", type=int, default=300)
    p.add_argument("--dimension", type=int, default=1024)
    p.add_argument("--solo-sellar", action="store_true")
    a = p.parse_args()
    for fila in medir(a.notas, a.carpeta, a.por_dia, a.nuevas, a.dimension,
                      not a.solo_sellar):
        print("  ".join(f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}"
                        for k, v in fila.items()), flush=True)


if __name__ == "__main__":
    main()

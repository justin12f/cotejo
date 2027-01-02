"""Lee notas y vectores de una base SQLite de Cotejo, sin escribir en ella."""

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path

from cotejo.agrupar import _raices
from cotejo.almacen.base import NotaTema
from cotejo.embeddings import Embeber, modelo_actual
from cotejo.modelos import leer_fecha_declarada

CARACTERES_ENTRADILLA = 400


class OtraBase(Exception):
    """Los ids de las etiquetas son de otra base."""


@dataclass
class NotaEval:
    id: int
    raiz: int  # la nota de la que viene, o ella misma
    medio: str  # el de su raíz: una copia no suma un medio
    declarada: datetime | None
    titulo: str
    texto: str


def _abrir(ruta: str | Path):
    uri = Path(ruta).resolve().as_uri() + "?mode=ro"
    return closing(sqlite3.connect(uri, uri=True))


def huella(ruta: str | Path) -> str:
    """Identifica las notas de una base por sus ids y el hash de sus textos."""
    h = hashlib.sha256()
    with _abrir(ruta) as db:
        for id, hash in db.execute("SELECT id, hash FROM notas ORDER BY id"):
            h.update(f"{id} {hash}\n".encode())
    return h.hexdigest()


def _instante(fecha: datetime | date | None) -> datetime | None:
    if fecha is None:
        return None
    if not isinstance(fecha, datetime):
        fecha = datetime.combine(fecha, time(12))
    return fecha if fecha.tzinfo else fecha.replace(tzinfo=timezone.utc)


def leer_notas(
    ruta: str | Path, esperada: str | None = None
) -> tuple[list[NotaEval], list[list[float]]]:
    """Notas con vector, en orden de captura, y sus vectores."""
    if esperada is not None and huella(ruta) != esperada:
        raise OtraBase(f"{ruta} no es la base de las etiquetas")
    with _abrir(ruta) as db:
        filas = db.execute(
            "SELECT n.id, min(n.id) OVER (PARTITION BY n.url), e.original_id,"
            " n.visto_en, n.fuente, n.fecha_declarada, n.titulo, n.texto, n.vector"
            " FROM notas n LEFT JOIN enlaces e ON e.id = n.id"
            " WHERE n.vector IS NOT NULL AND n.modelo = ?"
            " ORDER BY n.visto_en, n.id",
            (modelo_actual(),),
        ).fetchall()
    raices = _raices([
        NotaTema(id, primera, original, datetime.fromisoformat(visto), True, None)
        for id, primera, original, visto, *_ in filas
    ])
    medios = {fila[0]: fila[4] for fila in filas}
    notas = [
        NotaEval(id, raices[id], medios.get(raices[id], medio),
                 _instante(leer_fecha_declarada(declarada)), titulo, texto)
        for id, _, _, _, medio, declarada, titulo, texto, _ in filas
    ]
    return notas, [json.loads(fila[-1]) for fila in filas]


def entradilla(nota: NotaEval) -> str:
    """Título y principio del texto."""
    return f"{nota.titulo}\n{nota.texto[:CARACTERES_ENTRADILLA]}"


def vectores_con_cache(
    textos: list[str], embeber: Embeber, cache: Path
) -> list[list[float]]:
    """Vectores de unos textos; `cache` evita recalcularlos en otra ejecución."""
    guardados = json.loads(cache.read_text("utf-8")) if cache.exists() else {}
    claves = [
        hashlib.sha256(f"{modelo_actual()}\n{t}".encode()).hexdigest() for t in textos
    ]
    try:
        for clave, texto in zip(claves, textos):
            if clave not in guardados:
                vector = embeber(texto)
                if vector is None:
                    raise RuntimeError("Ollama no dio un vector")
                guardados[clave] = vector
    finally:
        cache.write_text(json.dumps(guardados), "utf-8")
    return [guardados[clave] for clave in claves]

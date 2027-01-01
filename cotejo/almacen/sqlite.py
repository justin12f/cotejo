"""Almacén sobre SQLite."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cotejo.almacen.base import Fila
from cotejo.embeddings import modelo_actual
from cotejo.modelos import Nota, leer_fecha_declarada

ESQUEMA = """
CREATE TABLE IF NOT EXISTS notas (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL,
    fuente TEXT NOT NULL,
    titulo TEXT NOT NULL,
    texto TEXT NOT NULL,
    autor TEXT,
    fecha_declarada TEXT,
    visto_en TEXT NOT NULL,
    hash TEXT NOT NULL,
    vector TEXT,
    modelo TEXT
);
CREATE INDEX IF NOT EXISTS notas_url ON notas (url);
CREATE INDEX IF NOT EXISTS notas_hash ON notas (hash);
CREATE INDEX IF NOT EXISTS notas_visto_en ON notas (visto_en);
CREATE TABLE IF NOT EXISTS visitas (
    url TEXT PRIMARY KEY,
    primera TEXT NOT NULL,
    ultima TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS enlaces (
    id INTEGER PRIMARY KEY REFERENCES notas (id),
    original_id INTEGER NOT NULL REFERENCES notas (id),
    tipo TEXT NOT NULL,
    puntaje REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS errores (
    id INTEGER PRIMARY KEY,
    cuando TEXT NOT NULL,
    fuente TEXT NOT NULL,
    mensaje TEXT NOT NULL
);
"""


def _utc(fecha: datetime) -> str:
    """Formato fijo en UTC: el orden del texto es el orden en el tiempo."""
    return fecha.astimezone(timezone.utc).isoformat(timespec="microseconds")


class AlmacenSQLite:
    def __init__(self, ruta: str | Path, modelo: str | None = None):
        self._modelo = modelo or modelo_actual()
        self._db = sqlite3.connect(ruta)
        # lower() y LIKE de SQLite solo pliegan ASCII (no "Ú").
        self._db.create_function("plegar", 1, str.casefold, deterministic=True)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(ESQUEMA)

    def guardar(self, nota: Nota) -> int:
        visto = _utc(nota.visto_en)
        declarada = nota.fecha_declarada and nota.fecha_declarada.isoformat()
        with self._db:
            # Toma el bloqueo de escritura antes de leer la última versión.
            self._db.execute("BEGIN IMMEDIATE")
            ultima = self._db.execute(
                "SELECT id, hash FROM notas WHERE url = ? ORDER BY id DESC LIMIT 1",
                (nota.url,),
            ).fetchone()
            if ultima and ultima[1] == nota.hash:
                return ultima[0]
            cursor = self._db.execute(
                "INSERT INTO notas (url, fuente, titulo, texto, autor,"
                " fecha_declarada, visto_en, hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (nota.url, nota.fuente, nota.titulo, nota.texto, nota.autor,
                 declarada, visto, nota.hash),
            )
            self._db.execute(
                "INSERT INTO visitas (url, primera, ultima) VALUES (?, ?, ?)"
                " ON CONFLICT (url) DO UPDATE SET ultima = max(ultima, excluded.ultima)",
                (nota.url, visto, visto),
            )
        return cursor.lastrowid

    def versiones(self, url: str) -> list[Nota]:
        filas = self._db.execute(
            "SELECT url, fuente, titulo, texto, autor, fecha_declarada, visto_en, hash"
            " FROM notas WHERE url = ? ORDER BY id",
            (url,),
        )
        return [
            Nota(
                url=url,
                fuente=fuente,
                titulo=titulo,
                texto=texto,
                autor=autor,
                fecha_declarada=leer_fecha_declarada(declarada),
                visto_en=datetime.fromisoformat(visto),
                hash=h,
            )
            for url, fuente, titulo, texto, autor, declarada, visto, h in filas
        ]

    def id_ultima(self, url: str) -> int | None:
        fila = self._db.execute(
            "SELECT id FROM notas WHERE url = ? ORDER BY id DESC LIMIT 1", (url,)
        ).fetchone()
        return fila and fila[0]

    def por_hash(self, h: str) -> int | None:
        fila = self._db.execute(
            "SELECT id FROM notas WHERE hash = ? ORDER BY visto_en, id LIMIT 1", (h,)
        ).fetchone()
        return fila and fila[0]

    def enlazar(self, id: int, original_id: int, tipo: str, puntaje: float) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO enlaces (id, original_id, tipo, puntaje)"
                " VALUES (?, ?, ?, ?)",
                (id, original_id, tipo, puntaje),
            )

    def guardar_vector(self, id: int, vector: list[float]) -> None:
        with self._db:
            self._db.execute(
                "UPDATE notas SET vector = ?, modelo = ? WHERE id = ?",
                (json.dumps(vector), self._modelo, id),
            )

    def vectores_recientes(self, dias: int) -> list[tuple[int, list[float]]]:
        desde = datetime.now(timezone.utc) - timedelta(days=dias)
        filas = self._db.execute(
            "SELECT id, vector FROM notas"
            " WHERE vector IS NOT NULL AND modelo = ? AND visto_en >= ?"
            " ORDER BY visto_en, id",
            (self._modelo, _utc(desde)),
        )
        return [(id, json.loads(vector)) for id, vector in filas]

    def marcar_visto(self, id: int, cuando: datetime) -> None:
        with self._db:
            self._db.execute(
                "UPDATE visitas SET ultima = ?"
                " WHERE url = (SELECT url FROM notas WHERE id = ?)",
                (_utc(cuando), id),
            )

    def por_revisar(self, ahora: datetime) -> list[str]:
        filas = self._db.execute(
            "SELECT url FROM visitas WHERE primera > ? AND ultima <= ?"
            " ORDER BY ultima, url",
            (_utc(ahora - timedelta(hours=48)), _utc(ahora - timedelta(hours=6))),
        )
        return [url for (url,) in filas]

    def _filas(self, texto: str, filtro: str = "") -> list[Fila]:
        buscado = texto.casefold()
        filas = self._db.execute(
            "WITH coincidentes AS (SELECT id, url FROM notas"
            " WHERE instr(plegar(titulo), ?) OR instr(plegar(texto), ?)),"
            " numeradas AS ("
            "  SELECT id, url, fuente, titulo, visto_en,"
            "  row_number() OVER (PARTITION BY url ORDER BY id) AS version,"
            "  count(*) OVER (PARTITION BY url) AS versiones,"
            "  min(id) OVER (PARTITION BY url) AS primera_id"
            "  FROM notas WHERE url IN (SELECT url FROM coincidentes))"
            " SELECT n.id, n.url, n.fuente, n.titulo, n.visto_en,"
            " e.original_id, e.tipo, n.version, n.versiones, n.primera_id"
            " FROM numeradas n LEFT JOIN enlaces e ON e.id = n.id"
            f" {filtro} ORDER BY n.visto_en, n.id",
            (buscado, buscado),
        )
        return [
            Fila(id, url, fuente, titulo, datetime.fromisoformat(visto), *resto)
            for id, url, fuente, titulo, visto, *resto in filas
        ]

    def buscar(self, texto: str) -> list[Fila]:
        return self._filas(texto, "WHERE n.id IN (SELECT id FROM coincidentes)")

    def historia(self, texto: str) -> list[Fila]:
        return self._filas(texto)

    def registrar_error(self, fuente: str, mensaje: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO errores (cuando, fuente, mensaje) VALUES (?, ?, ?)",
                (_utc(datetime.now(timezone.utc)), fuente, mensaje),
            )

    def cerrar(self) -> None:
        self._db.close()

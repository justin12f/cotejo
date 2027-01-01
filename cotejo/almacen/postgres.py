"""Almacén sobre Postgres con pgvector (extra `cotejo[postgres]`)."""

import json
from datetime import datetime, timedelta, timezone

import psycopg

from cotejo.almacen.base import Fila
from cotejo.embeddings import modelo_actual
from cotejo.modelos import Nota, leer_fecha_declarada

# `vector` va sin dimensión fija: cada modelo tiene la suya. `fecha_declarada`
# es texto: conserva la zona, y una fecha sin hora sigue sin hora. Las columnas `_plegado`
# guardan `str.casefold`, para buscar igual que en SQLite sea cual sea la
# configuración regional del servidor.
ESQUEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS notas (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    url TEXT NOT NULL,
    fuente TEXT NOT NULL,
    titulo TEXT NOT NULL,
    texto TEXT NOT NULL,
    autor TEXT,
    fecha_declarada TEXT,
    visto_en TIMESTAMPTZ NOT NULL,
    hash TEXT NOT NULL,
    titulo_plegado TEXT NOT NULL,
    texto_plegado TEXT NOT NULL,
    vector vector,
    modelo TEXT
);
CREATE INDEX IF NOT EXISTS notas_url ON notas (url);
CREATE INDEX IF NOT EXISTS notas_hash ON notas (hash);
CREATE INDEX IF NOT EXISTS notas_visto_en ON notas (visto_en);
CREATE TABLE IF NOT EXISTS visitas (
    url TEXT PRIMARY KEY,
    primera TIMESTAMPTZ NOT NULL,
    ultima TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS enlaces (
    id BIGINT PRIMARY KEY REFERENCES notas (id),
    original_id BIGINT NOT NULL REFERENCES notas (id),
    tipo TEXT NOT NULL,
    puntaje DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS errores (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cuando TIMESTAMPTZ NOT NULL,
    fuente TEXT NOT NULL,
    mensaje TEXT NOT NULL
);
"""


def _utc(fecha: datetime) -> datetime:
    """En UTC; una fecha sin zona se toma como local, igual que en SQLite."""
    return fecha.astimezone(timezone.utc)


class AlmacenPostgres:
    def __init__(self, dsn: str, modelo: str | None = None):
        self._modelo = modelo or modelo_actual()
        # autocommit: las lecturas no dejan transacciones abiertas.
        self._db = psycopg.connect(dsn, autocommit=True, client_encoding="utf8")
        # Tras esperar un bloqueo, la siguiente consulta debe ver lo confirmado.
        self._db.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
        with self._db.transaction():
            # Dos procesos creando el esquema a la vez chocarían.
            self._bloquear("cotejo:esquema")
            self._db.execute(ESQUEMA)

    def _bloquear(self, clave: str) -> None:
        """Bloqueo entre procesos hasta el final de la transacción."""
        self._db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (clave,)
        )

    def guardar(self, nota: Nota) -> int:
        visto = _utc(nota.visto_en)
        declarada = nota.fecha_declarada and nota.fecha_declarada.isoformat()
        with self._db.transaction():
            # Por URL, antes de leer la última versión.
            self._bloquear(nota.url)
            ultima = self._db.execute(
                "SELECT id, hash FROM notas WHERE url = %s ORDER BY id DESC LIMIT 1",
                (nota.url,),
            ).fetchone()
            if ultima and ultima[1] == nota.hash:
                return ultima[0]
            (id,) = self._db.execute(
                "INSERT INTO notas (url, fuente, titulo, texto, autor,"
                " fecha_declarada, visto_en, hash, titulo_plegado, texto_plegado)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (nota.url, nota.fuente, nota.titulo, nota.texto, nota.autor,
                 declarada, visto, nota.hash,
                 nota.titulo.casefold(), nota.texto.casefold()),
            ).fetchone()
            self._db.execute(
                "INSERT INTO visitas (url, primera, ultima) VALUES (%s, %s, %s)"
                " ON CONFLICT (url) DO UPDATE"
                " SET ultima = greatest(visitas.ultima, excluded.ultima)",
                (nota.url, visto, visto),
            )
        return id

    def versiones(self, url: str) -> list[Nota]:
        filas = self._db.execute(
            "SELECT url, fuente, titulo, texto, autor, fecha_declarada, visto_en, hash"
            " FROM notas WHERE url = %s ORDER BY id",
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
                visto_en=_utc(visto),
                hash=h,
            )
            for url, fuente, titulo, texto, autor, declarada, visto, h in filas
        ]

    def id_ultima(self, url: str) -> int | None:
        fila = self._db.execute(
            "SELECT id FROM notas WHERE url = %s ORDER BY id DESC LIMIT 1", (url,)
        ).fetchone()
        return fila and fila[0]

    def por_hash(self, h: str) -> int | None:
        fila = self._db.execute(
            "SELECT id FROM notas WHERE hash = %s ORDER BY visto_en, id LIMIT 1", (h,)
        ).fetchone()
        return fila and fila[0]

    def enlazar(self, id: int, original_id: int, tipo: str, puntaje: float) -> None:
        self._db.execute(
            "INSERT INTO enlaces (id, original_id, tipo, puntaje)"
            " VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO UPDATE SET"
            " original_id = excluded.original_id, tipo = excluded.tipo,"
            " puntaje = excluded.puntaje",
            (id, original_id, tipo, puntaje),
        )

    def guardar_vector(self, id: int, vector: list[float]) -> None:
        # pgvector guarda precisión simple: de sobra para comparar por coseno.
        self._db.execute(
            "UPDATE notas SET vector = %s::vector, modelo = %s WHERE id = %s",
            (json.dumps(vector), self._modelo, id),
        )

    def vectores_recientes(self, dias: int) -> list[tuple[int, list[float]]]:
        desde = datetime.now(timezone.utc) - timedelta(days=dias)
        filas = self._db.execute(
            "SELECT id, vector::real[] FROM notas"
            " WHERE vector IS NOT NULL AND modelo = %s AND visto_en >= %s"
            " ORDER BY visto_en, id",
            (self._modelo, desde),
        )
        return filas.fetchall()

    def marcar_visto(self, id: int, cuando: datetime) -> None:
        self._db.execute(
            "UPDATE visitas SET ultima = %s"
            " WHERE url = (SELECT url FROM notas WHERE id = %s)",
            (_utc(cuando), id),
        )

    def por_revisar(self, ahora: datetime) -> list[str]:
        filas = self._db.execute(
            "SELECT url FROM visitas WHERE primera > %s AND ultima <= %s"
            ' ORDER BY ultima, url COLLATE "C"',
            (_utc(ahora - timedelta(hours=48)), _utc(ahora - timedelta(hours=6))),
        )
        return [url for (url,) in filas]

    def _filas(self, texto: str, filtro: str = "") -> list[Fila]:
        buscado = texto.casefold()
        filas = self._db.execute(
            "WITH coincidentes AS (SELECT id, url FROM notas"
            " WHERE strpos(titulo_plegado, %s) > 0 OR strpos(texto_plegado, %s) > 0),"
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
            Fila(id, url, fuente, titulo, _utc(visto), *resto)
            for id, url, fuente, titulo, visto, *resto in filas
        ]

    def buscar(self, texto: str) -> list[Fila]:
        return self._filas(texto, "WHERE n.id IN (SELECT id FROM coincidentes)")

    def historia(self, texto: str) -> list[Fila]:
        return self._filas(texto)

    def registrar_error(self, fuente: str, mensaje: str) -> None:
        self._db.execute(
            "INSERT INTO errores (cuando, fuente, mensaje) VALUES (%s, %s, %s)",
            (datetime.now(timezone.utc), fuente, mensaje),
        )

    def cerrar(self) -> None:
        self._db.close()

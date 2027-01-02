"""Almacén sobre SQLite."""

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cotejo.almacen.base import (
    SEGUNDOS_LECTURA, BaseAntigua, Excluida, Fila, Hoja, Lote, Medio, Miembro, NotaTema,
    Recibo, Resultado, SinBase, SinVectores, guardable, revisar_tablas,
)
from cotejo.embeddings import modelo_actual
from cotejo.exclusion import clave
from cotejo.extracto import extracto_plegado
from cotejo.modelos import Nota, leer_fecha_declarada
from cotejo.analisis.tipos import (
    Afirmacion, Ausencia, Comparacion, Edicion, Extraccion,
)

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
    modelo TEXT,
    del_archivo INTEGER NOT NULL DEFAULT 0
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
CREATE TABLE IF NOT EXISTS temas (
    id INTEGER PRIMARY KEY REFERENCES notas (id),
    historia INTEGER NOT NULL REFERENCES notas (id),
    puntaje REAL,
    asignada_en TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS temas_historia ON temas (historia);
-- Sin REFERENCES: lo sellado debe sobrevivir al borrado de una nota, y a quien
-- cambie la base a mano lo delata `verificar`.
CREATE TABLE IF NOT EXISTS lotes (
    lote INTEGER PRIMARY KEY,
    anterior TEXT,
    raiz TEXT NOT NULL,
    hojas INTEGER NOT NULL,
    sellado_en TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hojas (
    id INTEGER PRIMARY KEY,
    lote INTEGER NOT NULL,
    posicion INTEGER NOT NULL,
    hoja TEXT NOT NULL,
    UNIQUE (lote, posicion)
);
CREATE TABLE IF NOT EXISTS anclajes (
    hash TEXT PRIMARY KEY,
    lote INTEGER NOT NULL,
    recibo BLOB NOT NULL,
    enviado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ausencias (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL,
    estado INTEGER NOT NULL,
    primera TEXT NOT NULL,
    ultima TEXT NOT NULL,
    veces INTEGER NOT NULL,
    vuelta TEXT
);
-- Una sola ausencia abierta por dirección.
CREATE UNIQUE INDEX IF NOT EXISTS ausencias_abierta ON ausencias (url)
    WHERE vuelta IS NULL;
CREATE TABLE IF NOT EXISTS extracciones (
    nota INTEGER PRIMARY KEY REFERENCES notas (id),
    modelo TEXT NOT NULL,
    cuando TEXT NOT NULL,
    afirmaciones TEXT NOT NULL,
    fallos INTEGER NOT NULL,
    tokens_entrada INTEGER NOT NULL,
    tokens_cache INTEGER NOT NULL,
    tokens_salida INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS comparaciones (
    historia INTEGER PRIMARY KEY REFERENCES notas (id),
    notas TEXT NOT NULL,
    disputas TEXT NOT NULL,
    modelo TEXT,
    cuando TEXT,
    fallidas TEXT NOT NULL,
    fallos INTEGER NOT NULL
);
-- Sin la dirección en claro: ver `cotejo.exclusion`.
CREATE TABLE IF NOT EXISTS exclusiones (
    clave TEXT PRIMARY KEY,
    cuando TEXT NOT NULL
);
"""
COLUMNAS = "url, fuente, titulo, texto, autor, fecha_declarada, visto_en, hash"
# De una `notas n` y su enlace `e`, los datos de una Fila.
FILA = (
    "n.id, n.url, n.fuente, n.titulo, instante(n.visto_en), e.original_id, e.tipo,"
    " (SELECT count(*) FROM notas v WHERE v.url = n.url AND v.id <= n.id),"
    " (SELECT count(*) FROM notas v WHERE v.url = n.url),"
    " (SELECT min(v.id) FROM notas v WHERE v.url = n.url)"
)
CON_ENLACE = "LEFT JOIN enlaces e ON e.id = n.id"
SELLADA = "EXISTS (SELECT 1 FROM hojas WHERE hojas.id = notas.id)"


def _utc(fecha: datetime) -> str:
    """Formato fijo en UTC: el orden del texto es el orden en el tiempo."""
    return fecha.astimezone(timezone.utc).isoformat(timespec="microseconds")


# Fuera de aquí, al pasarla a otra zona horaria podría no caber en `datetime`.
PRIMERA = datetime(1, 1, 2, tzinfo=timezone.utc)
ULTIMA = datetime(9999, 12, 30, tzinfo=timezone.utc)


def _instante(texto: str) -> str | None:
    """La fecha como la escribe `_utc`; None si no se puede leer o no lleva zona."""
    try:
        fecha = datetime.fromisoformat(texto)
        return _utc(fecha) if fecha.tzinfo and PRIMERA <= fecha <= ULTIMA else None
    except (TypeError, ValueError, OverflowError):
        return None


def _fecha(instante: str | None) -> datetime | None:
    return instante and datetime.fromisoformat(instante)


def _donde(buscado: str, titulo: bytes, texto: bytes) -> int:
    """1 si lo buscado está en el título, 2 si en el extracto, 0 si en ninguno."""
    # En bytes: así un texto que no es UTF-8 no hace fallar la consulta.
    if buscado in titulo.decode("utf-8", "surrogateescape").casefold():
        return 1
    return 2 * (buscado in extracto_plegado(texto.decode("utf-8", "surrogateescape")))


def _nota(fila: tuple) -> Nota:
    """De las COLUMNAS a una Nota."""
    url, fuente, titulo, texto, autor, declarada, visto, h = fila
    if _instante(visto) is None:
        raise ValueError("visto_en ilegible")
    return Nota(
        url=url,
        fuente=fuente,
        titulo=titulo,
        texto=texto,
        autor=autor,
        fecha_declarada=leer_fecha_declarada(declarada),
        visto_en=datetime.fromisoformat(visto),
        hash=h,
    )


def _nota_legible(fila: tuple) -> Nota | None:
    try:
        return _nota(fila)
    except (TypeError, ValueError):  # una fecha que no lo es
        return None


class AlmacenSQLite:
    def __init__(
        self, ruta: str | Path, modelo: str | None = None, solo_lectura: bool = False
    ):
        self._modelo = modelo or modelo_actual()
        if solo_lectura:
            self._abrir_lectura(Path(ruta))
            return
        # Agrupar retiene el bloqueo de escritura más que los 5 s por omisión.
        self._db = sqlite3.connect(ruta, timeout=60)
        self._funciones()
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(ESQUEMA)
        if not self._tiene_archivo():
            self._db.execute(
                "ALTER TABLE notas ADD COLUMN del_archivo INTEGER NOT NULL DEFAULT 0"
            )

    def _tiene_archivo(self) -> bool:
        return any(c[1] == "del_archivo" for c in self._db.execute(
            "PRAGMA table_info(notas)"))

    def _funciones(self) -> None:
        # lower() y LIKE de SQLite solo pliegan ASCII (no "Ú").
        for nombre, cuantos, funcion in (
            ("plegar", 1, str.casefold), ("instante", 1, _instante), ("donde", 3, _donde),
        ):
            self._db.create_function(nombre, cuantos, funcion, deterministic=True)

    def _abrir_lectura(self, ruta: Path) -> None:
        if not ruta.exists():
            raise SinBase
        self._db = sqlite3.connect(
            f"{ruta.absolute().as_uri()}?mode=ro", uri=True, timeout=5
        )
        try:
            limite = time.monotonic() + SEGUNDOS_LECTURA
            self._db.set_progress_handler(lambda: time.monotonic() > limite, 10_000)
            self._funciones()
            revisar_tablas({
                nombre for (nombre,) in self._db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'")
            })
            if not self._tiene_archivo():
                raise BaseAntigua("notas.del_archivo")
        except BaseException:
            self._db.close()
            raise

    def guardar(self, nota: Nota, del_archivo: bool = False) -> int:
        visto = _utc(nota.visto_en)
        declarada = nota.fecha_declarada and nota.fecha_declarada.isoformat()
        with self._db:
            # Toma el bloqueo de escritura antes de leer la última versión.
            self._db.execute("BEGIN IMMEDIATE")
            if self.excluida(nota.url):
                raise Excluida
            ultima = self._db.execute(
                "SELECT id, hash FROM notas WHERE url = ? ORDER BY id DESC LIMIT 1",
                (nota.url,),
            ).fetchone()
            if ultima and ultima[1] == nota.hash:
                return ultima[0]
            # SQLite reutiliza el id de la última nota si se borra; el de una
            # sellada no puede pasar a otra.
            cursor = self._db.execute(
                "INSERT INTO notas (id, url, fuente, titulo, texto, autor,"
                " fecha_declarada, visto_en, hash, del_archivo) VALUES (1 + max("
                "(SELECT coalesce(max(id), 0) FROM notas),"
                " (SELECT coalesce(max(id), 0) FROM hojas)), ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (nota.url, nota.fuente, nota.titulo, nota.texto, nota.autor,
                 declarada, visto, nota.hash, del_archivo),
            )
            if del_archivo:  # sin visita anotada no se revisita
                return cursor.lastrowid
            self._db.execute(
                "INSERT INTO visitas (url, primera, ultima) VALUES (?, ?, ?)"
                " ON CONFLICT (url) DO UPDATE SET ultima = max(ultima, excluded.ultima)",
                (nota.url, visto, visto),
            )
        return cursor.lastrowid

    def excluir(self, url: str, cuando: datetime) -> list[int]:
        buscada = clave(url)
        with self._db:
            self._db.execute(
                "INSERT INTO exclusiones (clave, cuando) VALUES (?, ?)"
                " ON CONFLICT (clave) DO NOTHING",
                (buscada, _utc(cuando)),
            )
            filas = self._db.execute("SELECT id, url FROM notas ORDER BY id")
            return [id for id, otra in filas if clave(otra) == buscada]

    def readmitir(self, url: str) -> bool:
        with self._db:
            return self._db.execute(
                "DELETE FROM exclusiones WHERE clave = ?", (clave(url),)
            ).rowcount > 0

    def excluida(self, url: str) -> bool:
        return self._db.execute(
            "SELECT 1 FROM exclusiones WHERE clave = ?", (clave(url),)
        ).fetchone() is not None

    def exclusiones(self) -> list[tuple[str, datetime]]:
        filas = self._db.execute(
            "SELECT clave, cuando FROM exclusiones ORDER BY cuando, clave"
        )
        return [(hash, datetime.fromisoformat(cuando)) for hash, cuando in filas]

    def del_archivo(self, ids: list[int]) -> set[int]:
        filas = self._db.execute(
            "SELECT id FROM notas WHERE del_archivo"
            " AND id IN (SELECT value FROM json_each(?))",
            (json.dumps(ids),),
        )
        return {id for (id,) in filas}

    def versiones(self, url: str) -> list[Nota]:
        filas = self._db.execute(
            f"SELECT {COLUMNAS} FROM notas WHERE url = ? ORDER BY id",
            (url,),
        )
        return [_nota(fila) for fila in filas]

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
            " AND NOT del_archivo"
            " ORDER BY visto_en, id",
            (self._modelo, _utc(desde)),
        )
        return [(id, json.loads(vector)) for id, vector in filas]

    def sin_vector(self) -> list[int]:
        filas = self._db.execute(
            "SELECT id FROM notas WHERE (vector IS NULL OR modelo IS NOT ?)"
            " AND NOT del_archivo"
            " ORDER BY id DESC",
            (self._modelo,),
        )
        return [id for (id,) in filas]

    def texto_de(self, id: int) -> str:
        with self._tolerante():
            (texto,) = self._db.execute(
                "SELECT texto FROM notas WHERE id = ?", (id,)
            ).fetchone()
        return texto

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

    @contextmanager
    def agrupando(self, rehacer: bool):
        with self._db:
            # El bloqueo de escritura, antes de leer qué falta.
            self._db.execute("BEGIN IMMEDIATE")
            if rehacer:
                if not self._db.execute(
                    "SELECT EXISTS (SELECT 1 FROM notas"
                    " WHERE vector IS NOT NULL AND modelo = ?)",
                    (self._modelo,),
                ).fetchone()[0]:
                    raise SinVectores(self._modelo)
                self._db.execute("DELETE FROM temas")
            filas = self._db.execute(
                "SELECT n.id, min(n.id) OVER (PARTITION BY n.url), e.original_id,"
                " n.visto_en, n.vector IS NOT NULL AND n.modelo IS ?, t.historia"
                " FROM notas n LEFT JOIN enlaces e ON e.id = n.id"
                " LEFT JOIN temas t ON t.id = n.id WHERE NOT n.del_archivo"
                " ORDER BY n.visto_en, n.id",
                (self._modelo,),
            )
            yield [
                NotaTema(id, primera, original, datetime.fromisoformat(visto),
                         bool(tiene), historia)
                for id, primera, original, visto, tiene, historia in filas
            ]

    def vectores_de(self, ids: list[int]) -> dict[int, list[float]]:
        # json_each: los ids van en un solo parámetro, sean los que sean.
        filas = self._db.execute(
            "SELECT id, vector FROM notas WHERE vector IS NOT NULL AND modelo = ?"
            " AND id IN (SELECT value FROM json_each(?))",
            (self._modelo, json.dumps(ids)),
        )
        return {id: json.loads(vector) for id, vector in filas}

    def asignar_tema(
        self, id: int, historia: int, puntaje: float | None, cuando: datetime
    ) -> None:
        self._db.execute(
            "INSERT INTO temas (id, historia, puntaje, asignada_en)"
            " VALUES (?, ?, ?, ?)",
            (id, historia, puntaje, _utc(cuando)),
        )

    def miembros(self, historia: int | None = None) -> list[Miembro]:
        filtro = "" if historia is None else "WHERE t.historia = ?"
        filas = self._db.execute(
            "WITH numeradas AS (SELECT id, url, fuente, titulo, visto_en,"
            "  row_number() OVER (PARTITION BY url ORDER BY id) AS version,"
            "  count(*) OVER (PARTITION BY url) AS versiones,"
            "  min(id) OVER (PARTITION BY url) AS primera_id FROM notas)"
            " SELECT n.id, n.url, n.fuente, n.titulo, n.visto_en,"
            " e.original_id, e.tipo, n.version, n.versiones, n.primera_id,"
            " t.historia, t.puntaje, t.asignada_en"
            " FROM numeradas n JOIN temas t ON t.id = n.id"
            " LEFT JOIN enlaces e ON e.id = n.id"
            f" {filtro} ORDER BY n.visto_en, n.id",
            () if historia is None else (historia,),
        )
        return [
            Miembro(id, url, fuente, titulo, datetime.fromisoformat(visto), *resto,
                    datetime.fromisoformat(asignada))
            for id, url, fuente, titulo, visto, *resto, asignada in filas
        ]

    @contextmanager
    def sellando(self):
        with self._tolerante(), self._db:
            # El bloqueo de escritura, antes de leer qué falta.
            self._db.execute("BEGIN IMMEDIATE")
            yield

    @contextmanager
    def leyendo(self):
        with self._tolerante(), self._db:
            self._db.execute("BEGIN")
            yield

    @contextmanager
    def _tolerante(self):
        """Un texto que ya no es UTF-8 se lee igual: a esa nota la delata su hash."""
        self._db.text_factory = lambda b: b.decode("utf-8", "surrogateescape")
        try:
            yield
        finally:
            self._db.text_factory = str

    def nota(self, id: int) -> Nota | None:
        fila = self._db.execute(
            f"SELECT {COLUMNAS} FROM notas WHERE id = ?", (id,)
        ).fetchone()
        return fila and _nota(fila)

    def notas(self, selladas: bool) -> Iterator[tuple[int, Nota | None]]:
        filas = self._db.execute(
            f"SELECT id, {COLUMNAS} FROM notas"
            f" WHERE {'' if selladas else 'NOT'} {SELLADA}"
            " ORDER BY id"
        )
        for id, *fila in filas:
            yield id, _nota_legible(fila)

    def cuantas_sin_sellar(self) -> int:
        (cuantas,) = self._db.execute(
            f"SELECT count(*) FROM notas WHERE NOT {SELLADA}"
        ).fetchone()
        return cuantas

    def agregar_lote(self, lote: Lote, hojas: list[tuple[int, str]]) -> None:
        self._db.execute(
            "INSERT INTO lotes (lote, anterior, raiz, hojas, sellado_en, hash)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (lote.lote, lote.anterior, lote.raiz, lote.hojas, lote.sellado_en,
             lote.hash),
        )
        self._db.executemany(
            "INSERT INTO hojas (id, lote, posicion, hoja) VALUES (?, ?, ?, ?)",
            [(id, lote.lote, i, hoja) for i, (id, hoja) in enumerate(hojas)],
        )

    def lotes(self) -> list[Lote]:
        filas = self._db.execute(
            "SELECT lote, anterior, raiz, hojas, sellado_en, hash"
            " FROM lotes ORDER BY lote"
        )
        return [Lote(*fila) for fila in filas]

    def hojas(self, lote: int | None = None) -> Iterator[Hoja]:
        filtro = "" if lote is None else "WHERE lote = ?"
        filas = self._db.execute(
            f"SELECT id, lote, posicion, hoja FROM hojas {filtro}"
            " ORDER BY lote, posicion",
            () if lote is None else (lote,),
        )
        return (Hoja(*fila) for fila in filas)

    def hoja_de(self, id: int) -> Hoja | None:
        fila = self._db.execute(
            "SELECT id, lote, posicion, hoja FROM hojas WHERE id = ?", (id,)
        ).fetchone()
        return fila and Hoja(*fila)

    def guardar_recibo(self, recibo: Recibo) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO anclajes (hash, lote, recibo, enviado_en)"
                " VALUES (?, ?, ?, ?)"
                " ON CONFLICT (hash) DO UPDATE SET recibo = excluded.recibo",
                (recibo.hash, recibo.lote, recibo.recibo, recibo.enviado_en),
            )

    def recibos(self) -> list[Recibo]:
        filas = self._db.execute(
            "SELECT hash, lote, recibo, enviado_en FROM anclajes ORDER BY lote, hash"
        )
        return [Recibo(*fila) for fila in filas]

    def pagina(
        self, texto: str = "", *, fuente: str | None = None, antiguas: bool = False,
        limite: int = 20, desde: int = 0,
    ) -> tuple[list[Resultado], int]:
        buscado = texto.casefold()
        donde, filtros, valores = "0", [], []
        if buscado:
            donde = "donde(?, CAST(titulo AS BLOB), CAST(texto AS BLOB))"
            filtros.append("donde > 0")
            valores.append(buscado)
        if fuente is not None:
            filtros.append("fuente = ?")
            valores.append(fuente)
        filtro = "WHERE " + " AND ".join(filtros) if filtros else ""
        orden = "ASC" if antiguas else "DESC"
        filas = self._db.execute(
            # MATERIALIZED: que `donde` no se calcule dos veces.
            f"WITH todas AS MATERIALIZED (SELECT id, fuente, del_archivo,"
            " instante(visto_en) AS visto,"
            f" {donde} AS donde FROM notas),"
            f" coincidentes AS (SELECT * FROM todas {filtro}),"
            " tramo AS (SELECT * FROM coincidentes"
            f" ORDER BY del_archivo, visto IS NULL, visto {orden}, id {orden}"
            " LIMIT ? OFFSET ?)"
            f" SELECT {FILA}, n.texto, t.donde = 1,"
            " (SELECT count(*) FROM coincidentes)"
            f" FROM tramo t JOIN notas n ON n.id = t.id {CON_ENLACE}"
            f" ORDER BY t.del_archivo, t.visto IS NULL, t.visto {orden}, n.id {orden}",
            (*valores, limite, desde),
        ).fetchall()
        total = filas[0][-1] if filas else 0
        return [
            Resultado(id, url, medio, titulo, _fecha(visto), *resto,
                      bool(hallado))
            for id, url, medio, titulo, visto, *resto, hallado, _ in filas
        ], total

    def _filas_de(self, resto: str, valores: tuple) -> list[Fila]:
        filas = self._db.execute(
            f"SELECT {FILA} FROM notas n {CON_ENLACE} {resto}", valores
        )
        return [
            Fila(id, url, fuente, titulo, _fecha(visto), *otros)
            for id, url, fuente, titulo, visto, *otros in filas
        ]

    def fila(self, id: int) -> Fila | None:
        return next(iter(self._filas_de("WHERE n.id = ?", (id,))), None)

    def derivadas(self, id: int, limite: int) -> list[Fila]:
        return self._filas_de(
            "WHERE e.original_id = ? ORDER BY instante(n.visto_en) IS NULL,"
            " instante(n.visto_en), n.id LIMIT ?", (id, limite)
        )

    def versiones_de(self, id: int) -> list[tuple[int, Nota | None]]:
        filas = self._db.execute(
            f"SELECT id, {COLUMNAS} FROM notas"
            " WHERE url = (SELECT url FROM notas WHERE id = ?) ORDER BY id",
            (id,),
        )
        return [(id, _nota_legible(fila)) for id, *fila in filas]

    def medios(self) -> list[Medio]:
        filas = self._db.execute(
            "SELECT fuente, count(DISTINCT url), count(*),"
            " min(instante(visto_en)), max(instante(visto_en))"
            " FROM notas GROUP BY fuente"
        )
        return [
            Medio(nombre, notas, versiones, _fecha(primera), _fecha(ultima))
            for nombre, notas, versiones, primera, ultima in filas
        ]

    def historias_recientes(
        self, min_fuentes: int, antes: tuple[int, datetime] | None, limite: int
    ) -> list[tuple[int, datetime]]:
        corte, valores = "", [min_fuentes]
        if antes is not None:
            corte = "AND (ultima, t.historia) < (?, ?)"
            valores += [_utc(antes[1]), antes[0]]
        filas = self._db.execute(
            "SELECT t.historia, max(instante(n.visto_en)) AS ultima"
            " FROM temas t JOIN notas n ON n.id = t.id GROUP BY t.historia"
            f" HAVING ultima IS NOT NULL AND count(DISTINCT n.fuente) >= ? {corte}"
            " ORDER BY ultima DESC, t.historia DESC LIMIT ?",
            (*valores, limite),
        )
        return [(id, datetime.fromisoformat(ultima)) for id, ultima in filas]

    def miembros_de(self, historias: list[int]) -> list[Miembro]:
        filas = self._db.execute(
            f"SELECT {FILA}, t.historia, t.puntaje, instante(t.asignada_en)"
            f" FROM temas t JOIN notas n ON n.id = t.id {CON_ENLACE}"
            " WHERE t.historia IN (SELECT value FROM json_each(?))"
            " ORDER BY instante(n.visto_en) IS NULL, instante(n.visto_en), n.id",
            (json.dumps(historias),),
        )
        return [
            Miembro(id, url, fuente, titulo, _fecha(visto), *resto, _fecha(asignada))
            for id, url, fuente, titulo, visto, *resto, asignada in filas
        ]

    def historia_de(self, id: int) -> int | None:
        fila = self._db.execute(
            "SELECT historia FROM temas WHERE id = ?", (id,)
        ).fetchone()
        return fila and fila[0]

    def registrar_error(self, fuente: str, mensaje: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO errores (cuando, fuente, mensaje) VALUES (?, ?, ?)",
                (_utc(datetime.now(timezone.utc)), guardable(fuente), guardable(mensaje)),
            )

    def registrar_ausencia(self, url: str, estado: int, cuando: datetime) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO ausencias (url, estado, primera, ultima, veces)"
                " VALUES (?, ?, ?, ?, 1)"
                " ON CONFLICT (url) WHERE vuelta IS NULL DO UPDATE SET"
                " estado = excluded.estado, ultima = excluded.ultima,"
                " veces = ausencias.veces + 1",
                (url, estado, _utc(cuando), _utc(cuando)),
            )

    def registrar_vuelta(self, url: str, cuando: datetime) -> None:
        with self._db:
            self._db.execute(
                "UPDATE ausencias SET vuelta = ? WHERE url = ? AND vuelta IS NULL",
                (_utc(cuando), url),
            )

    def ausencias(self, fuente: str | None = None) -> list[Ausencia]:
        filtro = "" if fuente is None else "WHERE n.fuente = ?"
        filas = self._db.execute(
            "SELECT n.id, n.url, n.fuente, n.titulo, a.estado, a.primera, a.ultima,"
            " a.veces, a.vuelta FROM ausencias a JOIN notas n"
            " ON n.id = (SELECT max(id) FROM notas WHERE url = a.url)"
            f" {filtro} ORDER BY a.primera, a.id",
            () if fuente is None else (fuente,),
        )
        return [
            Ausencia(*datos, datetime.fromisoformat(primera),
                     datetime.fromisoformat(ultima), veces,
                     vuelta and datetime.fromisoformat(vuelta))
            for *datos, primera, ultima, veces, vuelta in filas
        ]

    def ediciones(self, fuente: str | None = None) -> list[Edicion]:
        filtro = "" if fuente is None else "AND fuente = ?"
        filas = self._db.execute(
            "WITH numeradas AS (SELECT id,"
            "  lag(id) OVER por_url AS anterior_id, url, fuente, titulo,"
            "  lag(titulo) OVER por_url AS titulo_anterior, visto_en,"
            "  row_number() OVER por_url AS version"
            "  FROM notas WINDOW por_url AS (PARTITION BY url ORDER BY id))"
            f" SELECT * FROM numeradas WHERE version > 1 {filtro}"
            " ORDER BY visto_en, id",
            () if fuente is None else (fuente,),
        )
        return [
            Edicion(*datos, datetime.fromisoformat(visto), version)
            for *datos, visto, version in filas
        ]

    def notas_por_medio(self) -> dict[str, int]:
        filas = self._db.execute(
            "SELECT fuente, count(DISTINCT url) FROM notas GROUP BY fuente"
        )
        return dict(filas.fetchall())

    def extracciones(self, notas: list[int]) -> dict[int, Extraccion]:
        filas = self._db.execute(
            "SELECT nota, modelo, cuando, afirmaciones, fallos, tokens_entrada,"
            " tokens_cache, tokens_salida FROM extracciones"
            " WHERE nota IN (SELECT value FROM json_each(?))",
            (json.dumps(notas),),
        )
        return {
            nota: Extraccion(
                nota, modelo, datetime.fromisoformat(cuando),
                [Afirmacion(*par) for par in json.loads(afirmaciones)], *resto,
            )
            for nota, modelo, cuando, afirmaciones, *resto in filas
        }

    def guardar_extraccion(self, extraccion: Extraccion) -> None:
        e = extraccion
        with self._db:
            self._db.execute(
                "INSERT INTO extracciones (nota, modelo, cuando, afirmaciones, fallos,"
                " tokens_entrada, tokens_cache, tokens_salida)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (nota) DO UPDATE SET modelo = excluded.modelo,"
                " cuando = excluded.cuando, afirmaciones = excluded.afirmaciones,"
                " fallos = excluded.fallos, tokens_entrada = excluded.tokens_entrada,"
                " tokens_cache = excluded.tokens_cache,"
                " tokens_salida = excluded.tokens_salida"
                " WHERE extracciones.fallos > 0",
                (e.nota, e.modelo, _utc(e.cuando),
                 json.dumps([[a.tipo, a.cita] for a in e.afirmaciones]), e.fallos,
                 e.tokens_entrada, e.tokens_cache, e.tokens_salida),
            )

    def comparacion(self, historia: int) -> Comparacion | None:
        fila = self._db.execute(
            "SELECT notas, disputas, modelo, cuando, fallidas, fallos"
            " FROM comparaciones WHERE historia = ?",
            (historia,),
        ).fetchone()
        if fila is None:
            return None
        notas, disputas, modelo, cuando, fallidas, fallos = fila
        return Comparacion(
            historia, json.loads(notas), json.loads(disputas), modelo,
            cuando and datetime.fromisoformat(cuando), json.loads(fallidas), fallos,
        )

    def guardar_comparacion(self, comparacion: Comparacion) -> None:
        c = comparacion
        with self._db:
            self._db.execute(
                "INSERT INTO comparaciones (historia, notas, disputas, modelo, cuando,"
                " fallidas, fallos) VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (historia) DO UPDATE SET notas = excluded.notas,"
                " disputas = excluded.disputas, modelo = excluded.modelo,"
                " cuando = excluded.cuando, fallidas = excluded.fallidas,"
                " fallos = excluded.fallos",
                (c.historia, json.dumps(c.notas), json.dumps(c.disputas), c.modelo,
                 c.cuando and _utc(c.cuando), json.dumps(c.fallidas), c.fallos),
            )

    def cerrar(self) -> None:
        self._db.close()

"""Almacén sobre Postgres con pgvector (extra `cotejo[postgres]`)."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import psycopg

from cotejo.almacen.base import (
    SEGUNDOS_LECTURA, TABLAS, Fila, Hoja, Lote, Medio, Miembro, NotaTema,
    Recibo, Resultado, SinVectores, guardable, revisar_tablas,
)
from cotejo.embeddings import modelo_actual
from cotejo.modelos import Nota, leer_fecha_declarada
from cotejo.analisis.tipos import (
    Afirmacion, Ausencia, Comparacion, Edicion, Extraccion,
)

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
CREATE TABLE IF NOT EXISTS temas (
    id BIGINT PRIMARY KEY REFERENCES notas (id),
    historia BIGINT NOT NULL REFERENCES notas (id),
    puntaje DOUBLE PRECISION,
    asignada_en TIMESTAMPTZ NOT NULL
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
    id BIGINT PRIMARY KEY,
    lote INTEGER NOT NULL,
    posicion INTEGER NOT NULL,
    hoja TEXT NOT NULL,
    UNIQUE (lote, posicion)
);
CREATE TABLE IF NOT EXISTS anclajes (
    hash TEXT PRIMARY KEY,
    lote INTEGER NOT NULL,
    recibo BYTEA NOT NULL,
    enviado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ausencias (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    url TEXT NOT NULL,
    estado INTEGER NOT NULL,
    primera TIMESTAMPTZ NOT NULL,
    ultima TIMESTAMPTZ NOT NULL,
    veces INTEGER NOT NULL,
    vuelta TIMESTAMPTZ
);
-- Una sola ausencia abierta por dirección.
CREATE UNIQUE INDEX IF NOT EXISTS ausencias_abierta ON ausencias (url)
    WHERE vuelta IS NULL;
CREATE TABLE IF NOT EXISTS extracciones (
    nota BIGINT PRIMARY KEY REFERENCES notas (id),
    modelo TEXT NOT NULL,
    cuando TIMESTAMPTZ NOT NULL,
    afirmaciones TEXT NOT NULL,
    fallos INTEGER NOT NULL,
    tokens_entrada INTEGER NOT NULL,
    tokens_cache INTEGER NOT NULL,
    tokens_salida INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS comparaciones (
    historia BIGINT PRIMARY KEY REFERENCES notas (id),
    notas TEXT NOT NULL,
    disputas TEXT NOT NULL,
    modelo TEXT,
    cuando TIMESTAMPTZ,
    fallidas TEXT NOT NULL,
    fallos INTEGER NOT NULL
);
"""
# Python no admite `infinity` ni años fuera de 1 a 9999: llegan como NULL. El
# margen de un día es por la zona horaria de la sesión.
COLUMNAS = (
    "url, fuente, titulo, texto, autor, fecha_declarada,"
    " CASE WHEN visto_en BETWEEN '0001-01-02 00:00:00+00'"
    " AND '9999-12-30 00:00:00+00' THEN visto_en END, hash"
)
# De una `notas n` y su enlace `e`, los datos de una Fila.
FILA = (
    "n.id, n.url, n.fuente, n.titulo, n.visto_en, e.original_id, e.tipo,"
    " (SELECT count(*) FROM notas v WHERE v.url = n.url AND v.id <= n.id),"
    " (SELECT count(*) FROM notas v WHERE v.url = n.url),"
    " (SELECT min(v.id) FROM notas v WHERE v.url = n.url)"
)
CON_ENLACE = "LEFT JOIN enlaces e ON e.id = n.id"
SELLADA = "EXISTS (SELECT 1 FROM hojas WHERE hojas.id = notas.id)"


def _utc(fecha: datetime) -> datetime:
    """En UTC; una fecha sin zona se toma como local, igual que en SQLite."""
    return fecha.astimezone(timezone.utc)


def _nota(fila: tuple) -> Nota:
    """De las COLUMNAS a una Nota."""
    url, fuente, titulo, texto, autor, declarada, visto, h = fila
    if visto is None:
        raise ValueError("visto_en fuera de rango")
    return Nota(
        url=url,
        fuente=fuente,
        titulo=titulo,
        texto=texto,
        autor=autor,
        fecha_declarada=leer_fecha_declarada(declarada),
        visto_en=_utc(visto),
        hash=h,
    )


def _nota_legible(fila: tuple) -> Nota | None:
    try:
        return _nota(fila)
    except (TypeError, ValueError):  # una fecha que no lo es
        return None


class AlmacenPostgres:
    def __init__(
        self, dsn: str, modelo: str | None = None, solo_lectura: bool = False
    ):
        self._modelo = modelo or modelo_actual()
        if solo_lectura:
            self._abrir_lectura(dsn)
            return
        # autocommit: las lecturas no dejan transacciones abiertas.
        self._db = psycopg.connect(dsn, autocommit=True, client_encoding="utf8")
        # Tras esperar un bloqueo, la siguiente consulta debe ver lo confirmado.
        self._db.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
        with self._db.transaction():
            # Dos procesos creando el esquema a la vez chocarían.
            self._bloquear("cotejo:esquema")
            self._db.execute(ESQUEMA)

    def _abrir_lectura(self, dsn: str) -> None:
        self._db = psycopg.connect(
            dsn, autocommit=True, client_encoding="utf8", connect_timeout=5
        )
        try:
            self._db.execute("SET default_transaction_read_only = on")
            self._db.execute(f"SET statement_timeout = '{SEGUNDOS_LECTURA}s'")
            revisar_tablas({
                nombre for nombre, esta in self._db.execute(
                    "SELECT t, to_regclass(t) IS NOT NULL FROM unnest(%s::text[]) t",
                    (list(TABLAS),),
                ) if esta
            })
        except BaseException:
            self._db.close()
            raise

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
            f"SELECT {COLUMNAS} FROM notas WHERE url = %s ORDER BY id",
            (url,),
        )
        return [_nota(fila) for fila in filas]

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

    def sin_vector(self) -> list[int]:
        filas = self._db.execute(
            "SELECT id FROM notas WHERE vector IS NULL"
            " OR modelo IS DISTINCT FROM %s ORDER BY id DESC",
            (self._modelo,),
        )
        return [id for (id,) in filas]

    def texto_de(self, id: int) -> str:
        (texto,) = self._db.execute(
            "SELECT texto FROM notas WHERE id = %s", (id,)
        ).fetchone()
        return texto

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

    @contextmanager
    def agrupando(self, rehacer: bool):
        with self._db.transaction():
            # Antes de leer qué falta: dos procesos no agrupan a la vez.
            self._bloquear("cotejo:agrupar")
            if rehacer:
                if not self._db.execute(
                    "SELECT EXISTS (SELECT 1 FROM notas"
                    " WHERE vector IS NOT NULL AND modelo = %s)",
                    (self._modelo,),
                ).fetchone()[0]:
                    raise SinVectores(self._modelo)
                self._db.execute("DELETE FROM temas")
            filas = self._db.execute(
                "SELECT n.id, min(n.id) OVER (PARTITION BY n.url), e.original_id,"
                " n.visto_en,"
                " n.vector IS NOT NULL AND n.modelo IS NOT DISTINCT FROM %s,"
                " t.historia"
                " FROM notas n LEFT JOIN enlaces e ON e.id = n.id"
                " LEFT JOIN temas t ON t.id = n.id ORDER BY n.visto_en, n.id",
                (self._modelo,),
            )
            yield [
                NotaTema(id, primera, original, _utc(visto), tiene, historia)
                for id, primera, original, visto, tiene, historia in filas
            ]

    def vectores_de(self, ids: list[int]) -> dict[int, list[float]]:
        filas = self._db.execute(
            "SELECT id, vector::real[] FROM notas"
            " WHERE vector IS NOT NULL AND modelo = %s AND id = ANY(%s)",
            (self._modelo, ids),
        )
        return dict(filas.fetchall())

    def asignar_tema(
        self, id: int, historia: int, puntaje: float | None, cuando: datetime
    ) -> None:
        self._db.execute(
            "INSERT INTO temas (id, historia, puntaje, asignada_en)"
            " VALUES (%s, %s, %s, %s)",
            (id, historia, puntaje, _utc(cuando)),
        )

    def miembros(self, historia: int | None = None) -> list[Miembro]:
        filtro = "" if historia is None else "WHERE t.historia = %s"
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
            Miembro(id, url, fuente, titulo, _utc(visto), *resto, _utc(asignada))
            for id, url, fuente, titulo, visto, *resto, asignada in filas
        ]

    @contextmanager
    def sellando(self):
        with self._db.transaction():
            # Antes de leer qué falta: dos procesos no sellan a la vez.
            self._bloquear("cotejo:sellar")
            yield

    @contextmanager
    def leyendo(self):
        with self._db.transaction():
            self._db.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
            )
            yield

    def nota(self, id: int) -> Nota | None:
        fila = self._db.execute(
            f"SELECT {COLUMNAS} FROM notas WHERE id = %s", (id,)
        ).fetchone()
        return fila and _nota(fila)

    def notas(self, selladas: bool) -> Iterator[tuple[int, Nota | None]]:
        # Con nombre, el cursor es del servidor: no trae todos los textos juntos.
        with self._db.cursor(name="cotejo_notas") as filas:
            filas.execute(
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
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (lote.lote, lote.anterior, lote.raiz, lote.hojas, lote.sellado_en,
             lote.hash),
        )
        with self._db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO hojas (id, lote, posicion, hoja) VALUES (%s, %s, %s, %s)",
                [(id, lote.lote, i, hoja) for i, (id, hoja) in enumerate(hojas)],
            )

    def lotes(self) -> list[Lote]:
        filas = self._db.execute(
            "SELECT lote, anterior, raiz, hojas, sellado_en, hash"
            " FROM lotes ORDER BY lote"
        )
        return [Lote(*fila) for fila in filas]

    def hojas(self, lote: int | None = None) -> Iterator[Hoja]:
        filtro = "" if lote is None else "WHERE lote = %s"
        filas = self._db.execute(
            f"SELECT id, lote, posicion, hoja FROM hojas {filtro}"
            " ORDER BY lote, posicion",
            () if lote is None else (lote,),
        )
        return (Hoja(*fila) for fila in filas)

    def hoja_de(self, id: int) -> Hoja | None:
        fila = self._db.execute(
            "SELECT id, lote, posicion, hoja FROM hojas WHERE id = %s", (id,)
        ).fetchone()
        return fila and Hoja(*fila)

    def guardar_recibo(self, recibo: Recibo) -> None:
        self._db.execute(
            "INSERT INTO anclajes (hash, lote, recibo, enviado_en)"
            " VALUES (%s, %s, %s, %s)"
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
        en_titulo, en_texto = "strpos(titulo_plegado, %s) > 0", "strpos(texto_plegado, %s) > 0"
        filtros, valores = [], []
        if buscado:
            filtros.append(f"({en_titulo} OR {en_texto})")
            valores += [buscado] * 3
        else:
            en_titulo = "FALSE"
        if fuente is not None:
            filtros.append("fuente = %s")
            valores.append(fuente)
        donde = "WHERE " + " AND ".join(filtros) if filtros else ""
        orden = "ASC" if antiguas else "DESC"
        filas = self._db.execute(
            f"WITH coincidentes AS (SELECT id, visto_en, {en_titulo} AS en_titulo"
            f" FROM notas {donde}),"
            " tramo AS (SELECT * FROM coincidentes"
            f" ORDER BY visto_en {orden}, id {orden} LIMIT %s OFFSET %s)"
            f" SELECT {FILA}, n.texto, t.en_titulo,"
            " (SELECT count(*) FROM coincidentes)"
            f" FROM tramo t JOIN notas n ON n.id = t.id {CON_ENLACE}"
            f" ORDER BY n.visto_en {orden}, n.id {orden}",
            (*valores, limite, desde),
        ).fetchall()
        total = filas[0][-1] if filas else 0
        return [
            Resultado(id, url, medio, titulo, _utc(visto), *resto,
                      bool(hallado))
            for id, url, medio, titulo, visto, *resto, hallado, _ in filas
        ], total

    def _filas_de(self, resto: str, valores: tuple) -> list[Fila]:
        filas = self._db.execute(
            f"SELECT {FILA} FROM notas n {CON_ENLACE} {resto}", valores
        )
        return [
            Fila(id, url, fuente, titulo, _utc(visto), *otros)
            for id, url, fuente, titulo, visto, *otros in filas
        ]

    def fila(self, id: int) -> Fila | None:
        return next(iter(self._filas_de("WHERE n.id = %s", (id,))), None)

    def derivadas(self, id: int, limite: int) -> list[Fila]:
        return self._filas_de(
            "WHERE e.original_id = %s ORDER BY n.visto_en, n.id LIMIT %s", (id, limite)
        )

    def versiones_de(self, id: int) -> list[tuple[int, Nota | None]]:
        filas = self._db.execute(
            f"SELECT id, {COLUMNAS} FROM notas"
            " WHERE url = (SELECT url FROM notas WHERE id = %s) ORDER BY id",
            (id,),
        )
        return [(id, _nota_legible(fila)) for id, *fila in filas]

    def medios(self) -> list[Medio]:
        filas = self._db.execute(
            "SELECT fuente, count(DISTINCT url), count(*), min(visto_en), max(visto_en)"
            " FROM notas GROUP BY fuente"
        )
        return [
            Medio(nombre, notas, versiones, _utc(primera),
                  _utc(ultima))
            for nombre, notas, versiones, primera, ultima in filas
        ]

    def historias_recientes(
        self, min_fuentes: int, antes: tuple[int, datetime] | None, limite: int
    ) -> list[tuple[int, datetime]]:
        corte, valores = "", [min_fuentes]
        if antes is not None:
            corte = "AND (max(n.visto_en), t.historia) < (%s, %s)"
            valores += [_utc(antes[1]), antes[0]]
        filas = self._db.execute(
            "SELECT t.historia, max(n.visto_en) FROM temas t JOIN notas n ON n.id = t.id"
            f" GROUP BY t.historia HAVING count(DISTINCT n.fuente) >= %s {corte}"
            " ORDER BY max(n.visto_en) DESC, t.historia DESC LIMIT %s",
            (*valores, limite),
        )
        return [(id, _utc(ultima)) for id, ultima in filas]

    def miembros_de(self, historias: list[int]) -> list[Miembro]:
        filas = self._db.execute(
            f"SELECT {FILA}, t.historia, t.puntaje, t.asignada_en"
            f" FROM temas t JOIN notas n ON n.id = t.id {CON_ENLACE}"
            " WHERE t.historia = ANY(%s) ORDER BY n.visto_en, n.id",
            (historias,),
        )
        return [
            Miembro(id, url, fuente, titulo, _utc(visto), *resto,
                    _utc(asignada))
            for id, url, fuente, titulo, visto, *resto, asignada in filas
        ]

    def historia_de(self, id: int) -> int | None:
        fila = self._db.execute(
            "SELECT historia FROM temas WHERE id = %s", (id,)
        ).fetchone()
        return fila and fila[0]

    def registrar_error(self, fuente: str, mensaje: str) -> None:
        self._db.execute(
            "INSERT INTO errores (cuando, fuente, mensaje) VALUES (%s, %s, %s)",
            (datetime.now(timezone.utc), guardable(fuente), guardable(mensaje)),
        )

    def registrar_ausencia(self, url: str, estado: int, cuando: datetime) -> None:
        self._db.execute(
            "INSERT INTO ausencias (url, estado, primera, ultima, veces)"
            " VALUES (%s, %s, %s, %s, 1)"
            " ON CONFLICT (url) WHERE vuelta IS NULL DO UPDATE SET"
            " estado = excluded.estado, ultima = excluded.ultima,"
            " veces = ausencias.veces + 1",
            (url, estado, _utc(cuando), _utc(cuando)),
        )

    def registrar_vuelta(self, url: str, cuando: datetime) -> None:
        self._db.execute(
            "UPDATE ausencias SET vuelta = %s WHERE url = %s AND vuelta IS NULL",
            (_utc(cuando), url),
        )

    def ausencias(self, fuente: str | None = None) -> list[Ausencia]:
        filtro = "" if fuente is None else "WHERE n.fuente = %s"
        filas = self._db.execute(
            "SELECT n.id, n.url, n.fuente, n.titulo, a.estado, a.primera, a.ultima,"
            " a.veces, a.vuelta FROM ausencias a JOIN notas n"
            " ON n.id = (SELECT max(id) FROM notas WHERE url = a.url)"
            f" {filtro} ORDER BY a.primera, a.id",
            () if fuente is None else (fuente,),
        )
        return [
            Ausencia(*datos, _utc(primera), _utc(ultima), veces,
                     vuelta and _utc(vuelta))
            for *datos, primera, ultima, veces, vuelta in filas
        ]

    def ediciones(self, fuente: str | None = None) -> list[Edicion]:
        filtro = "" if fuente is None else "AND fuente = %s"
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
            Edicion(*datos, _utc(visto), version) for *datos, visto, version in filas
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
            " WHERE nota = ANY(%s)",
            (notas,),
        )
        return {
            nota: Extraccion(
                nota, modelo, _utc(cuando),
                [Afirmacion(*par) for par in json.loads(afirmaciones)], *resto,
            )
            for nota, modelo, cuando, afirmaciones, *resto in filas
        }

    def guardar_extraccion(self, extraccion: Extraccion) -> None:
        e = extraccion
        self._db.execute(
            "INSERT INTO extracciones (nota, modelo, cuando, afirmaciones, fallos,"
            " tokens_entrada, tokens_cache, tokens_salida)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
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
            " FROM comparaciones WHERE historia = %s",
            (historia,),
        ).fetchone()
        if fila is None:
            return None
        notas, disputas, modelo, cuando, fallidas, fallos = fila
        return Comparacion(
            historia, json.loads(notas), json.loads(disputas), modelo,
            cuando and _utc(cuando), json.loads(fallidas), fallos,
        )

    def guardar_comparacion(self, comparacion: Comparacion) -> None:
        c = comparacion
        self._db.execute(
            "INSERT INTO comparaciones (historia, notas, disputas, modelo, cuando,"
            " fallidas, fallos) VALUES (%s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (historia) DO UPDATE SET notas = excluded.notas,"
            " disputas = excluded.disputas, modelo = excluded.modelo,"
            " cuando = excluded.cuando, fallidas = excluded.fallidas,"
            " fallos = excluded.fallos",
            (c.historia, json.dumps(c.notas), json.dumps(c.disputas), c.modelo,
             c.cuando and _utc(c.cuando), json.dumps(c.fallidas), c.fallos),
        )

    def cerrar(self) -> None:
        self._db.close()

"""Almacén sobre Postgres con pgvector (extra `cotejo[postgres]`)."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import psycopg

from cotejo.almacen.base import (
    SEGUNDOS_LECTURA, TABLAS, BaseAntigua, Excluida, Fila, Hoja, Lote, Medio, Miembro, NotaTema,
    Recibo, Resultado, SinVectores, TOPE_CONTADAS, guardable, revisar_tablas,
)
from cotejo.embeddings import modelo_actual
from cotejo.exclusion import clave
from cotejo.extracto import extracto_plegado
from cotejo.modelos import Nota, leer_fecha_declarada
from cotejo.analisis.tipos import (
    Afirmacion, Ausencia, Comparacion, Edicion, Extraccion,
)

# `vector` va sin dimensión fija: cada modelo tiene la suya. `fecha_declarada`
# es texto: conserva la zona, y una fecha sin hora sigue sin hora. Las columnas `_plegado`
# guardan `str.casefold`, para buscar igual que en SQLite sea cual sea la
# configuración regional del servidor. `extracto_plegado`
# es lo único del texto en lo que busca la web.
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
    extracto_plegado TEXT NOT NULL,
    vector vector,
    modelo TEXT,
    del_archivo BOOLEAN NOT NULL DEFAULT FALSE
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
-- Sin la dirección en claro: ver `cotejo.exclusion`.
CREATE TABLE IF NOT EXISTS exclusiones (
    clave TEXT PRIMARY KEY,
    cuando TIMESTAMPTZ NOT NULL
);
"""
# Python no admite `infinity` ni años fuera de 1 a 9999: llegan como NULL. El
# margen de un día es por la zona horaria de la sesión.
def _instante(columna: str) -> str:
    return (f"CASE WHEN {columna} BETWEEN '0001-01-02 00:00:00+00'"
            f" AND '9999-12-30 00:00:00+00' THEN {columna} END")


VISTO = _instante("n.visto_en")
COLUMNAS = (
    "url, fuente, titulo, texto, autor, fecha_declarada,"
    f" {_instante('visto_en')}, hash"
)
# Lo que hace falta para que la web aguante con millones de notas. Se crea solo si
# falta: volver a pedirlo bloquearía `notas` cada vez que se abre para escribir.
_V = _instante("visto_en")
AMPLIACION = f"""
ALTER TABLE notas ADD COLUMN IF NOT EXISTS del_archivo BOOLEAN NOT NULL DEFAULT FALSE;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX IF NOT EXISTS notas_titulo_trgm ON notas USING gin (titulo_plegado gin_trgm_ops);
CREATE INDEX IF NOT EXISTS notas_extracto_trgm ON notas USING gin (extracto_plegado gin_trgm_ops);
CREATE INDEX IF NOT EXISTS notas_recientes ON notas
    (del_archivo, (({_V}) IS NULL), ({_V}) DESC, id DESC);
CREATE INDEX IF NOT EXISTS notas_antiguas ON notas
    (del_archivo, (({_V}) IS NULL), ({_V}), id);
CREATE INDEX IF NOT EXISTS notas_medio_recientes ON notas
    (fuente, del_archivo, (({_V}) IS NULL), ({_V}) DESC, id DESC);

-- Contar por medio recorriendo `notas` no cabe en el plazo de la web: lo llevan
-- los disparadores, también si alguien cambia la base a mano.
CREATE TABLE IF NOT EXISTS resumen_medios (
    fuente TEXT PRIMARY KEY,
    notas BIGINT NOT NULL,
    versiones BIGINT NOT NULL,
    primera TIMESTAMPTZ,
    ultima TIMESTAMPTZ
);
CREATE OR REPLACE FUNCTION resumir_nota() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO resumen_medios AS r (fuente, notas, versiones, primera, ultima)
    VALUES (NEW.fuente,
            CASE WHEN EXISTS (SELECT 1 FROM notas WHERE url = NEW.url
                              AND fuente = NEW.fuente AND id < NEW.id) THEN 0 ELSE 1 END,
            1, {_instante('NEW.visto_en')}, {_instante('NEW.visto_en')})
    ON CONFLICT (fuente) DO UPDATE SET
        notas = r.notas + excluded.notas, versiones = r.versiones + 1,
        primera = least(r.primera, excluded.primera),
        ultima = greatest(r.ultima, excluded.ultima);
    RETURN NULL;
END $$;
CREATE OR REPLACE FUNCTION rehacer_resumen() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    DELETE FROM resumen_medios;
    INSERT INTO resumen_medios
        SELECT fuente, count(DISTINCT url), count(*), min({_V}), max({_V})
        FROM notas GROUP BY fuente;
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER notas_resumir AFTER INSERT ON notas
    FOR EACH ROW EXECUTE FUNCTION resumir_nota();
-- Borrar o corregir notas es raro (excluir): se recuenta todo.
CREATE OR REPLACE TRIGGER notas_rehacer
    AFTER DELETE OR TRUNCATE OR UPDATE OF url, fuente, visto_en ON notas
    FOR EACH STATEMENT EXECUTE FUNCTION rehacer_resumen();
DELETE FROM resumen_medios;
INSERT INTO resumen_medios
    SELECT fuente, count(DISTINCT url), count(*), min({_V}), max({_V})
    FROM notas GROUP BY fuente;
"""
# De una `notas n` y su enlace `e`, los datos de una Fila.
FILA = (
    f"n.id, n.url, n.fuente, n.titulo, {VISTO}, e.original_id, e.tipo,"
    " (SELECT count(*) FROM notas v WHERE v.url = n.url AND v.id <= n.id),"
    " (SELECT count(*) FROM notas v WHERE v.url = n.url),"
    " (SELECT min(v.id) FROM notas v WHERE v.url = n.url)"
)
CON_ENLACE = "LEFT JOIN enlaces e ON e.id = n.id"
SELLADA = "EXISTS (SELECT 1 FROM hojas WHERE hojas.id = notas.id)"


def _utc(fecha: datetime) -> datetime:
    """En UTC; una fecha sin zona se toma como local, igual que en SQLite."""
    return fecha.astimezone(timezone.utc)


def _fecha(instante: datetime | None) -> datetime | None:
    return instante and _utc(instante)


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
            if not self._hay_extractos():
                self._agregar_extractos()
            if not self._ampliada():
                self._db.execute(AMPLIACION)

    def _hay_extractos(self) -> bool:
        return self._db.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_attribute WHERE NOT attisdropped"
            " AND attrelid = to_regclass('notas') AND attname = 'extracto_plegado')"
        ).fetchone()[0]

    def _ampliada(self) -> bool:
        return self._db.execute(
            "SELECT to_regclass('resumen_medios') IS NOT NULL"
        ).fetchone()[0]

    def _agregar_extractos(self) -> None:
        """Para una base creada antes de que existiera la columna."""
        self._db.execute("ALTER TABLE notas ADD COLUMN extracto_plegado TEXT")
        ids = [id for (id,) in self._db.execute("SELECT id FROM notas")]
        for id in ids:  # de uno en uno: los textos juntos pueden no caber en memoria
            self._db.execute(
                "UPDATE notas SET extracto_plegado = %s WHERE id = %s",
                (extracto_plegado(self.texto_de(id)), id),
            )
        self._db.execute("ALTER TABLE notas ALTER COLUMN extracto_plegado SET NOT NULL")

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
            if not self._hay_extractos():
                raise BaseAntigua("notas.extracto_plegado")
            if not self._ampliada():
                raise BaseAntigua("resumen_medios")
        except BaseException:
            self._db.close()
            raise

    def _bloquear(self, clave: str) -> None:
        """Bloqueo entre procesos hasta el final de la transacción."""
        self._db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (clave,)
        )

    def guardar(self, nota: Nota, del_archivo: bool = False) -> int:
        visto = _utc(nota.visto_en)
        declarada = nota.fecha_declarada and nota.fecha_declarada.isoformat()
        with self._db.transaction():
            # Por URL, antes de leer la última versión.
            self._bloquear(nota.url)
            # Y por dirección excluida: o se ve aquí, o `excluir` ve esta nota.
            self._bloquear(f"cotejo:excluir:{clave(nota.url)}")
            if self.excluida(nota.url):
                raise Excluida
            ultima = self._db.execute(
                "SELECT id, hash FROM notas WHERE url = %s ORDER BY id DESC LIMIT 1",
                (nota.url,),
            ).fetchone()
            if ultima and ultima[1] == nota.hash:
                return ultima[0]
            (id,) = self._db.execute(
                "INSERT INTO notas (url, fuente, titulo, texto, autor,"
                " fecha_declarada, visto_en, hash, titulo_plegado, texto_plegado,"
                " extracto_plegado, del_archivo)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (nota.url, nota.fuente, nota.titulo, nota.texto, nota.autor,
                 declarada, visto, nota.hash,
                 nota.titulo.casefold(), nota.texto.casefold(),
                 extracto_plegado(nota.texto), del_archivo),
            ).fetchone()
            if del_archivo:  # sin visita anotada no se revisita
                return id
            self._db.execute(
                "INSERT INTO visitas (url, primera, ultima) VALUES (%s, %s, %s)"
                " ON CONFLICT (url) DO UPDATE"
                " SET ultima = greatest(visitas.ultima, excluded.ultima)",
                (nota.url, visto, visto),
            )
        return id

    def excluir(self, url: str, cuando: datetime) -> list[int]:
        buscada = clave(url)
        with self._db.transaction():
            self._bloquear(f"cotejo:excluir:{buscada}")
            self._db.execute(
                "INSERT INTO exclusiones (clave, cuando) VALUES (%s, %s)"
                " ON CONFLICT (clave) DO NOTHING",
                (buscada, _utc(cuando)),
            )
            filas = self._db.execute("SELECT id, url FROM notas ORDER BY id")
            return [id for id, otra in filas if clave(otra) == buscada]

    def readmitir(self, url: str) -> bool:
        return self._db.execute(
            "DELETE FROM exclusiones WHERE clave = %s", (clave(url),)
        ).rowcount > 0

    def excluida(self, url: str) -> bool:
        return self._db.execute(
            "SELECT 1 FROM exclusiones WHERE clave = %s", (clave(url),)
        ).fetchone() is not None

    def exclusiones(self) -> list[tuple[str, datetime]]:
        filas = self._db.execute(
            'SELECT clave, cuando FROM exclusiones ORDER BY cuando, clave COLLATE "C"'
        )
        return [(hash, _utc(cuando)) for hash, cuando in filas]

    def del_archivo(self, ids: list[int]) -> set[int]:
        filas = self._db.execute(
            "SELECT id FROM notas WHERE del_archivo AND id = ANY(%s)", (list(ids),)
        )
        return {id for (id,) in filas}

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
            " AND NOT del_archivo"
            " ORDER BY visto_en, id",
            (self._modelo, desde),
        )
        return filas.fetchall()

    def sin_vector(self) -> list[int]:
        filas = self._db.execute(
            "SELECT id FROM notas WHERE (vector IS NULL"
            " OR modelo IS DISTINCT FROM %s) AND NOT del_archivo ORDER BY id DESC",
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
                " LEFT JOIN temas t ON t.id = n.id WHERE NOT n.del_archivo"
                " ORDER BY n.visto_en, n.id",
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
        # LIKE y no `strpos`: es lo que aprovecha los índices de trigramas.
        patron = "%{}%".format(
            buscado.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        en_titulo, cuales = "FALSE", []
        filtros, valores = [], []
        if buscado:
            en_titulo, cuales = "titulo_plegado LIKE %s", [patron]
            filtros.append("(titulo_plegado LIKE %s OR extracto_plegado LIKE %s)")
            valores += [patron, patron]
        if fuente is not None:
            filtros.append("fuente = %s")
            valores.append(fuente)
        donde = "WHERE " + " AND ".join(filtros) if filtros else ""
        orden = "ASC" if antiguas else "DESC"
        if buscado:
            # Contar todo lo que coincide puede no caber en el plazo de la web.
            cuantas = (f"SELECT count(*) FROM (SELECT 1 FROM notas n {donde}"
                       f" LIMIT {TOPE_CONTADAS}) c")
            valores_cuantas = valores
        else:
            cuantas = ("SELECT coalesce(sum(versiones), 0)::bigint FROM resumen_medios"
                       + ("" if fuente is None else " WHERE fuente = %s"))
            valores_cuantas = valores
        filas = self._db.execute(
            f"WITH tramo AS (SELECT id, del_archivo, {VISTO} AS visto,"
            f" {en_titulo} AS en_titulo FROM notas n {donde}"
            f" ORDER BY del_archivo, ({VISTO}) IS NULL, {VISTO} {orden}, id {orden}"
            " LIMIT %s OFFSET %s)"
            f" SELECT {FILA}, n.texto, t.en_titulo, ({cuantas})"
            f" FROM tramo t JOIN notas n ON n.id = t.id {CON_ENLACE}"
            f" ORDER BY t.del_archivo, t.visto IS NULL, t.visto {orden}, n.id {orden}",
            (*cuales, *valores, limite, desde, *valores_cuantas),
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
        return next(iter(self._filas_de("WHERE n.id = %s", (id,))), None)

    def derivadas(self, id: int, limite: int) -> list[Fila]:
        return self._filas_de(
            f"WHERE e.original_id = %s ORDER BY {VISTO}, n.id LIMIT %s", (id, limite)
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
            f"SELECT fuente, notas, versiones, {_instante('primera')},"
            f" {_instante('ultima')} FROM resumen_medios WHERE versiones > 0"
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
            corte = f"AND (max({VISTO}), t.historia) < (%s, %s)"
            valores += [_utc(antes[1]), antes[0]]
        filas = self._db.execute(
            f"SELECT t.historia, max({VISTO}) FROM temas t JOIN notas n ON n.id = t.id"
            f" GROUP BY t.historia HAVING max({VISTO}) IS NOT NULL"
            f" AND count(DISTINCT n.fuente) >= %s {corte}"
            f" ORDER BY max({VISTO}) DESC, t.historia DESC LIMIT %s",
            (*valores, limite),
        )
        return [(id, _utc(ultima)) for id, ultima in filas]

    def miembros_de(self, historias: list[int]) -> list[Miembro]:
        filas = self._db.execute(
            f"SELECT {FILA}, t.historia, t.puntaje, {_instante('t.asignada_en')}"
            f" FROM temas t JOIN notas n ON n.id = t.id {CON_ENLACE}"
            f" WHERE t.historia = ANY(%s) ORDER BY {VISTO}, n.id",
            (historias,),
        )
        return [
            Miembro(id, url, fuente, titulo, _fecha(visto), *resto, _fecha(asignada))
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

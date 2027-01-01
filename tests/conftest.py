"""Fixtures compartidas.

Las pruebas del almacén corren contra SQLite y contra Postgres; las de
Postgres se saltan sin `COTEJO_TEST_PG` (un DSN `postgresql://` de una base
desechable). Cada prueba usa su propio esquema y lo borra al terminar.
"""

import os
import uuid

import pytest

from cotejo.almacen import abrir


def _esquema_temporal():
    dsn = os.environ.get("COTEJO_TEST_PG")
    if not dsn:
        pytest.skip("sin COTEJO_TEST_PG")
    import psycopg

    esquema = f"prueba_{uuid.uuid4().hex}"
    with psycopg.connect(dsn, autocommit=True) as db:
        # En public, para que borrar el esquema no se lleve la extensión.
        db.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")
        db.execute(f"CREATE SCHEMA {esquema}")
    union = "&" if "?" in dsn else "?"
    try:
        yield f"{dsn}{union}options=-csearch_path%3D{esquema}%2Cpublic"
    finally:
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute(f"DROP SCHEMA {esquema} CASCADE")


@pytest.fixture(params=["sqlite", "postgres"])
def destino(request, tmp_path):
    """Dónde está la base, como se le daría a `--db`."""
    if request.param == "sqlite":
        yield str(tmp_path / "almacen.db")
    else:
        yield from _esquema_temporal()


@pytest.fixture
def almacen(destino):
    alm = abrir(destino)
    yield alm
    alm.cerrar()

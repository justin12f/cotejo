"""Almacenamiento de notas."""

from cotejo.almacen.base import Almacen


def abrir(destino: str, *, modelo: str | None = None) -> Almacen:
    """Abre Postgres si `destino` es un DSN `postgresql://`; si no, SQLite.

    `modelo` es el de los vectores; por omisión, el de `embeddings.py`.
    """
    if destino.startswith(("postgresql://", "postgres://")):
        # Aquí dentro: quien usa SQLite no necesita psycopg.
        from cotejo.almacen.postgres import AlmacenPostgres

        return AlmacenPostgres(destino, modelo)

    from cotejo.almacen.sqlite import AlmacenSQLite

    return AlmacenSQLite(destino, modelo)

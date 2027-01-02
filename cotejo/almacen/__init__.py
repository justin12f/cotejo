"""Almacenamiento de notas."""

from cotejo.almacen.base import Almacen


def es_postgres(destino: str) -> bool:
    return destino.startswith(("postgresql://", "postgres://"))


def abrir(
    destino: str, *, modelo: str | None = None, solo_lectura: bool = False
) -> Almacen:
    """Abre Postgres si `destino` es un DSN `postgresql://`; si no, SQLite.

    `modelo` es el de los vectores; por omisión, el de `embeddings.py`.
    Con `solo_lectura` no crea ni cambia nada: ver `abrir_lectura`.
    """
    if es_postgres(destino):
        # Aquí dentro: quien usa SQLite no necesita psycopg.
        from cotejo.almacen.postgres import AlmacenPostgres

        return AlmacenPostgres(destino, modelo, solo_lectura)

    from cotejo.almacen.sqlite import AlmacenSQLite

    return AlmacenSQLite(destino, modelo, solo_lectura)


def abrir_lectura(destino: str) -> Almacen:
    """Abre una base que ya existe, sin poder escribir y con consultas limitadas.

    Lanza `SinBase` si no existe y `BaseAntigua` si le faltan tablas.
    """
    return abrir(destino, solo_lectura=True)

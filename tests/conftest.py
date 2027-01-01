"""Fixtures compartidas."""

import pytest

from cotejo.almacen.sqlite import AlmacenSQLite


# Para probar otra implementación (Postgres), agregarla a params y crearla aquí.
@pytest.fixture(params=["sqlite"])
def almacen(request):
    alm = AlmacenSQLite(":memory:")
    yield alm
    alm.cerrar()

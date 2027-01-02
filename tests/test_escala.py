"""Lo que Postgres hace para aguantar muchas notas no cambia lo que se ve."""

from datetime import datetime, timedelta, timezone

from cotejo.modelos import Nota

AHORA = datetime(2027, 1, 2, tzinfo=timezone.utc)


def _guardar(almacen, url, fuente="Medio", titulo="Título", horas=0, texto="cuerpo"):
    return almacen.guardar(Nota(
        url=url, fuente=fuente, titulo=titulo, texto=texto, autor=None,
        fecha_declarada=None, visto_en=AHORA + timedelta(hours=horas), hash=url + texto,
    ))


def _medios(almacen):
    return {
        m.nombre: (m.notas, m.versiones, m.primera, m.ultima) for m in almacen.medios()
    }


def test_los_medios_se_cuentan_al_guardar_y_al_borrar(almacen):
    _guardar(almacen, "https://a.mx/1")
    _guardar(almacen, "https://a.mx/1", texto="otra versión", horas=2)
    _guardar(almacen, "https://a.mx/2", horas=1)
    _guardar(almacen, "https://b.mx/1", fuente="Otro")
    assert _medios(almacen) == {
        "Medio": (2, 3, AHORA, AHORA + timedelta(hours=2)),
        "Otro": (1, 1, AHORA, AHORA),
    }
    almacen._db.execute("DELETE FROM notas WHERE url = 'https://a.mx/1'")  # a mano
    uno = AHORA + timedelta(hours=1)
    assert _medios(almacen)["Medio"] == (1, 1, uno, uno)
    assert almacen.pagina()[1] == 2


def test_los_comodines_se_buscan_tal_cual(almacen):
    _guardar(almacen, "https://a.mx/1", titulo="Sube 5% el peso")
    _guardar(almacen, "https://a.mx/2", titulo="Sube 50 pesos")
    _guardar(almacen, "https://a.mx/3", titulo="acta a_b")
    _guardar(almacen, "https://a.mx/4", titulo="acta axb")
    _guardar(almacen, "https://a.mx/5", titulo="ruta c\\d")
    for texto, titulo in [("5%", "Sube 5% el peso"), ("a_b", "acta a_b"), ("c\\d", "ruta c\\d")]:
        filas, total = almacen.pagina(texto)
        assert [f.titulo for f in filas] == [titulo] and total == 1

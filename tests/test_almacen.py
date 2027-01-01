import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

from cotejo.almacen.base import Fila
from cotejo.almacen.sqlite import AlmacenSQLite
from cotejo.modelos import Nota

AHORA = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def nota(url="https://ejemplo.mx/a", texto="Texto de la nota", hash="h1", **cambios):
    datos = dict(
        url=url,
        fuente="Medio de prueba",
        titulo="Título",
        texto=texto,
        autor=None,
        fecha_declarada=None,
        visto_en=AHORA,
        hash=hash,
    )
    datos.update(cambios)
    return Nota(**datos)


def test_guardar_dos_veces_no_duplica(almacen):
    primero = almacen.guardar(nota())
    segundo = almacen.guardar(nota(visto_en=AHORA + timedelta(hours=1)))

    assert segundo == primero
    assert almacen.versiones("https://ejemplo.mx/a") == [nota()]


def test_texto_cambiado_crea_version_y_conserva_la_anterior(almacen):
    vieja = nota()
    nueva = nota(texto="Texto corregido", hash="h2", visto_en=AHORA + timedelta(hours=1))

    assert almacen.guardar(vieja) != almacen.guardar(nueva)
    assert almacen.versiones(vieja.url) == [vieja, nueva]


def test_volver_al_texto_anterior_crea_otra_version(almacen):
    a = nota()
    b = nota(texto="Texto corregido", hash="h2", visto_en=AHORA + timedelta(hours=1))
    a2 = nota(visto_en=AHORA + timedelta(hours=2))

    ids = [almacen.guardar(n) for n in (a, b, a2)]

    assert len(set(ids)) == 3
    assert almacen.guardar(nota(visto_en=AHORA + timedelta(hours=3))) == ids[2]
    assert almacen.versiones(a.url) == [a, b, a2]


def test_versiones_conserva_todos_los_campos_y_la_zona(almacen):
    original = nota(
        autor="Redacción",
        fecha_declarada=datetime(2026, 12, 31, 8, 0, tzinfo=timezone(timedelta(hours=-6))),
        visto_en=AHORA.replace(microsecond=123456),
    )
    almacen.guardar(original)

    [leida] = almacen.versiones(original.url)

    assert leida == original
    assert leida.visto_en.utcoffset() == timedelta(0)
    assert leida.fecha_declarada.utcoffset() == timedelta(hours=-6)


def test_versiones_de_url_desconocida(almacen):
    assert almacen.versiones("https://ejemplo.mx/nada") == []


def test_por_hash_devuelve_la_primera_vista(almacen):
    almacen.guardar(nota(url="https://ejemplo.mx/b", visto_en=AHORA + timedelta(hours=1)))
    primera = almacen.guardar(nota(url="https://ejemplo.mx/a"))

    assert almacen.por_hash("h1") == primera
    assert almacen.por_hash("otro") is None


def test_enlazar_se_refleja_en_la_fila(almacen):
    original = almacen.guardar(nota())
    copia = almacen.guardar(
        nota(url="https://ejemplo.mx/b", visto_en=AHORA + timedelta(hours=1))
    )
    almacen.enlazar(copia, original, "copia", 1.0)

    filas = almacen.buscar("nota")

    assert [(f.id, f.original_id) for f in filas] == [(original, None), (copia, original)]


def test_buscar_ordena_por_visto_en_no_por_fecha_declarada(almacen):
    tercera = almacen.guardar(
        nota(
            url="https://ejemplo.mx/c",
            visto_en=AHORA + timedelta(hours=2),
            fecha_declarada=AHORA - timedelta(days=30),
        )
    )
    primera = almacen.guardar(
        nota(url="https://ejemplo.mx/a", fecha_declarada=AHORA + timedelta(days=365))
    )
    segunda = almacen.guardar(
        nota(url="https://ejemplo.mx/b", visto_en=AHORA + timedelta(hours=1))
    )

    assert [f.id for f in almacen.buscar("nota")] == [primera, segunda, tercera]


def test_buscar_en_titulo_o_texto_sin_importar_mayusculas(almacen):
    ident = almacen.guardar(nota(titulo="Economía ÚLTIMA", texto="Sube el PESO"))
    esperada = Fila(
        ident, "https://ejemplo.mx/a", "Medio de prueba", "Economía ÚLTIMA", AHORA, None
    )

    assert almacen.buscar("última") == [esperada]
    assert almacen.buscar("peso") == [esperada]
    assert almacen.buscar("dólar") == []


def test_buscar_trata_los_comodines_como_texto(almacen):
    almacen.guardar(nota())

    assert almacen.buscar("%") == []
    assert almacen.buscar("_") == []


def test_vectores_recientes_omite_pendientes_y_viejas(almacen):
    ahora = datetime.now(timezone.utc)
    con_vector = almacen.guardar(nota(visto_en=ahora))
    almacen.guardar(nota(url="https://ejemplo.mx/pendiente", visto_en=ahora))
    vieja = almacen.guardar(
        nota(url="https://ejemplo.mx/vieja", visto_en=ahora - timedelta(days=10))
    )
    almacen.guardar_vector(con_vector, [0.5, -0.25])
    almacen.guardar_vector(vieja, [1.0, 0.0])

    assert almacen.vectores_recientes(3) == [(con_vector, [0.5, -0.25])]


def test_por_revisar_respeta_las_48_y_las_6_horas(almacen):
    casos = {
        "toca": timedelta(hours=6),
        "reciente": timedelta(hours=5, minutes=59),
        "casi-48": timedelta(hours=47, minutes=59),
        "de-48": timedelta(hours=48),
    }
    for nombre, edad in casos.items():
        almacen.guardar(nota(url=nombre, visto_en=AHORA - edad))

    assert sorted(almacen.por_revisar(AHORA)) == ["casi-48", "toca"]


def test_marcar_visto_pospone_la_revision(almacen):
    ident = almacen.guardar(nota(visto_en=AHORA - timedelta(hours=10)))
    almacen.marcar_visto(ident, AHORA - timedelta(hours=1))

    assert almacen.por_revisar(AHORA) == []
    assert almacen.por_revisar(AHORA + timedelta(hours=5)) == [nota().url]


def test_por_revisar_cuenta_desde_la_primera_version(almacen):
    almacen.guardar(nota(visto_en=AHORA - timedelta(hours=50)))
    almacen.guardar(nota(hash="h2", visto_en=AHORA - timedelta(hours=7)))

    assert almacen.por_revisar(AHORA) == []


def test_sqlite_en_archivo_persiste_notas_y_errores(tmp_path):
    ruta = tmp_path / "cotejo.db"
    alm = AlmacenSQLite(ruta)
    alm.guardar(nota())
    alm.registrar_error("Medio de prueba", "no respondió")
    alm.cerrar()

    alm = AlmacenSQLite(ruta)
    assert alm.versiones(nota().url) == [nota()]
    alm.cerrar()
    with closing(sqlite3.connect(ruta)) as db:
        errores = db.execute("SELECT fuente, mensaje FROM errores").fetchall()
    assert errores == [("Medio de prueba", "no respondió")]


def test_id_ultima_es_el_de_la_version_mas_nueva(almacen):
    assert almacen.id_ultima("https://ejemplo.mx/a") is None

    almacen.guardar(nota())
    ultima = almacen.guardar(nota(hash="h2"))
    almacen.guardar(nota(url="https://ejemplo.mx/b"))

    assert almacen.id_ultima("https://ejemplo.mx/a") == ultima

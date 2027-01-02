import sqlite3
from contextlib import closing, contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from threading import Barrier

from cotejo.almacen import abrir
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


@contextmanager
def abierto(destino, **opciones):
    alm = abrir(destino, **opciones)
    try:
        yield alm
    finally:
        alm.cerrar()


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


def test_una_fecha_declarada_sin_hora_vuelve_sin_hora(almacen):
    almacen.guardar(nota(fecha_declarada=date(2026, 12, 31)))

    [leida] = almacen.versiones(nota().url)

    assert leida.fecha_declarada == date(2026, 12, 31)
    assert type(leida.fecha_declarada) is date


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

    assert [(f.id, f.original_id, f.tipo) for f in filas] == [
        (original, None, None),
        (copia, original, "copia"),
    ]


def test_enlazar_de_nuevo_sustituye_el_enlace(almacen):
    original = almacen.guardar(nota())
    otra = almacen.guardar(nota(url="https://ejemplo.mx/b"))
    almacen.enlazar(otra, original, "copia", 1.0)
    almacen.enlazar(otra, original, "parecida", 0.95)

    assert [f.tipo for f in almacen.buscar("nota")] == [None, "parecida"]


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
        ident, "https://ejemplo.mx/a", "Medio de prueba", "Economía ÚLTIMA", AHORA, None, None,
        version=1, versiones=1, primera_id=ident,
    )

    assert almacen.buscar("última") == [esperada]
    assert almacen.buscar("peso") == [esperada]
    assert almacen.buscar("dólar") == []


def test_historia_da_todas_las_versiones_de_cada_url_que_coincide(almacen):
    a1 = almacen.guardar(nota(texto="Caso huachicol"))
    b1 = almacen.guardar(
        nota(url="https://ejemplo.mx/b", texto="Otro tema", hash="b1",
             visto_en=AHORA + timedelta(hours=1))
    )
    a2 = almacen.guardar(
        nota(texto="Ya sin la palabra", hash="h2", visto_en=AHORA + timedelta(hours=2))
    )
    a3 = almacen.guardar(
        nota(texto="HUACHICOL otra vez", hash="h3", visto_en=AHORA + timedelta(hours=3))
    )
    c1 = almacen.guardar(
        nota(url="https://ejemplo.mx/c", titulo="Huachicol", hash="c1",
             visto_en=AHORA + timedelta(minutes=90))
    )

    filas = almacen.historia("huachicol")

    assert [(f.id, f.version, f.versiones, f.primera_id) for f in filas] == [
        (a1, 1, 3, a1), (c1, 1, 1, c1), (a2, 2, 3, a1), (a3, 3, 3, a1),
    ]
    # buscar sigue dando solo las que lo contienen, con el mismo número.
    assert [(f.id, f.version) for f in almacen.buscar("huachicol")] == [
        (a1, 1), (c1, 1), (a3, 3),
    ]
    assert almacen.historia("otro")[0].id == b1
    assert almacen.historia("nada") == []


def test_historia_conserva_el_enlace(almacen):
    original = almacen.guardar(nota())
    copia = almacen.guardar(nota(url="https://ejemplo.mx/b"))
    almacen.enlazar(copia, original, "copia", 1.0)

    assert [(f.id, f.original_id, f.tipo) for f in almacen.historia("nota")] == [
        (original, None, None), (copia, original, "copia"),
    ]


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


def test_vectores_recientes_solo_los_del_modelo_actual(destino, monkeypatch):
    monkeypatch.delenv("COTEJO_MODELO", raising=False)
    ahora = datetime.now(timezone.utc)
    with abierto(destino, modelo="otro") as alm:
        ajena = alm.guardar(nota(visto_en=ahora))
        alm.guardar_vector(ajena, [1.0, 0.0, 0.0])
    with abierto(destino) as alm:  # por omisión, el de embeddings.py
        propia = alm.guardar(nota(url="https://ejemplo.mx/b", visto_en=ahora))
        alm.guardar_vector(propia, [0.0, 1.0])

        assert alm.vectores_recientes(3) == [(propia, [0.0, 1.0])]
    with abierto(destino, modelo="bge-m3") as alm:
        assert alm.vectores_recientes(3) == [(propia, [0.0, 1.0])]
    monkeypatch.setenv("COTEJO_MODELO", "otro")
    with abierto(destino) as alm:
        assert alm.vectores_recientes(3) == [(ajena, [1.0, 0.0, 0.0])]


def test_guardar_a_la_vez_no_duplica(destino):
    hilos = 8
    urls = [f"https://ejemplo.mx/{i}" for i in range(10)]
    salida = Barrier(hilos, timeout=30)

    def guardar(_):
        with abierto(destino) as alm:  # también crean el esquema a la vez
            ids = []
            for url in urls:
                salida.wait()
                ids.append(alm.guardar(nota(url=url)))
            return ids

    with ThreadPoolExecutor(hilos) as grupo:
        resultados = list(grupo.map(guardar, range(hilos)))

    assert all(r == resultados[0] for r in resultados)
    with abierto(destino) as alm:
        assert [len(alm.versiones(url)) for url in urls] == [1] * len(urls)


def test_las_fechas_vuelven_en_utc(almacen):
    local = AHORA.astimezone(timezone(timedelta(hours=-6)))
    almacen.guardar(nota(visto_en=local))

    [version] = almacen.versiones(nota().url)
    [fila] = almacen.buscar("nota")

    assert version.visto_en.utcoffset() == fila.visto_en.utcoffset() == timedelta(0)
    assert version.visto_en == fila.visto_en == AHORA


def test_buscar_pliega_como_casefold(almacen):
    almacen.guardar(nota(titulo="STRASSE"))

    assert len(almacen.buscar("straße")) == 1


def test_un_error_con_caracteres_que_la_base_no_admite_se_registra(almacen):
    almacen.registrar_error("Una\0", "https://una.mx/a\0b\ud800: fallo")

    filas = almacen._db.execute("SELECT fuente, mensaje FROM errores").fetchall()
    assert [tuple(fila) for fila in filas] == [("Una", "https://una.mx/ab?: fallo")]

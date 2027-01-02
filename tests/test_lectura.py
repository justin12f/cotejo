"""Consultas de solo lectura que usa la web."""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from cotejo.agrupar import agrupar, medios_independientes, temas_de
from cotejo.almacen import abrir, abrir_lectura
from cotejo.almacen.base import BaseAntigua, SinBase
from cotejo.modelos import Nota

AHORA = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def guardar(almacen, ruta, *, hora=0, fuente=None, titulo=None, texto=None, version=""):
    return almacen.guardar(Nota(
        url=f"https://ejemplo.mx/{ruta}",
        fuente=fuente or f"Medio {ruta}",
        titulo=titulo or f"Título {ruta}{version}",
        texto=texto or f"Texto {ruta}{version}",
        autor=None,
        fecha_declarada=None,
        visto_en=AHORA + timedelta(hours=hora),
        hash=f"{ruta}{version}",
    ))


def historia(almacen, *ids, asignada=AHORA):
    with almacen.agrupando(False):
        for id in ids:
            almacen.asignar_tema(id, ids[0], None, asignada)


# --- Abrir sin crear


def test_una_base_que_no_existe_no_se_crea(tmp_path):
    ruta = tmp_path / "nada.db"

    with pytest.raises(SinBase):
        abrir_lectura(str(ruta))

    assert list(tmp_path.iterdir()) == []


def test_un_archivo_vacio_sigue_vacio(tmp_path):
    ruta = tmp_path / "vacia.db"
    ruta.touch()

    with pytest.raises(SinBase):
        abrir_lectura(str(ruta))

    assert ruta.read_bytes() == b""


def test_un_postgres_sin_tablas_sigue_sin_tablas(destino):
    if not destino.startswith("postgresql"):
        pytest.skip("solo Postgres")
    import psycopg

    with pytest.raises(SinBase):
        abrir_lectura(destino)

    with psycopg.connect(destino) as db:
        assert db.execute("SELECT to_regclass('notas')").fetchone() == (None,)


def test_una_base_de_la_capa_1_pide_actualizarse(destino):
    almacen = abrir(destino)
    guardar(almacen, "a")
    for tabla in ("temas", "hojas", "lotes"):
        almacen._db.execute(f"DROP TABLE {tabla}")
    almacen._db.commit()
    almacen.cerrar()

    with pytest.raises(BaseAntigua):
        abrir_lectura(destino)


def test_una_base_sin_extractos_se_actualiza_al_escribir(destino):
    """Una base de Postgres anterior no los tenía guardados."""
    if not destino.startswith("postgresql"):
        pytest.skip("solo Postgres")
    almacen = abrir(destino)
    texto = "Principio A LA VISTA " + "relleno " * 100 + "final"
    ids = [guardar(almacen, f"n{i}", texto=texto) for i in range(3)]
    almacen._db.execute("ALTER TABLE notas DROP COLUMN extracto_plegado")
    almacen.cerrar()

    with pytest.raises(BaseAntigua):
        abrir_lectura(destino)
    for _ in range(2):  # la segunda vez no hay nada que hacer
        almacen = abrir(destino)
        ids.append(guardar(almacen, f"m{len(ids)}", texto=texto))
        almacen.cerrar()

    lectura = abrir_lectura(destino)
    assert {f.id for f in lectura.pagina("a la vista")[0]} == set(ids)
    assert lectura.pagina("final") == ([], 0)
    lectura.cerrar()


def test_de_lectura_no_deja_escribir(destino):
    abrir(destino).cerrar()
    almacen = abrir_lectura(destino)
    try:
        with pytest.raises(Exception, match="(?i)read-?only"):
            guardar(almacen, "a")
    finally:
        almacen.cerrar()


def test_una_ruta_con_caracteres_de_uri(tmp_path):
    ruta = str(tmp_path / "rara ?mode=rwc#%41.db")
    almacen = abrir(ruta)
    id = guardar(almacen, "a")
    almacen.cerrar()

    lectura = abrir_lectura(ruta)
    assert lectura.fila(id).titulo == "Título a"
    lectura.cerrar()


def test_una_consulta_eterna_se_corta(tmp_path, monkeypatch):
    from cotejo.almacen import sqlite

    ruta = str(tmp_path / "a.db")
    abrir(ruta).cerrar()
    monkeypatch.setattr(sqlite, "SEGUNDOS_LECTURA", 0.05)
    almacen = abrir_lectura(ruta)
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        almacen._db.execute(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n)"
            " SELECT count(*) FROM n"
        ).fetchone()
    almacen.cerrar()


# --- Notas


def test_pagina_cuenta_ordena_y_corta(almacen):
    ids = [guardar(almacen, r, hora=h) for h, r in enumerate("abcde")]

    filas, total = almacen.pagina(limite=2)
    assert ([f.id for f in filas], total) == ([ids[4], ids[3]], 5)

    filas, total = almacen.pagina(limite=2, desde=2)
    assert ([f.id for f in filas], total) == ([ids[2], ids[1]], 5)

    filas, _ = almacen.pagina(antiguas=True, limite=2)
    assert [f.id for f in filas] == ids[:2]

    assert almacen.pagina(desde=10) == ([], 0)


def test_pagina_busca_en_lo_visible_y_filtra_por_medio(almacen):
    a = guardar(almacen, "a", titulo="ÚNICA 100% nota", texto="nada")
    b = guardar(almacen, "b", hora=1, texto="una única nota y el resto escondido", fuente="Otro")
    guardar(almacen, "c", hora=2)

    filas, total = almacen.pagina("única")
    assert [(f.id, f.en_titulo) for f in filas] == [(b, False), (a, True)]
    assert total == 2
    assert [f.id for f in almacen.pagina("0%")[0]] == [a]
    assert [f.id for f in almacen.pagina("única", fuente="Otro")[0]] == [b]
    assert [f.id for f in almacen.pagina(fuente="Otro")[0]] == [b]
    assert almacen.pagina("única", fuente="otro") == ([], 0)
    assert almacen.pagina("escondido") == ([], 0)
    assert [f.id for f in almacen.buscar("escondido")] == [b]  # en la terminal, todo


def test_fila_con_versiones_y_enlace(almacen):
    original = guardar(almacen, "o")
    primera = guardar(almacen, "a", version="1", hora=1)
    segunda = guardar(almacen, "a", version="2", hora=2)
    almacen.enlazar(segunda, original, "copia", 1.0)

    fila = almacen.fila(segunda)

    assert (fila.version, fila.versiones, fila.primera_id) == (2, 2, primera)
    assert (fila.original_id, fila.tipo) == (original, "copia")
    assert almacen.fila(primera).version == 1
    assert almacen.fila(999) is None
    assert [f.id for f in almacen.derivadas(original, 10)] == [segunda]
    assert almacen.derivadas(primera, 10) == []


def test_versiones_de_da_todas_las_de_la_misma_direccion(almacen):
    primera = guardar(almacen, "a", version="1")
    guardar(almacen, "b")
    segunda = guardar(almacen, "a", version="2", hora=1)

    versiones = almacen.versiones_de(primera)

    assert [(id, n.texto) for id, n in versiones] == [
        (primera, "Texto a1"), (segunda, "Texto a2")
    ]
    assert almacen.versiones_de(segunda) == versiones
    assert almacen.versiones_de(999) == []


def test_una_version_ilegible_no_tumba_a_las_demas(almacen):
    primera = guardar(almacen, "a", version="1")
    segunda = guardar(almacen, "a", version="2")
    almacen._db.execute(
        f"UPDATE notas SET fecha_declarada = 'ayer' WHERE id = {primera}")
    almacen._db.commit()

    (_, mala), (id, buena) = almacen.versiones_de(segunda)

    assert mala is None
    assert (id, buena.texto) == (segunda, "Texto a2")


def test_medios_resume_cada_medio(almacen):
    guardar(almacen, "a", version="1", fuente="Uno")
    guardar(almacen, "a", version="2", fuente="Uno", hora=3)
    guardar(almacen, "b", fuente="Uno", hora=1)
    guardar(almacen, "c", fuente="Dos", hora=2)

    medios = {m.nombre: m for m in almacen.medios()}

    uno = medios["Uno"]
    assert (uno.notas, uno.versiones) == (2, 3)
    assert (uno.primera, uno.ultima) == (AHORA, AHORA + timedelta(hours=3))
    assert (medios["Dos"].notas, medios["Dos"].versiones) == (1, 1)


# --- Historias


def test_historias_recientes_por_ultima_nota(almacen):
    a, b, c, d, e = (guardar(almacen, r, hora=h) for h, r in enumerate("abcde"))
    historia(almacen, a, e)
    historia(almacen, b, c)
    historia(almacen, d)

    todas = almacen.historias_recientes(1, None, 10)
    assert todas == [
        (a, AHORA + timedelta(hours=4)),
        (d, AHORA + timedelta(hours=3)),
        (b, AHORA + timedelta(hours=2)),
    ]
    assert [id for id, _ in almacen.historias_recientes(2, None, 10)] == [a, b]
    assert almacen.historias_recientes(1, None, 1) == todas[:1]
    assert almacen.historias_recientes(1, todas[0], 10) == todas[1:]


def test_a_la_misma_hora_el_corte_no_salta_ni_repite(almacen):
    ids = [guardar(almacen, r) for r in "abc"]
    for id in ids:
        historia(almacen, id)

    vistas, corte = [], None
    while pagina := almacen.historias_recientes(1, corte, 1):
        corte = pagina[-1]
        vistas.append(corte[0])

    assert vistas == ids[::-1]


def test_historia_de(almacen):
    a, b, c = (guardar(almacen, r) for r in "abc")
    historia(almacen, a, b)

    assert almacen.historia_de(b) == a
    assert almacen.historia_de(c) is None


def test_temas_de_conserva_el_orden_y_omite_las_que_no_hay(almacen):
    a, b, c = (guardar(almacen, r, hora=h) for h, r in enumerate("abc"))
    version = guardar(almacen, "b", version="2", hora=5)
    historia(almacen, a, b, version)
    historia(almacen, c)

    grupos = temas_de(almacen, [c, 999, a])

    assert [(t.id, [n.id for n in t.notas]) for t in grupos] == [
        (c, [c]), (a, [a, b, version])
    ]
    assert grupos[1].notas == almacen.miembros(a)
    assert temas_de(almacen, []) == []


def test_medios_independientes_no_cuenta_copias(almacen):
    a, b, c = (guardar(almacen, r, hora=h) for h, r in enumerate("abc"))
    almacen.enlazar(b, a, "copia", 1.0)
    historia(almacen, a, b, c)

    (grupo,) = temas_de(almacen, [a])

    assert medios_independientes(grupo.notas) == ["Medio a", "Medio c"]
    assert grupo.medios == 2
    assert agrupar(almacen) == 0

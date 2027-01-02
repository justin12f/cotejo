"""Análisis sin IA: quién lo vimos primero, ediciones y desapariciones."""

from datetime import datetime, timedelta, timezone

import pytest

from cotejo import cli
from cotejo.almacen import abrir
from cotejo.analisis.historial import historial_de_medios, origen
from cotejo.modelos import Nota

AHORA = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def guardar(almacen, ruta, fuente, horas=0, historia=None, version="", titulo=None):
    id = almacen.guardar(Nota(
        url=f"https://ejemplo.mx/{ruta}",
        fuente=fuente,
        titulo=titulo or f"Título {ruta}{version}",
        texto=f"Texto {ruta}{version}",
        autor=None,
        fecha_declarada=None,
        visto_en=AHORA + timedelta(hours=horas),
        hash=f"{ruta}{version}",
    ))
    if historia is not None:
        with almacen.agrupando(False):
            almacen.asignar_tema(id, historia or id, None, AHORA)
    return id


# --- Quién lo vimos primero


def test_origen_ordena_los_medios_por_cuando_los_vimos(almacen):
    c = guardar(almacen, "c", "Tercero", horas=5, historia=0)
    a = guardar(almacen, "a", "Primero", historia=c)
    guardar(almacen, "b", "Segundo", horas=2, historia=c)
    guardar(almacen, "a2", "Primero", horas=3, historia=c)

    resultado = origen(almacen, c)

    assert resultado.historia == c
    assert resultado.medios == 3
    assert [(x.fuente, x.notas, x.independiente) for x in resultado.apariciones] == [
        ("Primero", 2, True), ("Segundo", 1, True), ("Tercero", 1, True),
    ]
    assert resultado.primera.nota.id == a
    assert [x.despues for x in resultado.apariciones] == [
        timedelta(0), timedelta(hours=2), timedelta(hours=5),
    ]


def test_origen_una_copia_no_es_independiente(almacen):
    a = guardar(almacen, "a", "Uno", historia=0)
    b = guardar(almacen, "b", "Dos", horas=1, historia=a)
    almacen.enlazar(b, a, "copia", 1.0)

    resultado = origen(almacen, a)

    assert resultado.medios == 1
    assert [x.independiente for x in resultado.apariciones] == [True, False]


def test_origen_cuenta_direcciones_y_no_versiones(almacen):
    a = guardar(almacen, "a", "Uno", historia=0)
    guardar(almacen, "a", "Uno", horas=1, historia=a, version="v2")

    assert origen(almacen, a).apariciones[0].notas == 1


def test_origen_de_una_historia_que_no_existe(almacen):
    assert origen(almacen, 99) is None


# --- Ediciones


def test_ediciones_dicen_que_version_sigue_a_cual(almacen):
    a = guardar(almacen, "a", "Uno")
    guardar(almacen, "b", "Dos", horas=1)
    a2 = guardar(almacen, "a", "Uno", horas=2, version="v2")
    a3 = guardar(almacen, "a", "Uno", horas=3, version="v3", titulo="Título av2")

    todas = almacen.ediciones()

    assert [(e.id, e.anterior_id, e.version) for e in todas] == [(a2, a, 2), (a3, a2, 3)]
    assert todas[0].visto_en == AHORA + timedelta(hours=2)
    assert todas[0].cambio_titulo and not todas[1].cambio_titulo
    assert todas[0].titulo_anterior == "Título a"
    assert almacen.ediciones("Uno") == todas
    assert almacen.ediciones("Dos") == []


# --- Desapariciones


def test_una_ausencia_se_abre_una_vez_y_se_cierra_si_vuelve(almacen):
    url = "https://ejemplo.mx/a"
    guardar(almacen, "a", "Uno")
    almacen.registrar_ausencia(url, 404, AHORA + timedelta(hours=7))
    almacen.registrar_ausencia(url, 410, AHORA + timedelta(hours=14))

    (abierta,) = almacen.ausencias()
    assert (abierta.url, abierta.fuente, abierta.titulo) == (url, "Uno", "Título a")
    assert (abierta.estado, abierta.veces) == (410, 2)
    assert abierta.primera == AHORA + timedelta(hours=7)
    assert abierta.ultima == AHORA + timedelta(hours=14)
    assert abierta.vuelta is None

    almacen.registrar_vuelta(url, AHORA + timedelta(hours=21))
    almacen.registrar_vuelta(url, AHORA + timedelta(hours=28))  # ya había vuelto
    almacen.registrar_ausencia(url, 404, AHORA + timedelta(hours=35))

    primera, segunda = almacen.ausencias("Uno")
    assert primera.vuelta == AHORA + timedelta(hours=21)
    assert (segunda.veces, segunda.vuelta) == (1, None)
    assert almacen.ausencias("Dos") == []


def test_la_ausencia_usa_la_ultima_version_y_no_se_repite(almacen):
    guardar(almacen, "a", "Uno")
    ultima = guardar(almacen, "a", "Uno", horas=1, version="v2")
    almacen.registrar_ausencia("https://ejemplo.mx/a", 404, AHORA)

    (una,) = almacen.ausencias()
    assert (una.id, una.titulo) == (ultima, "Título av2")


# --- Por medio


def test_historial_de_medios_en_orden_alfabetico(almacen):
    guardar(almacen, "z", "zeta")
    guardar(almacen, "a", "Alfa")
    guardar(almacen, "a", "Alfa", horas=1, version="v2")
    guardar(almacen, "a", "Alfa", horas=2, version="v3")
    guardar(almacen, "b", "Alfa")
    guardar(almacen, "e", "Éxito")
    almacen.registrar_ausencia("https://ejemplo.mx/a", 404, AHORA)
    almacen.registrar_ausencia("https://ejemplo.mx/b", 404, AHORA)
    almacen.registrar_vuelta("https://ejemplo.mx/b", AHORA)

    filas = historial_de_medios(almacen)

    assert [
        (m.fuente, m.notas, m.editadas, m.ediciones, m.ausentes, m.volvieron)
        for m in filas
    ] == [("Alfa", 2, 1, 2, 1, 1), ("Éxito", 1, 0, 0, 0, 0), ("zeta", 1, 0, 0, 0, 0)]


def test_base_vacia(almacen):
    assert historial_de_medios(almacen) == almacen.ediciones() == almacen.ausencias() == []


# --- Comandos


@pytest.fixture(autouse=True)
def sin_cotejo_db(monkeypatch):
    monkeypatch.delenv("COTEJO_DB", raising=False)


def correr(capsys, *argumentos):
    cli.main(list(argumentos))
    return capsys.readouterr().out


def test_comando_origen(destino, capsys):
    almacen = abrir(destino)
    a = guardar(almacen, "a", "Uno\x1b[31m", historia=0)
    guardar(almacen, "b", "Dos", horas=26, historia=a)
    almacen.cerrar()

    salida = correr(capsys, "origen", str(a), "--db", destino)

    assert "2 medios independientes" in salida
    assert salida.index("2027-01-01 12:00 UTC") < salida.index("+26 h 0 min")
    assert "no quién lo publicó primero" in salida
    assert "\x1b" not in salida
    assert correr(capsys, "origen", "99", "--db", destino) == "Sin resultados.\n"


def test_comandos_medios_y_cambios(destino, capsys):
    almacen = abrir(destino)
    a = guardar(almacen, "a", "Uno")
    a2 = guardar(almacen, "a", "Uno", horas=2, version="v2")
    almacen.registrar_ausencia("https://ejemplo.mx/a", 410, AHORA + timedelta(hours=9))
    almacen.cerrar()

    salida = correr(capsys, "medios", "--db", destino)
    assert "Uno | 1 nota | 1 editada (1 cambio) | 1 desaparecida | 0 volvieron" in salida
    assert "48 horas" in salida

    salida = correr(capsys, "cambios", "Uno", "--db", destino)
    assert f"#{a2} cambió respecto a #{a}" in salida
    assert "«Título a» → «Título av2»" in salida
    assert "respondió 410" in salida and "2027-01-01 21:00 UTC" in salida

    assert correr(capsys, "cambios", "Nadie", "--db", destino) == "Sin resultados.\n"


def test_medios_sin_notas(destino, capsys):
    assert correr(capsys, "medios", "--db", destino) == "Sin resultados.\n"

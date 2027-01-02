"""Una dirección excluida no se vuelve a pedir ni a guardar."""

from datetime import timedelta

import pytest
from test_ronda import A, B, INICIO, UNA, Web, correr, errores

from cotejo import cli
from cotejo.almacen import abrir
from cotejo.almacen.base import Excluida
from cotejo.exclusion import clave
from cotejo.modelos import Nota


@pytest.fixture
def web(monkeypatch):
    return Web(monkeypatch)


def nota(url=A, hash="h"):
    return Nota(url=url, fuente="Una", titulo="Título", texto="texto", autor=None,
                fecha_declarada=None, visto_en=INICIO, hash=hash)


def cuantas(almacen):
    return almacen.pagina()[1]


# --- Qué es la misma dirección


@pytest.mark.parametrize("otra", [
    "http://una.mx/nota/á?x=1", "https://www.una.mx/nota/á?x=1",
    "https://UNA.mx/nota/á/?x=1", "https://una.mx:443/nota/á?x=1#abajo",
    "https://una.mx/nota/%C3%A1?x=1&utm_source=rss", "https://una.mx/nota/%c3%a1/?fbclid=2&x=1",
])
def test_la_misma_direccion_escrita_de_otra_forma(otra):
    assert clave(otra) == clave("https://una.mx/nota/á?x=1")


@pytest.mark.parametrize("otra", [
    "https://una.mx/nota/b?x=1", "https://una.mx/nota/á?x=2", "https://una.mx/nota/á",
    "https://otra.mx/nota/á?x=1", "https://una.mx:8443/nota/á?x=1",
    "https://m.una.mx/nota/á?x=1",
])
def test_otra_direccion_no_se_confunde(otra):
    assert clave(otra) != clave("https://una.mx/nota/á?x=1")


@pytest.mark.parametrize("rara", ["https://[mal", "https://una.mx:x/a", "", "\udc80"])
def test_una_direccion_imposible_no_falla(rara):
    assert len(clave(rara)) == 64


# --- El almacén


def test_excluir_consultar_y_quitar(almacen):
    assert not almacen.excluida(A)
    assert almacen.excluir(A, INICIO) == []
    assert almacen.excluir(A, INICIO + timedelta(hours=1)) == []  # repetir no falla

    assert almacen.excluida("http://www.una.mx/a/?utm_source=x")
    assert not almacen.excluida(B)
    assert almacen.exclusiones() == [(clave(A), INICIO)]

    assert almacen.readmitir("http://una.mx/a") is True
    assert almacen.readmitir(A) is False
    assert not almacen.excluida(A) and almacen.exclusiones() == []


def test_excluir_dice_que_versiones_siguen_archivadas(almacen):
    primera = almacen.guardar(nota())
    segunda = almacen.guardar(nota(hash="h2"))
    otra_forma = almacen.guardar(nota("http://www.una.mx/a/"))
    almacen.guardar(nota(B))

    assert almacen.excluir(A, INICIO) == [primera, segunda, otra_forma]
    assert cuantas(almacen) == 4  # no borra nada


def test_guardar_rechaza_una_excluida(almacen):
    almacen.excluir(A, INICIO)

    with pytest.raises(Excluida):
        almacen.guardar(nota("https://www.una.mx/a"))

    assert cuantas(almacen) == 0
    assert almacen.por_revisar(INICIO + timedelta(hours=7)) == []
    assert almacen.guardar(nota(B))


def test_la_base_no_guarda_la_direccion_en_claro(almacen):
    almacen.excluir(A, INICIO)

    filas = almacen._db.execute("SELECT * FROM exclusiones").fetchall()
    assert len(filas) == 1 and "una.mx" not in repr(filas)


# --- La ronda


def test_la_ronda_no_pide_una_excluida(almacen, web):
    web.publicar(UNA, A, B)
    almacen.excluir("http://www.una.mx/a/", INICIO)

    resumen = correr(almacen, web, fuentes=[UNA])

    assert web.pedidas == [B]
    assert (resumen.nuevas, resumen.errores) == (1, 0)
    assert errores(almacen) == []


def test_una_excluida_no_gasta_intentos(almacen, web, monkeypatch):
    monkeypatch.setattr("cotejo.ronda.MAXIMO_INTENTOS", 1)
    web.publicar(UNA, A, B)
    almacen.excluir(A, INICIO)

    assert correr(almacen, web, fuentes=[UNA]).nuevas == 1


def test_la_ronda_no_revisita_una_excluida(almacen, web):
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])
    almacen.excluir(A, INICIO)
    web.pedidas.clear()

    resumen = correr(almacen, web, fuentes=[UNA], horas=7)

    assert web.pedidas == [] and resumen.errores == 0


def test_si_se_excluye_mientras_se_baja_no_se_guarda_ni_se_anota(almacen, web):
    web.publicar(UNA, A)
    bajar = web.descargar

    def bajar_y_excluir(url):
        almacen.excluir(url, INICIO)
        return bajar(url)

    web.descargar = bajar_y_excluir
    resumen = correr(almacen, web, fuentes=[UNA])

    assert (resumen.nuevas, resumen.errores) == (0, 0)
    assert cuantas(almacen) == 0 and errores(almacen) == []


def test_si_se_excluye_mientras_falla_la_descarga_no_queda_la_direccion(almacen, web):
    web.publicar(UNA, A)

    def excluir_y_fallar(url):
        almacen.excluir(url, INICIO)
        raise OSError("cortado")

    web.descargar = excluir_y_fallar
    correr(almacen, web, fuentes=[UNA])

    assert errores(almacen) == []


# --- La orden


def test_la_orden_excluir(destino, capsys):
    almacen = abrir(destino)
    id = almacen.guardar(nota())
    almacen.cerrar()

    cli.main(["excluir", "--db", destino, A, B])
    salida = capsys.readouterr().out
    assert "Excluidas: 2" in salida
    assert f"#{id}" in salida and "docs/correcciones.md" in salida

    cli.main(["excluir", "--db", destino, "--lista"])
    lista = capsys.readouterr().out
    assert clave(A) in lista and clave(B) in lista and "una.mx" not in lista

    cli.main(["excluir", "--db", destino, "--quitar", A, A])
    assert "Quitadas: 1" in capsys.readouterr().out
    almacen = abrir(destino)
    assert not almacen.excluida(A) and almacen.excluida(B)
    almacen.cerrar()


@pytest.mark.parametrize("orden", [
    [], ["una.mx/a"], ["ftp://una.mx/a"], ["https://"], ["https://[mal"],
    [A, "no es una url"], ["--lista", A], ["--lista", "--quitar"],
])
def test_excluir_mal_pedido_no_cambia_nada(tmp_path, capsys, orden):
    ruta = str(tmp_path / "a.db")
    abrir(ruta).cerrar()

    with pytest.raises(SystemExit) as salida:
        cli.main(["excluir", "--db", ruta, *orden])

    assert salida.value.code == 2
    almacen = abrir(ruta)
    assert almacen.exclusiones() == []
    almacen.cerrar()


def test_excluir_no_crea_la_base(tmp_path, capsys):
    ruta = tmp_path / "no.db"
    with pytest.raises(SystemExit):
        cli.main(["excluir", "--db", str(ruta), A])

    assert "no existe la base" in capsys.readouterr().err
    assert not ruta.exists()

from datetime import datetime, timedelta, timezone

import pytest

from cotejo import cli, descubrir
from cotejo.almacen.sqlite import AlmacenSQLite
from cotejo.modelos import Nota

AHORA = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def nota(ruta, dias, titulo, hash):
    return Nota(
        url=f"https://ejemplo.mx/{ruta}",
        fuente=f"Medio {ruta}",
        titulo=titulo,
        texto="Investigación sobre huachicol fiscal.",
        autor=None,
        fecha_declarada=None,
        visto_en=AHORA + timedelta(days=dias),
        hash=hash,
    )


@pytest.fixture
def db(tmp_path):
    ruta = tmp_path / "prueba.db"
    almacen = AlmacenSQLite(ruta)
    # Se guardan fuera de orden: manda visto_en.
    segunda = nota("b", 1, "Segunda", "h2")
    tercera = nota("c", 2, "Tercera \x1b[31mroja", "h1")
    primera = nota("a", 0, "Primera", "h1")
    almacen.guardar(segunda)
    id_tercera = almacen.guardar(tercera)
    id_primera = almacen.guardar(primera)
    almacen.enlazar(id_tercera, id_primera, "copia", 1.0)
    almacen.cerrar()
    return str(ruta)


def test_historia_sale_en_orden_de_visto_en(db, capsys):
    cli.main(["historia", "huachicol", "--db", db])

    salida = capsys.readouterr().out
    assert salida.index("Primera") < salida.index("Segunda") < salida.index("Tercera")
    for dato in ("2027-01-01 12:00 UTC", "Medio a", "https://ejemplo.mx/a"):
        assert dato in salida
    lineas = salida.splitlines()
    assert "copia o parecida de #3" in next(x for x in lineas if "Tercera" in x)
    assert salida.count("copia o parecida") == 1
    assert "\x1b" not in salida  # el título viene de la web


def test_buscar(db, capsys):
    cli.main(["buscar", "segunda", "--db", db])

    salida = capsys.readouterr().out
    assert "Segunda" in salida and "https://ejemplo.mx/b" in salida
    assert "Primera" not in salida


def test_sin_resultados(db, capsys):
    cli.main(["historia", "inexistente", "--db", db])

    assert capsys.readouterr().out == "Sin resultados.\n"


def test_ronda_imprime_el_resumen(tmp_path, monkeypatch, capsys):
    fuentes = tmp_path / "f.toml"
    fuentes.write_text('[[fuente]]\nnombre = "Una"\nrss = "https://rss.mx/feed"\n')
    enlaces = "".join(
        f"<item><link>https://nota{i}.mx/n</link></item>" for i in range(3)
    )
    monkeypatch.setattr(
        descubrir,
        "_bajar",
        lambda url: f'<rss version="2.0"><channel>{enlaces}</channel></rss>'.encode(),
    )
    parrafo = "El contrabando de combustible pasó por aduanas sin revisión. " * 6
    monkeypatch.setattr(
        cli,
        "obscura",
        lambda url: f"<html><body><article><p>{url} {parrafo}</p></article></body></html>",
    )
    monkeypatch.setattr(cli, "embeber", lambda texto: None)
    db = str(tmp_path / "r.db")

    cli.main(["ronda", "--fuentes", str(fuentes), "--db", db, "--limite", "2"])

    salida = capsys.readouterr().out
    assert "Nuevas: 2" in salida
    assert "Sin vector: 2" in salida
    assert "Errores: 0" in salida


def test_rutas_por_omision(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "fuentes.toml").write_text("fuente = []\n")

    cli.main(["ronda"])

    assert (tmp_path / "cotejo.db").exists()
    assert "Nuevas: 0" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argumentos", [[], ["ronda", "--limite", "-1"], ["ronda", "--fuentes", "no.toml"]]
)
def test_argumentos_invalidos(argumentos, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as salida:
        cli.main(argumentos)

    assert salida.value.code == 2
    assert capsys.readouterr().err

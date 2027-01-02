"""Exportar a JSONL, CSV y Atom, y comprobar lo exportado sin la base."""

import csv
import io
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

import pytest

from cotejo import cli, sello
from cotejo.almacen import abrir
from cotejo.exportar import verificador
from cotejo.exportar.escribir import escribir
from cotejo.exportar.formatos import neutralizar
from cotejo.modelos import Nota

AHORA = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
ATOM = "{http://www.w3.org/2005/Atom}"
SECRETO = "PARRAFO-QUE-NUNCA-SALE"


def nota(ruta, dias, titulo, hash, fuente=None, url=None, declarada=None):
    return Nota(
        url=url or f"https://ejemplo.mx/{ruta}",
        fuente=fuente or f"Medio {ruta}",
        titulo=titulo,
        texto=f"{SECRETO} sobre {ruta} y {hash}.",
        autor="=Autor()",
        fecha_declarada=declarada,
        visto_en=AHORA + timedelta(days=dias),
        hash=hash,
    )


@pytest.fixture(autouse=True)
def sin_cotejo_db(monkeypatch):
    monkeypatch.delenv("COTEJO_DB", raising=False)
    monkeypatch.delenv("COTEJO_MODELO", raising=False)


@pytest.fixture
def db(destino):
    """Dos medios en una historia, una edición, una maliciosa y una sin sellar."""
    almacen = abrir(destino)
    a = almacen.guardar(nota("a", 0, "Primera", "h1", declarada=date(2027, 1, 1)))
    b = almacen.guardar(nota("b", 1, '=HYPERLINK("http://x","y")', "h2"))
    almacen.guardar(
        nota("x", 1, "Mala \x1b <script>", "h3", url="javascript:alert(1)")
    )
    sello.sellar(almacen)
    editada = almacen.guardar(nota("a", 2, "Primera corregida", "h4"))
    sello.sellar(almacen)
    suelta = almacen.guardar(nota("c", 3, "Sin sellar", "h5"))
    with almacen.agrupando(False):
        for id, historia in ((a, a), (b, a), (editada, a), (suelta, suelta)):
            almacen.asignar_tema(id, historia, None, AHORA)
    almacen.cerrar()
    return destino


def exportar(db, tmp_path, que, nombre=None, *extra):
    salida = tmp_path / (nombre or f"salida.{que}")
    cli.main(["exportar", que, "--db", db, "--salida", str(salida), *extra])
    return salida


def lineas_jsonl(ruta):
    return [json.loads(x) for x in ruta.read_text(encoding="utf-8").split("\n") if x]


def test_jsonl_lleva_metadatos_hashes_y_lote_pero_nunca_el_texto(db, tmp_path):
    salida = exportar(db, tmp_path, "jsonl")

    assert SECRETO not in salida.read_text(encoding="utf-8")
    filas = lineas_jsonl(salida)
    assert [f["id"] for f in filas] == [1, 2, 3, 4, 5]
    primera, editada, suelta = filas[0], filas[3], filas[4]
    assert primera["url"] == "https://ejemplo.mx/a"
    assert primera["autor"] == "=Autor()"  # JSONL no se toca
    assert primera["fecha_declarada"] == "2027-01-01"
    assert primera["visto_en"] == "2027-01-01T12:00:00.000000+00:00"
    assert (primera["lote"], primera["posicion"], primera["estado"]) == (1, 0, "sellada")
    assert len(primera["texto_sha256"]) == len(primera["hoja"]) == 64
    assert len(primera["lote_hash"]) == len(primera["lote_raiz"]) == 64
    assert (editada["version"], editada["versiones"], editada["primera_id"]) == (2, 2, 1)
    assert (editada["lote"], editada["historia"]) == (2, 1)
    assert suelta["estado"] == "sin_sellar"
    assert suelta["lote"] is suelta["hoja"] is suelta["lote_hash"] is None
    assert "texto" not in primera


def test_la_alterada_se_dice(db, tmp_path):
    almacen = abrir(db)
    almacen._db.execute("UPDATE notas SET titulo = 'Otro' WHERE id = 2")
    if db.startswith(str(tmp_path)):
        almacen._db.commit()
    almacen.cerrar()

    filas = lineas_jsonl(exportar(db, tmp_path, "jsonl"))

    assert [f["estado"] for f in filas][:3] == ["sellada", "alterada", "sellada"]


@pytest.mark.parametrize(
    "texto", ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1", "\n=1", "  =1", "＝1"]
)
def test_neutraliza_formulas(texto):
    assert neutralizar(texto).startswith("'")


def test_no_toca_lo_inofensivo():
    assert neutralizar("Nota = 1") == "Nota = 1"
    assert neutralizar("") == ""
    assert neutralizar(-1) == -1
    assert neutralizar(None) == ""
    assert "\x00" not in neutralizar("a\x00b")


def test_csv_sin_formulas_ni_texto(db, tmp_path):
    salida = exportar(db, tmp_path, "csv")
    crudo = salida.read_bytes().decode("utf-8")

    assert SECRETO not in crudo and "\x00" not in crudo
    filas = list(csv.DictReader(io.StringIO(crudo, newline="")))
    assert len(filas) == 5
    assert filas[0]["autor"] == "'=Autor()"
    assert filas[1]["titulo"] == '\'=HYPERLINK("http://x","y")'
    assert filas[4]["lote"] == ""
    for fila in filas:
        assert not any(v.startswith(("=", "+", "-", "@")) for v in fila.values())


def test_atom(db, tmp_path):
    carpeta = tmp_path / "feeds"
    carpeta.mkdir()
    cli.main(["exportar", "atom", "--db", db, "--salida", str(carpeta)])

    for nombre in ("historias.atom", "ediciones.atom"):
        crudo = (carpeta / nombre).read_text(encoding="utf-8")
        assert SECRETO not in crudo
        raiz = ET.fromstring(crudo.encode("utf-8"))
        assert raiz.tag == ATOM + "feed"
        for campo in ("id", "title", "updated", "author"):
            assert raiz.find(ATOM + campo) is not None
        for entrada in raiz.findall(ATOM + "entry"):
            assert "javascript" not in "".join(
                e.get("href", "") for e in entrada.findall(ATOM + "link")
            )

    historias = ET.parse(carpeta / "historias.atom").findall(ATOM + "entry")
    assert [h.findtext(ATOM + "title") for h in historias] == ["Primera"]
    assert "2 medios independientes" in historias[0].findtext(ATOM + "content")
    ediciones = ET.parse(carpeta / "ediciones.atom").findall(ATOM + "entry")
    assert len(ediciones) == 1
    assert "Primera corregida" in ediciones[0].findtext(ATOM + "title")
    contenido = ediciones[0].findtext(ATOM + "content")
    assert "título" in contenido and "texto" in contenido
    assert "Primera" in contenido  # el título de antes


def test_atom_con_un_medio_y_limite(db, tmp_path):
    carpeta = tmp_path / "feeds"
    carpeta.mkdir()
    cli.main(["exportar", "atom", "--db", db, "--salida", str(carpeta),
              "--min-medios", "1", "--limite", "1"])

    historias = ET.parse(carpeta / "historias.atom").findall(ATOM + "entry")
    # La más reciente primero.
    assert [h.findtext(ATOM + "title") for h in historias] == ["Sin sellar"]


def test_no_sobrescribe_sin_pedirlo(db, tmp_path, capsys):
    salida = tmp_path / "ya.jsonl"
    salida.write_text("mio")

    with pytest.raises(SystemExit):
        exportar(db, tmp_path, "jsonl", "ya.jsonl")
    assert salida.read_text() == "mio"
    assert "--sobrescribir" in capsys.readouterr().err

    exportar(db, tmp_path, "jsonl", "ya.jsonl", "--sobrescribir")
    assert salida.read_text() != "mio"


def test_atom_no_deja_un_feed_a_medias(db, tmp_path):
    (tmp_path / "ediciones.atom").write_text("mio")

    with pytest.raises(SystemExit):
        cli.main(["exportar", "atom", "--db", db, "--salida", str(tmp_path)])

    assert not (tmp_path / "historias.atom").exists()


def test_escribir_no_deja_temporales_ni_medias(tmp_path):
    destino = tmp_path / "x"
    escribir(destino, "uno")
    with pytest.raises(FileExistsError):
        escribir(destino, "dos")
    with pytest.raises(UnicodeEncodeError):
        escribir(destino, "\udcff", sobrescribir=True)

    assert destino.read_text() == "uno"
    assert os.listdir(tmp_path) == ["x"]


def test_no_pisa_la_base(tmp_path, capsys):
    ruta = tmp_path / "base.db"
    abrir(str(ruta)).cerrar()
    antes = ruta.read_bytes()

    with pytest.raises(SystemExit):
        cli.main(["exportar", "jsonl", "--db", str(ruta), "--salida", str(ruta),
                  "--sobrescribir"])

    assert ruta.read_bytes() == antes


def test_no_crea_la_base(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.main(["exportar", "jsonl", "--db", str(tmp_path / "no.db"),
                  "--salida", str(tmp_path / "s")])

    assert os.listdir(tmp_path) == []


def test_no_exporta_una_cadena_rota(db, tmp_path, capsys):
    almacen = abrir(db)
    almacen._db.execute("UPDATE lotes SET raiz = '00' WHERE lote = 1")
    if db.startswith(str(tmp_path)):
        almacen._db.commit()
    almacen.cerrar()

    with pytest.raises(SystemExit):
        exportar(db, tmp_path, "cadena")

    assert not (tmp_path / "salida.cadena").exists()
    assert "alterados" in capsys.readouterr().err


# --- El comprobador, sin la base


@pytest.fixture
def exportado(db, tmp_path, capsys):
    cadena = exportar(db, tmp_path, "cadena", "cadena.json")
    notas = exportar(db, tmp_path, "jsonl", "notas.jsonl")
    capsys.readouterr()
    cli.main(["prueba", "2", "--db", db])
    prueba = tmp_path / "prueba.json"
    prueba.write_text(capsys.readouterr().out, encoding="utf-8")
    return cadena, notas, prueba


def comprobar(*argumentos):
    return verificador.main([str(a) for a in argumentos])


def test_comprobador_acepta_lo_exportado(exportado, capsys):
    cadena, notas, prueba = exportado
    ultimo = json.loads(cadena.read_text())["lotes"][-1]["hash"]

    assert comprobar("--cadena", cadena, "--notas", notas, "--prueba", prueba,
                     "--hash", ultimo) == 0
    salida = capsys.readouterr().out
    assert "Lotes: 2" in salida and "Sin sellar (no comprobadas): 1" in salida
    assert comprobar("--cadena", cadena) == 0
    assert comprobar("--prueba", prueba) == 0


def test_comprobador_corre_solo_sin_cotejo(exportado, tmp_path):
    cadena, notas, prueba = exportado
    copia = tmp_path / "suelto" / "verificador.py"
    copia.parent.mkdir()
    copia.write_bytes(open(verificador.__file__, "rb").read())

    # -I y -S: sin site-packages, cotejo no se puede importar.
    hecho = subprocess.run(
        [sys.executable, "-I", "-S", str(copia), "--cadena", str(cadena),
         "--notas", str(notas), "--prueba", str(prueba)],
        capture_output=True, text=True,
    )

    assert hecho.returncode == 0, hecho.stdout + hecho.stderr


def reescribir_cadena(ruta, cambio):
    datos = json.loads(ruta.read_text())
    cambio(datos)
    ruta.write_text(json.dumps(datos))


def reescribir_notas(ruta, cambio):
    filas = lineas_jsonl(ruta)
    cambio(filas)
    ruta.write_text("".join(json.dumps(f) + "\n" for f in filas), encoding="utf-8")


@pytest.mark.parametrize("cambio", [
    lambda c: c["lotes"][0].update(raiz="0" * 64),
    lambda c: c["lotes"][0].update(sellado_en="2020-01-01T00:00:00.000000+00:00"),
    lambda c: c["lotes"][1].update(anterior="0" * 64),
    lambda c: c["lotes"][0]["notas"].pop(),
    lambda c: c["lotes"][0]["notas"][0].update(hoja="0" * 64),
    lambda c: c["lotes"][0]["notas"][0].update(id=99),
    lambda c: c["lotes"].pop(0),
    lambda c: c["lotes"][0].update(lote=True),
    lambda c: c["lotes"][0].update(extra=1),
    lambda c: c.update(formato="otro"),
    lambda c: c.update(lotes=7),
])
def test_comprobador_rechaza_una_cadena_cambiada(exportado, cambio):
    cadena, notas, _ = exportado
    reescribir_cadena(cadena, cambio)

    assert comprobar("--cadena", cadena, "--notas", notas) == 1


@pytest.mark.parametrize("cambio", [
    lambda f: f[0].update(titulo="Otro"),
    lambda f: f[0].update(visto_en="2020-01-01T00:00:00.000000+00:00"),
    lambda f: f[0].update(texto_sha256="0" * 64),
    lambda f: f[0].update(hoja="0" * 64),
    lambda f: f[0].update(posicion=1),
    lambda f: f[0].update(lote=2),
    lambda f: f[0].update(lote_hash="0" * 64),
    lambda f: f[0].update(lote=None, estado="sin_sellar"),
    lambda f: f.pop(0),
    lambda f: f.append(f[0]),
    lambda f: f[0].pop("url"),
    lambda f: f[0].update(id="1"),
])
def test_comprobador_rechaza_notas_cambiadas(exportado, cambio):
    cadena, notas, _ = exportado
    reescribir_notas(notas, cambio)

    assert comprobar("--cadena", cadena, "--notas", notas) == 1


def test_comprobador_rechaza_prueba_cambiada_o_de_otra_cadena(exportado):
    cadena, _, prueba = exportado
    datos = json.loads(prueba.read_text())
    datos["nota"]["titulo"] = "Otro"
    prueba.write_text(json.dumps(datos))
    assert comprobar("--prueba", prueba) == 1
    assert comprobar("--cadena", cadena, "--prueba", prueba) == 1


def test_comprobador_rechaza_un_hash_ajeno(exportado):
    cadena, _, prueba = exportado

    assert comprobar("--cadena", cadena, "--hash", "0" * 64) == 1
    assert comprobar("--prueba", prueba, "--hash", "0" * 64) == 1


@pytest.mark.parametrize("basura", [
    "", "[", "[1]", "null", '{"a":1,"a":2}', "[" * 100_000, "\udcff",
])
def test_comprobador_no_revienta_con_basura(tmp_path, basura, capsys):
    ruta = tmp_path / "basura"
    ruta.write_bytes(basura.encode("utf-8", "surrogateescape"))

    for opcion in ("--cadena", "--prueba"):
        assert comprobar(opcion, ruta) == 1
    assert "No se pudo" in capsys.readouterr().out


def test_el_comprobador_saca_las_mismas_raices_que_sello():
    for n in range(10):
        hojas = [sello._nodo(bytes([i]), bytes([n])) for i in range(n)]
        assert verificador._raiz(hojas) == sello.raiz(hojas)


def test_comprobador_rechaza_datos_de_mas_en_la_prueba(exportado):
    prueba = exportado[2]
    datos = json.loads(prueba.read_text()) | {"extra": "sin comprobar"}
    prueba.write_text(json.dumps(datos))

    assert comprobar("--prueba", prueba) == 1


def test_un_dato_ilegible_se_dice_sin_reventar(tmp_path, capsys):
    ruta = str(tmp_path / "base.db")
    almacen = abrir(ruta)
    almacen.guardar(nota("a", 0, "Primera", "h1"))
    almacen._db.execute("UPDATE notas SET visto_en = 'ayer'")
    almacen._db.commit()
    almacen.cerrar()

    with pytest.raises(SystemExit):
        cli.main(["exportar", "jsonl", "--db", ruta,
                  "--salida", str(tmp_path / "s")])

    assert "ilegible" in capsys.readouterr().err
    assert not (tmp_path / "s").exists()


@pytest.mark.parametrize("formato, salida", [
    ("atom", "no-hay"), ("jsonl", "no-hay/notas.jsonl"),
])
def test_sin_la_carpeta_se_dice_cual_falta(db, tmp_path, capsys, formato, salida):
    with pytest.raises(SystemExit):
        cli.main(["exportar", formato, "--db", db, "--salida", str(tmp_path / salida)])

    error = capsys.readouterr().err
    assert f"no existe la carpeta {tmp_path / 'no-hay'}" in error
    assert ".tmp" not in error and "Errno" not in error


def test_si_no_se_puede_escribir_no_cita_el_temporal(db, tmp_path, capsys, monkeypatch):
    def falla(*_, **__):
        raise PermissionError(13, "Permission denied", str(tmp_path / ".x.123.tmp"))

    monkeypatch.setattr("cotejo.exportar.escribir.tempfile.mkstemp", falla)
    with pytest.raises(SystemExit):
        cli.main(["exportar", "jsonl", "--db", db, "--salida", str(tmp_path / "x")])

    error = capsys.readouterr().err
    assert str(tmp_path / "x") in error and ".tmp" not in error


def test_comprobador_pide_algo(tmp_path):
    with pytest.raises(SystemExit):
        comprobar("--notas", tmp_path / "x")

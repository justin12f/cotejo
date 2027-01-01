import json
import sys
from datetime import datetime, timedelta, timezone

import pytest

from cotejo import cli, descubrir
from cotejo.almacen import abrir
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


@pytest.fixture(autouse=True)
def sin_cotejo_db(monkeypatch):
    monkeypatch.delenv("COTEJO_DB", raising=False)


@pytest.fixture(autouse=True)
def sin_ollama(monkeypatch):
    """Ninguna prueba llama al Ollama de la máquina."""
    monkeypatch.delenv("COTEJO_MODELO", raising=False)
    monkeypatch.setattr(cli, "embeber", lambda texto: None)


@pytest.fixture
def db(destino):
    almacen = abrir(destino)
    # Se guardan fuera de orden: manda visto_en.
    segunda = nota("b", 1, "Segunda", "h2")
    tercera = nota("c", 2, "Tercera \x1b[31mroja", "h1")
    primera = nota("a", 0, "Primera", "h1")
    id_segunda = almacen.guardar(segunda)
    id_tercera = almacen.guardar(tercera)
    id_primera = almacen.guardar(primera)
    almacen.enlazar(id_tercera, id_primera, "copia", 1.0)
    almacen.enlazar(id_segunda, id_primera, "parecida", 0.95)
    almacen.cerrar()
    return destino


def test_historia_sale_en_orden_de_visto_en(db, capsys):
    cli.main(["historia", "huachicol", "--db", db])

    salida = capsys.readouterr().out
    assert salida.index("Primera") < salida.index("Segunda") < salida.index("Tercera")
    for dato in ("2027-01-01 12:00 UTC", "Medio a", "https://ejemplo.mx/a"):
        assert dato in salida
    lineas = salida.splitlines()
    assert "[copia de #3]" in next(x for x in lineas if "Tercera" in x)
    assert "[parecida a #3]" in next(x for x in lineas if "Segunda" in x)
    assert "[" not in next(x for x in lineas if "Primera" in x)
    assert "\x1b" not in salida  # el título viene de la web


def test_historia_muestra_tambien_la_version_que_ya_no_lo_dice(db, capsys):
    almacen = abrir(db)
    corregida = nota("a", 3, "Corregida", "h9")
    corregida.texto = "Ya sin la palabra."
    almacen.guardar(corregida)
    almacen.cerrar()

    cli.main(["historia", "huachicol", "--db", db])

    lineas = capsys.readouterr().out.splitlines()
    assert len(lineas) == 4
    assert lineas[0].startswith("#3 ") and lineas[0].endswith("[versión 1 de #3]")
    assert lineas[3].startswith("#4 ") and lineas[3].endswith("[versión 2 de #3]")
    assert "versión" not in lineas[1] + lineas[2]  # solo tienen una

    cli.main(["buscar", "huachicol", "--db", db])
    assert "Corregida" not in capsys.readouterr().out


def test_buscar(db, capsys):
    cli.main(["buscar", "segunda", "--db", db])

    salida = capsys.readouterr().out
    assert "Segunda" in salida and "https://ejemplo.mx/b" in salida
    assert "[parecida a #3]" in salida
    assert "Primera" not in salida


def test_cotejo_db_elige_la_base(db, monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COTEJO_DB", db)

    cli.main(["buscar", "segunda"])

    assert "Segunda" in capsys.readouterr().out
    assert not (tmp_path / "cotejo.db").exists()


def test_db_gana_a_cotejo_db(db, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("COTEJO_DB", str(tmp_path / "otra.db"))

    cli.main(["buscar", "segunda", "--db", db])

    assert "Segunda" in capsys.readouterr().out
    assert not (tmp_path / "otra.db").exists()


def test_sqlite_no_necesita_psycopg(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "psycopg", None)  # como si no estuviera
    monkeypatch.delitem(sys.modules, "cotejo.almacen.postgres", raising=False)

    cli.main(["buscar", "x", "--db", str(tmp_path / "s.db")])

    assert capsys.readouterr().out == "Sin resultados.\n"


def test_postgres_sin_psycopg_lo_explica(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "psycopg", None)
    monkeypatch.delitem(sys.modules, "cotejo.almacen.postgres", raising=False)
    monkeypatch.setenv("COTEJO_DB", "postgresql://localhost/cotejo")

    with pytest.raises(SystemExit) as salida:
        cli.main(["buscar", "x"])

    assert salida.value.code == 2
    assert "cotejo[postgres]" in capsys.readouterr().err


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
    db = str(tmp_path / "r.db")

    cli.main(["ronda", "--fuentes", str(fuentes), "--db", db, "--limite", "2"])

    salida = capsys.readouterr().out
    assert "Nuevas: 2" in salida
    assert "Sin vector: 2" in salida
    assert "Errores: 1" in salida  # Ollama: tres fallos seguidos
    assert "Selladas: 2" in salida
    assert "cotejo verificar" not in salida

    almacen = abrir(db)
    almacen._db.execute("DELETE FROM lotes")
    almacen._db.commit()
    almacen.cerrar()
    cli.main(["ronda", "--fuentes", str(fuentes), "--db", db, "--limite", "0"])

    salida = capsys.readouterr().out
    assert "Selladas: 0" in salida
    assert "cotejo verificar" in salida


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


def agrupables(destino):
    almacen = abrir(destino)
    ids = []
    for ruta, dias, vector in (("a", 0, [1.0, 0.0]), ("b", 1, [0.8, 0.6])):
        ids.append(almacen.guardar(nota(ruta, dias, f"Nota\x1b {ruta}", f"h{ruta}")))
        almacen.guardar_vector(ids[-1], vector)
    almacen.cerrar()
    return ids


def test_agrupar_temas_y_tema(destino, capsys):
    a, b = agrupables(destino)

    cli.main(["agrupar", "--db", destino])
    assert capsys.readouterr().out == "Agrupadas: 2\nSin vector: 0\n"

    cli.main(["temas", "--db", destino])
    [linea] = capsys.readouterr().out.splitlines()
    for dato in (f"#{a}", "2 medios independientes", "2 notas", "Nota a",
                 "2027-01-01 12:00 UTC", "2027-01-02 12:00 UTC"):
        assert dato in linea
    assert "\x1b" not in linea

    cli.main(["tema", str(a), "--db", destino])
    salida = capsys.readouterr().out
    cabeza, primera, segunda = salida.splitlines()
    assert "2 medios independientes" in cabeza and "automátic" in cabeza
    assert primera.startswith(f"#{a} ") and "coseno" not in primera
    assert segunda.startswith(f"#{b} ") and segunda.endswith("[coseno 0.80]")
    assert "\x1b" not in salida


def test_umbral_rehacer_y_min_medios(destino, capsys):
    a, b = agrupables(destino)
    cli.main(["agrupar", "--db", destino])
    cli.main(["agrupar", "--rehacer", "--umbral", "0.9", "--db", destino])
    capsys.readouterr()

    cli.main(["temas", "--db", destino])
    assert capsys.readouterr().out == "Sin resultados.\n"
    cli.main(["temas", "--min-medios", "1", "--db", destino])
    lineas = capsys.readouterr().out.splitlines()
    assert [x.split()[0] for x in lineas] == [f"#{a}", f"#{b}"]
    assert "1 medio independiente | 1 nota |" in lineas[0]


def test_agrupar_calcula_los_vectores_que_faltan(db, monkeypatch, capsys):
    cli.main(["agrupar", "--db", db])
    salida = capsys.readouterr().out
    assert "Agrupadas: 0" in salida and "Sin vector: 3" in salida
    assert "Ollama" in salida

    monkeypatch.setattr(cli, "embeber", lambda texto: [1.0, 0.0])
    cli.main(["agrupar", "--db", db])
    assert capsys.readouterr().out == "Agrupadas: 3\nSin vector: 0\n"


def test_rehacer_con_otro_modelo_sin_vectores_avisa_y_no_borra(
    destino, monkeypatch, capsys
):
    a, _ = agrupables(destino)
    cli.main(["agrupar", "--db", destino])
    capsys.readouterr()
    monkeypatch.setenv("COTEJO_MODELO", "otro")

    assert falla(["agrupar", "--rehacer", "--db", destino]) == 1
    aviso = capsys.readouterr().err
    assert "No se rehizo nada" in aviso and "otro" in aviso

    cli.main(["temas", "--db", destino])
    assert f"#{a} " in capsys.readouterr().out


def test_tema_que_no_existe(destino, capsys):
    cli.main(["tema", "999", "--db", destino])

    assert capsys.readouterr().out == "Sin resultados.\n"


@pytest.mark.parametrize(
    "argumentos",
    [["agrupar", "--umbral", "nan"], ["agrupar", "--umbral", "1.5"],
     ["temas", "--min-medios", "-1"], ["tema", "x"], ["tema", str(2**63)]],
)
def test_argumentos_invalidos_de_temas(argumentos, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as salida:
        cli.main(argumentos)

    assert salida.value.code == 2
    assert capsys.readouterr().err
    assert not (tmp_path / "cotejo.db").exists()


def test_sellar_verificar_prueba_y_comprobar(db, tmp_path, monkeypatch, capsys):
    cli.main(["sellar", "--db", db])
    salida = capsys.readouterr().out
    assert "Selladas: 3" in salida
    hash = salida.split()[-1]
    assert len(hash) == 64

    cli.main(["sellar", "--db", db])  # sin nada nuevo repite el hash del último
    salida = capsys.readouterr().out
    assert "Selladas: 0" in salida and hash in salida

    cli.main(["verificar", "--db", db])
    salida = capsys.readouterr().out
    assert "Sin cambios" in salida and hash in salida

    cli.main(["prueba", "2", "--db", db])
    salida = capsys.readouterr().out
    assert "\x1b" not in salida
    assert "No demuestra las fechas" in salida
    archivo = tmp_path / "prueba.json"
    archivo.write_text(salida, encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "abrir", None)  # no necesita base
    cli.main(["comprobar", str(archivo)])
    salida = capsys.readouterr().out
    assert "Prueba válida" in salida and hash in salida
    assert "https://ejemplo.mx/c" in salida and "No demuestra las fechas" in salida
    assert "\x1b" not in salida

    datos = json.loads(archivo.read_text(encoding="utf-8"))
    datos["nota"]["titulo"] = "Otro"
    archivo.write_text(json.dumps(datos))
    with pytest.raises(SystemExit) as fin:
        cli.main(["comprobar", str(archivo)])
    captura = capsys.readouterr()
    assert fin.value.code == 1
    assert "no es válida" in captura.err and captura.out == ""


def test_verificar_dice_que_notas_cambiaron(db, capsys):
    almacen = abrir(db)
    cli.main(["sellar", "--db", db])
    almacen._db.execute("UPDATE notas SET titulo = 'x' WHERE id = 2")
    almacen._db.execute("DELETE FROM enlaces")
    almacen._db.execute("DELETE FROM notas WHERE id = 1")
    almacen._db.execute("UPDATE lotes SET raiz = 'x'")
    almacen._db.commit()
    almacen.cerrar()
    capsys.readouterr()

    with pytest.raises(SystemExit) as fin:
        cli.main(["verificar", "--db", db])

    assert fin.value.code == 1
    salida = capsys.readouterr().out
    assert "Nota #2: alterada" in salida
    assert "Nota #1: borrada" in salida
    assert "Lote 1: " in salida
    assert "Sin cambios" not in salida


def falla(argumentos):
    with pytest.raises(SystemExit) as fin:
        cli.main(argumentos)
    return fin.value.code


def test_verificar_sin_nada_sellado_falla_y_avisa(db, capsys):
    assert falla(["verificar", "--db", db]) == 1

    salida = capsys.readouterr().out
    assert "Nada sellado" in salida and "Sin sellar: 3" in salida
    assert "si ya habías sellado, borraron los lotes o esta no es la base" in salida


def test_borrar_todos_los_lotes_no_pasa_por_bueno(db, capsys):
    cli.main(["sellar", "--db", db])
    almacen = abrir(db)
    for orden in ("DELETE FROM hojas", "DELETE FROM lotes",
                  "UPDATE notas SET titulo = 'x' WHERE id = 2"):
        almacen._db.execute(orden)
    almacen._db.commit()
    almacen.cerrar()

    assert falla(["verificar", "--db", db]) == 1
    assert "borraron los lotes" in capsys.readouterr().out


def test_verificar_no_crea_la_base(tmp_path, capsys):
    ruta = tmp_path / "no.db"
    assert falla(["verificar", "--db", str(ruta)]) == 1
    assert "no existe" in capsys.readouterr().err
    assert not ruta.exists()


def test_verificar_avisa_siempre_de_lo_que_no_ve(db, capsys):
    cli.main(["sellar", "--db", db])
    capsys.readouterr()
    cli.main(["verificar", "--db", db])
    salida = capsys.readouterr().out
    assert "desde cualquiera de ellos, aunque sea solo el último" in salida
    assert "--hash" in salida


def test_verificar_un_hash_publicado(db, capsys):
    cli.main(["sellar", "--db", db])
    salida = capsys.readouterr().out
    hash = salida.split()[-1]
    assert "el hash de su propio lote" in salida

    cli.main(["verificar", "--hash", hash.upper(), "--db", db])
    assert "es el del lote 1" in capsys.readouterr().out

    assert falla(["verificar", "--hash", "0" * 64, "--db", db]) == 1
    assert "no es el de ningún lote" in capsys.readouterr().out

    almacen = abrir(db)
    almacen._db.execute("UPDATE lotes SET raiz = 'x'")
    almacen._db.commit()
    almacen.cerrar()
    assert falla(["verificar", "--hash", hash, "--db", db]) == 1
    salida = capsys.readouterr().out
    assert "no se puede confirmar" in salida and "es el del lote" not in salida


def test_un_hash_mal_escrito_es_un_error_de_uso(capsys):
    assert falla(["verificar", "--hash", "abc"]) == 2


def test_la_ayuda_de_verificar_dice_que_se_sella(capsys):
    assert falla(["verificar", "--help"]) == 0
    ayuda = " ".join(capsys.readouterr().out.split())
    for campo in ("dirección", "medio", "título", "texto", "fecha declarada",
                  "cuándo se vio", "El autor no se sella"):
        assert campo in ayuda


def test_sellar_sobre_una_cadena_rota_lo_explica(db, capsys):
    cli.main(["sellar", "--db", db])
    almacen = abrir(db)
    almacen._db.execute("DELETE FROM lotes")
    almacen._db.commit()
    almacen.cerrar()
    capsys.readouterr()

    assert falla(["sellar", "--db", db]) == 1
    captura = capsys.readouterr()
    assert "No se selló" in captura.err and "lote 1" in captura.err


def test_sellar_nombra_las_notas_ilegibles(db, capsys):
    almacen = abrir(db)
    almacen._db.execute("UPDATE notas SET fecha_declarada = 'x' WHERE id = 2")
    almacen._db.commit()
    almacen.cerrar()

    cli.main(["sellar", "--db", db])

    salida = capsys.readouterr().out
    assert "Selladas: 2" in salida and "Nota #2: no se puede leer" in salida


def test_prueba_de_una_nota_sin_sellar(db, capsys):
    with pytest.raises(SystemExit) as fin:
        cli.main(["prueba", "1", "--db", db])

    assert fin.value.code == 1
    captura = capsys.readouterr()
    assert "sin sellar" in captura.err and captura.out == ""


@pytest.mark.parametrize("contenido", [None, b"{", b"\xff", b"[]"])
def test_comprobar_un_archivo_que_no_sirve(tmp_path, monkeypatch, capsys, contenido):
    monkeypatch.chdir(tmp_path)
    if contenido is not None:
        (tmp_path / "p.json").write_bytes(contenido)

    with pytest.raises(SystemExit) as fin:
        cli.main(["comprobar", "p.json"])

    assert fin.value.code == 1
    captura = capsys.readouterr()
    assert captura.err and captura.out == ""
    assert not (tmp_path / "cotejo.db").exists()

"""Web y API: solo lectura, sin textos completos y sin ejecutar nada ajeno."""

import json
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from html import unescape

import pytest

pytest.importorskip("fastapi", reason="sin el extra cotejo[web]")
pytest.importorskip("httpx2", reason="sin httpx2")

from fastapi.testclient import TestClient  # noqa: E402

from cotejo import cli  # noqa: E402
from cotejo.almacen import abrir  # noqa: E402
from cotejo.modelos import Nota  # noqa: E402
from cotejo.sello import comprobar, prueba, sellar  # noqa: E402
from cotejo.web import app as web  # noqa: E402
from cotejo.web.ajustes import Ajustes  # noqa: E402

AHORA = datetime(2027, 1, 1, 18, 5, tzinfo=timezone.utc)  # 12:05 en el centro de México
MALO = '<script>alert(1)</script><img src=x onerror="alert(2)">'
TEXTO = " ".join(f"huachicol{i}" for i in range(300))

PAGINAS = ["/", "/?medios=1", "/buscar", "/buscar?q=huachicol1", "/medios", "/metodo",
           "/comprobar"]
API = ["/api/historias", "/api/historias?medios=1", "/api/buscar",
       "/api/buscar?q=huachicol1", "/api/medios"]


def nota(ruta="a", *, hora=0, version="", **cambios):
    datos = dict(
        url=f"https://ejemplo.mx/{ruta}",
        fuente=f"Medio {ruta}",
        titulo=f"Título {ruta}{version}",
        texto=f"{ruta}{version} {TEXTO}",
        autor="Autora Secreta",
        fecha_declarada=None,
        visto_en=AHORA + timedelta(hours=hora),
        hash=f"h{ruta}{version}",
    )
    datos.update(cambios)
    return Nota(**datos)


def historia(almacen, *ids):
    with almacen.agrupando(False):
        for id in ids:
            almacen.asignar_tema(id, ids[0], None, AHORA)


def cliente(destino):
    return TestClient(web.crear(destino, Ajustes(limite=0)), raise_server_exceptions=False)


@pytest.fixture
def sitio(destino, almacen):
    """Una base con una historia de tres notas, una copia y una versión, sellada."""
    a = almacen.guardar(nota("a", fecha_declarada=date(2026, 12, 31)))
    b = almacen.guardar(nota("b", hora=1))
    a2 = almacen.guardar(nota("a", hora=2, version="2", titulo="Título corregido",
                              texto=f"a {TEXTO} Fe de erratas: eran cinco."))
    c = almacen.guardar(nota("c", hora=3))
    almacen.enlazar(b, a, "copia", 1.0)
    historia(almacen, a, b, a2, c)
    sellar(almacen)
    web_ = cliente(destino)
    web_.ids = {"a": a, "b": b, "a2": a2, "c": c}
    return web_


def texto_de(respuesta):
    """Lo que se lee en la página."""
    sin_etiquetas = re.sub(r"<[^>]*>", " ", respuesta.text)
    return " ".join(unescape(sin_etiquetas).split())


# --- Contrato con quien lo corre


def test_salud(destino):
    respuesta = cliente(destino).get("/salud")

    assert (respuesta.status_code, respuesta.json()) == (200, {"estado": "ok"})


def test_salud_no_depende_de_la_base():
    roto = cliente("postgresql://nadie@127.0.0.1:1/nada")

    assert roto.get("/salud").status_code == 200


CON_BASE = [r for r in PAGINAS + API if r not in ("/metodo", "/comprobar")]


@pytest.mark.parametrize("ruta", CON_BASE)
def test_sin_base_lo_dice_y_no_la_crea(tmp_path, ruta):
    """Una ruta mal puesta no puede pasar por un archivo vacío."""
    respuesta = cliente(str(tmp_path / "secreta.db")).get(ruta)

    assert respuesta.status_code == 503
    assert "COTEJO_DB" in texto_de(respuesta) and "secreta" not in respuesta.text
    assert "está vacío" not in texto_de(respuesta)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("ruta", ["/metodo", "/comprobar", "/salud"])
def test_lo_que_no_usa_la_base_responde_sin_ella(tmp_path, ruta):
    assert cliente(str(tmp_path / "nada.db")).get(ruta).status_code == 200


def test_un_postgres_sin_tablas_tambien_lo_dice(destino):
    if not destino.startswith("postgresql"):
        pytest.skip("solo Postgres")
    respuesta = cliente(destino).get("/")

    assert respuesta.status_code == 503 and "COTEJO_DB" in texto_de(respuesta)


@pytest.mark.parametrize("ruta", PAGINAS + API)
def test_con_la_base_vacia_responde(destino, almacen, ruta):
    assert cliente(destino).get(ruta).status_code == 200


def test_con_la_base_vacia_lo_dice(destino, almacen):
    assert "todavía está vacío" in texto_de(cliente(destino).get("/"))


def test_una_base_antigua_dice_que_hacer(tmp_path):
    ruta = str(tmp_path / "vieja.db")
    almacen = abrir(ruta)
    almacen._db.execute("DROP TABLE temas")
    almacen.cerrar()

    respuesta = cliente(ruta).get("/")

    assert respuesta.status_code == 503
    assert "versión anterior" in texto_de(respuesta)
    assert cliente(ruta).get("/api/medios").json()["error"]


def test_una_base_que_no_lo_es_no_da_detalles(tmp_path):
    ruta = tmp_path / "secreto.db"
    ruta.write_text("esto no es SQLite" * 100)

    respuesta = cliente(str(ruta)).get("/")

    assert respuesta.status_code == 503
    assert "secreto" not in respuesta.text and "Traceback" not in respuesta.text


def test_postgres_caido_no_ensena_la_conexion():
    pytest.importorskip("psycopg")
    web_ = cliente("postgresql://usuario:clave@127.0.0.1:1/base")

    for ruta in ("/", "/api/medios"):
        respuesta = web_.get(ruta)
        assert respuesta.status_code == 503
        assert not re.search("usuario|clave|127.0.0.1", respuesta.text)


def test_un_error_inesperado_no_da_detalles_y_lleva_cabeceras(sitio, monkeypatch):
    def falla(*_):
        raise RuntimeError("detalle interno")

    monkeypatch.setattr(web.vista, "medios", falla)

    for ruta in ("/medios", "/api/medios"):
        respuesta = sitio.get(ruta)
        assert respuesta.status_code == 500
        assert "interno" not in respuesta.text
        assert "default-src 'none'" in respuesta.headers["content-security-policy"]


# --- Páginas


def test_inicio_ensena_las_historias_de_varios_medios(sitio, almacen):
    sola = almacen.guardar(nota("sola", hora=9))
    historia(almacen, sola)

    inicio = sitio.get("/")
    texto = texto_de(inicio)

    assert "Título a" in texto and "Título sola" not in texto
    assert "2 medios independientes" in texto
    assert f'href="/historia/{sitio.ids["a"]}"' in inicio.text
    assert "Título sola" in texto_de(sitio.get("/?medios=1"))


def test_las_copias_no_llegan_al_inicio(sitio, almacen):
    original = almacen.guardar(nota("x", hora=5))
    copia = almacen.guardar(nota("y", hora=6))
    almacen.enlazar(copia, original, "copia", 1.0)
    historia(almacen, original, copia)

    assert "Título x" not in texto_de(sitio.get("/"))


def test_inicio_pagina_sin_repetir_ni_saltar(destino, almacen):
    for i in range(45):
        historia(almacen, almacen.guardar(nota(f"n{i}", hora=i // 10)))
    web_, ruta, vistas = cliente(destino), "/?medios=1", []

    for _ in range(3):
        respuesta = web_.get(ruta)
        vistas += re.findall(r'href="/historia/(\d+)"', respuesta.text)
        siguiente = re.search(r'href="([^"]*)" rel="next"', respuesta.text)
        ruta = siguiente and unescape(siguiente[1])

    assert ruta is None
    assert len(vistas) == len(set(vistas)) == 45


def test_historia_cronologia_y_medios(sitio):
    respuesta = sitio.get(f"/historia/{sitio.ids['a']}")
    texto = texto_de(respuesta)

    assert "2 medios independientes" in texto
    assert texto.index("12:05") < texto.index("13:05") < texto.index("14:05")
    assert f"Copia de la nota #{sitio.ids['a']}" in texto
    assert "Versión 2 de 2" in texto
    assert "puede mezclar" in texto


def test_nota_versiones_y_que_cambio(sitio):
    respuesta = sitio.get(f"/nota/{sitio.ids['a']}")
    texto = texto_de(respuesta)

    assert "Versión 1 de 2" in texto
    assert "Fe de erratas: eran cinco." in texto  # lo agregado en la 2
    assert "Título corregido" in texto
    assert "31 dic 2026" in texto  # la declarada, sin inventar hora
    assert 'href="https://ejemplo.mx/a"' in respuesta.text
    assert f'href="/historia/{sitio.ids["a"]}"' in respuesta.text
    assert f'href="/nota/{sitio.ids["b"]}"' in respuesta.text  # su copia


def test_nota_dice_si_la_alteraron_despues_de_sellarla(sitio, almacen):
    ruta = f"/nota/{sitio.ids['c']}"
    assert "cambió después de sellarla" not in texto_de(sitio.get(ruta))

    almacen._db.execute(f"UPDATE notas SET titulo = 'Otro' WHERE id = {sitio.ids['c']}")
    almacen._db.commit()

    assert "cambió después de sellarla" in texto_de(sitio.get(ruta))
    assert sitio.get(f"/api/notas/{sitio.ids['c']}").json()["sello"]["coincide"] is False
    sin_prueba = sitio.get(f"/nota/{sitio.ids['c']}/prueba.json")
    assert sin_prueba.status_code == 409


def test_nota_que_no_se_puede_leer(sitio, almacen):
    almacen._db.execute(
        f"UPDATE notas SET fecha_declarada = 'ayer' WHERE id = {sitio.ids['a']}")
    almacen._db.commit()

    respuesta = sitio.get(f"/nota/{sitio.ids['a']}")
    assert respuesta.status_code == 500
    assert "no se puede leer" in texto_de(respuesta)
    assert "no se puede leer" in texto_de(sitio.get(f"/nota/{sitio.ids['a2']}"))


def test_buscar(sitio):
    texto = texto_de(sitio.get("/buscar", params={"q": "CORREGIDO"}))
    assert "1 nota" in texto and "Título corregido" in texto

    nada = sitio.get("/buscar", params={"q": "inexistente"})
    assert nada.status_code == 200 and "Ninguna nota" in texto_de(nada)

    del_medio = texto_de(sitio.get("/buscar", params={"medio": "Medio b", "q": ""}))
    assert "Título b" in del_medio and "Título c" not in del_medio


def test_buscar_pagina_y_conserva_la_busqueda(destino, almacen):
    for i in range(45):
        almacen.guardar(nota(f"n{i}", hora=i, fuente="Uno & otro"))
    web_ = cliente(destino)
    ruta, vistas = "/buscar?q=huachicol1&medio=Uno+%26+otro&orden=antiguas", []

    while ruta:
        respuesta = web_.get(ruta)
        vistas += re.findall(r"Título (n\d+)", respuesta.text)
        siguiente = re.search(r'href="([^"]*)" rel="next"', respuesta.text)
        ruta = siguiente and unescape(siguiente[1])

    assert vistas == [f"n{i}" for i in range(45)]
    lejos = web_.get("/buscar?pagina=900")
    assert lejos.status_code == 200 and "Ninguna nota" not in texto_de(lejos)


def test_medios(sitio):
    respuesta = sitio.get("/medios")

    assert "Medio a" in texto_de(respuesta)
    assert 'href="/buscar?medio=Medio+a"' in respuesta.text


@pytest.mark.parametrize("ruta", [
    "/nota/999", "/historia/999", "/nota/x", "/nota/-1", f"/nota/{2**63}",
    f"/historia/{10**30}", "/nada", "/nota/999/prueba.json", "/buscar/",
])
def test_lo_que_no_existe_es_404(sitio, ruta):
    respuesta = sitio.get(ruta, follow_redirects=False)

    assert respuesta.status_code == 404
    assert "text/html" in respuesta.headers["content-type"]


@pytest.mark.parametrize("ruta", [
    "/buscar?pagina=0", "/buscar?pagina=x", "/buscar?pagina=1001", "/buscar?orden=x",
    "/buscar?q=" + "x" * 201, "/?antes=x", "/?antes=2027-01-01_5", "/?medios=0",
    f"/?antes=2027-01-01T00:00:00Z_{2**63}", "/?antes=0001-01-01T00:00:00%2B14:00_1",
    "/historia/1?pagina=0",
])
def test_un_parametro_malo_es_400(sitio, ruta):
    respuesta = sitio.get(ruta)

    assert respuesta.status_code == 400
    assert respuesta.headers["content-type"].startswith("text/html")


@pytest.mark.parametrize("q", ["\x00", "a\x00b", "%", "'", '"', "\\", "\udc80", "ß", " "])
def test_busquedas_raras(sitio, q):
    q = q.encode("utf-8", "surrogatepass")

    from urllib.parse import quote
    for ruta in ("/buscar", "/api/buscar"):
        assert sitio.get(f"{ruta}?q={quote(q)}&medio={quote(q)}").status_code == 200


# --- Nada ajeno se ejecuta


def test_el_html_de_un_medio_sale_como_texto(destino, almacen):
    id = almacen.guardar(nota(
        "x", titulo=MALO, fuente=f"Medio {MALO}", texto=f"{MALO} {TEXTO}",
        url=f'https://ejemplo.mx/"><script>alert(3)</script>'))
    almacen.guardar(nota(
        "x", titulo=f"{MALO} 2", fuente=f"Medio {MALO}", hora=1, hash="otro",
        texto=f"otra cosa {MALO} {TEXTO} {MALO}",
        url=f'https://ejemplo.mx/"><script>alert(3)</script>'))
    historia(almacen, id)
    sellar(almacen)
    web_ = cliente(destino)
    datos = prueba(almacen, id)

    respuestas = [web_.get(r) for r in (
        "/?medios=1", "/buscar", "/medios", f"/historia/{id}", f"/nota/{id}")]
    respuestas.append(web_.get("/buscar", params={"q": MALO, "medio": MALO}))
    respuestas.append(web_.post("/comprobar", data={"texto": json.dumps(datos)}))
    for respuesta in respuestas:
        assert respuesta.status_code == 200
        assert not re.search(r"<script|<img|javascript:", respuesta.text)
        assert "&lt;script&gt;" in respuesta.text


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "data:text/html,x", " JaVaScRiPt:alert(1)", "//otro.mx/x",
    "https://[mal", "/ruta/1",
])
def test_solo_se_enlaza_a_http(destino, almacen, url):
    id = almacen.guardar(nota(url=url))
    historia(almacen, id)

    for ruta in (f"/nota/{id}", f"/historia/{id}", "/buscar", "/?medios=1"):
        respuesta = cliente(destino).get(ruta)
        assert respuesta.status_code == 200
        assert f'href="{url}"' not in respuesta.text
        assert not re.search(r'href="\s*(javascript|data):', respuesta.text, re.I)
    assert "sin enlace" in texto_de(cliente(destino).get(f"/nota/{id}"))


def test_caracteres_invisibles_no_llegan(destino, almacen):
    id = almacen.guardar(nota(titulo="Al\u202erevés\x1b[31m", fuente="Me\u200bdio"))
    web_ = cliente(destino)

    for ruta in (f"/nota/{id}", "/buscar", f"/api/notas/{id}", "/api/buscar"):
        assert not re.search("[\u202e\x1b\u200b]|u202e|u001b|u200b", web_.get(ruta).text)


def test_un_texto_que_no_es_utf8_no_tumba_nada(tmp_path):
    ruta = str(tmp_path / "a.db")
    almacen = abrir(ruta)
    id = almacen.guardar(nota())
    historia(almacen, id)
    almacen._db.execute("UPDATE notas SET titulo = CAST(x'41ff42' AS TEXT)")
    almacen._db.commit()
    almacen.cerrar()

    for pagina in (f"/nota/{id}", "/buscar", "/?medios=1", f"/api/notas/{id}", "/api/buscar"):
        assert cliente(ruta).get(pagina).status_code == 200


@pytest.mark.parametrize("ruta", [*PAGINAS, *API, "/nada", "/salud", "/estatico/estilo.css"])
def test_cabeceras_de_seguridad(sitio, ruta):
    cabeceras = sitio.get(ruta).headers

    csp = cabeceras["content-security-policy"]
    for regla in ("default-src 'none'", "style-src 'self'", "base-uri 'none'",
                  "frame-ancestors 'none'", "form-action 'self'"):
        assert regla in csp
    assert "unsafe" not in csp and "http" not in csp
    assert cabeceras["x-content-type-options"] == "nosniff"
    assert cabeceras["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize("ruta", PAGINAS)
def test_sin_guiones_ni_recursos_de_terceros(sitio, ruta):
    html = sitio.get(ruta).text

    assert "<script" not in html and "style=" not in html
    assert not re.search(r'(src|action)="(https?:)?//', html)
    assert not re.search(r'<link[^>]*href="(https?:)?//', html)


@pytest.mark.parametrize("ruta", ["/docs", "/redoc", "/estatico/../app.py",
                                  "/estatico/%2e%2e/app.py", "/estatico/"])
def test_no_hay_nada_de_mas(sitio, ruta):
    assert sitio.get(ruta).status_code == 404


# --- Solo lectura


@pytest.mark.parametrize("metodo", ["POST", "PUT", "PATCH", "DELETE"])
def test_solo_get(sitio, metodo):
    for ruta in ("/", "/buscar", "/medios", f"/nota/{sitio.ids['a']}", "/api/medios"):
        assert sitio.request(metodo, ruta).status_code == 405


def test_head_es_como_get_sin_cuerpo(sitio):
    for ruta in ("/", "/salud", "/api/medios", "/estatico/estilo.css"):
        respuesta = sitio.head(ruta)
        assert (respuesta.status_code, respuesta.content) == (200, b"")
    assert sitio.head("/nada").status_code == 404


# --- El texto completo nunca sale


def test_ninguna_respuesta_lleva_el_texto_completo(destino, almacen):
    final = "elfinaldelanota"
    corto = " ".join(f"corto{i}" for i in range(30))  # cabría en un extracto
    textos = {
        "largo": f"{TEXTO} {final}",
        "largo2": f"distinto {TEXTO} {final}",
        "corto": corto,
        "corto2": corto.replace("corto3 ", "otro "),
        "corto3": corto.replace("corto", "nuevo"),
    }
    ids = [
        almacen.guardar(nota("l", texto=textos["largo"])),
        almacen.guardar(nota("l", texto=textos["largo2"], version="2", hora=1)),
        *(almacen.guardar(nota("c", texto=textos[c], version=c, hora=h))
          for h, c in enumerate(("corto", "corto2", "corto3"))),
    ]
    historia(almacen, *ids)
    sellar(almacen)
    web_ = cliente(destino)
    rutas = [*PAGINAS, *API, "/buscar?q=" + final, "/api/buscar?q=" + final,
             "/api/buscar?q=corto1", "/openapi.json", "/api/openapi.json"]
    for id in ids:
        rutas += [f"/nota/{id}", f"/historia/{id}", f"/nota/{id}/prueba.json",
                  f"/api/notas/{id}", f"/api/historias/{id}", f"/api/notas/{id}/prueba"]

    for ruta in rutas:
        respuesta = web_.get(ruta)
        cuerpo = texto_de(respuesta).replace(f"q={final}", "")
        for texto in textos.values():
            assert texto not in cuerpo
            palabras = texto.split()
            # Ni a trozos: hay palabras del texto que no aparecen por ningún lado.
            assert any(not re.search(rf"\b{p}\b", cuerpo) for p in palabras)
        # Ninguna tira seguida de más de 300 caracteres.
        assert not any(TEXTO[i : i + 301] in cuerpo for i in range(len(TEXTO) - 300))
        assert "Autora Secreta" not in cuerpo


def test_la_busqueda_solo_mira_lo_que_se_ensena(destino, almacen):
    """Ni el texto oculto ni lo que cambió se pueden ir adivinando."""
    almacen.guardar(nota())
    almacen.guardar(nota(version="2", hora=1, texto=f"a {TEXTO} agregado al final"))
    web_ = cliente(destino)
    (segunda, primera) = web_.get("/api/buscar").json()["notas"]
    visible = primera["extracto"].rstrip("…")

    for q in ("huachicol250", "agregado al final", "agregado", TEXTO[:199] + "x"):
        assert web_.get("/api/buscar", params={"q": q}).json()["total"] == 0
        assert "Ninguna nota" in texto_de(web_.get("/buscar", params={"q": q}))
    oculto = len(visible) - 20
    assert web_.get("/api/buscar", params={
        "q": nota().texto[oculto : oculto + 60]}).json()["total"] == 0

    hallada = web_.get("/api/buscar", params={"q": visible[-60:].upper()}).json()
    assert hallada["total"] == 2
    assert hallada["notas"][0]["coincide_en"] == "extracto"


def test_lo_oculto_de_un_texto_corto_tampoco_se_busca(destino, almacen):
    almacen.guardar(nota(texto="Al principio se ve esto y al final viene lo oculto"))
    web_ = cliente(destino)

    assert web_.get("/api/buscar?q=oculto").json()["total"] == 0
    assert web_.get("/api/buscar?q=principio").json()["total"] == 1


def test_buscar_en_un_texto_que_no_es_utf8(tmp_path):
    ruta = str(tmp_path / "a.db")
    almacen = abrir(ruta)
    almacen.guardar(nota())
    almacen._db.execute("UPDATE notas SET titulo = CAST(x'41ff42' AS TEXT),"
                        " texto = CAST(x'41ff42' || texto AS TEXT)")
    almacen._db.commit()
    almacen.cerrar()

    assert cliente(ruta).get("/api/buscar?q=huachicol1").json()["total"] == 1


# --- Una fecha dañada


@pytest.mark.parametrize("mala", ["ayer", "", "2027-01-01T10:00:00", "infinity",
                                  "0001-01-01T00:00:00+14:00", "9999-12-31T23:00:00-14:00"])
def test_una_fecha_danada_no_tumba_los_listados(sitio, almacen, destino, mala):
    """La nota sale sin fecha, al final, y lo demás igual."""
    if destino.startswith("postgresql"):
        if mala != "infinity":
            pytest.skip("Postgres no la admite o la convierte")
    almacen._db.execute(
        f"UPDATE notas SET visto_en = '{mala}' WHERE id = {sitio.ids['c']}")
    almacen._db.execute(
        f"UPDATE notas SET visto_en = '{mala}' WHERE fuente = 'Medio b'")
    almacen._db.commit()
    a, b, a2, c = (sitio.ids[x] for x in ("a", "b", "a2", "c"))

    for ruta in [*PAGINAS, *API, f"/historia/{a}", f"/api/historias/{a}", f"/nota/{a}",
                 f"/api/notas/{a}"]:
        assert sitio.get(ruta).status_code == 200, ruta
    for orden, ids in (("recientes", [a2, a, c, b]), ("antiguas", [a, a2, b, c])):
        notas = sitio.get(f"/api/buscar?orden={orden}").json()["notas"]
        assert [n["id"] for n in notas] == ids
        assert [n["visto_en"] is None for n in notas] == [False, False, True, True]
    assert "fecha ilegible" in texto_de(sitio.get("/buscar"))
    assert "fecha ilegible" in texto_de(sitio.get("/medios"))
    (h,) = sitio.get("/api/historias").json()["historias"]
    assert (h["primera_vez"], h["ultima_vez"]) == (
        "2027-01-01T18:05:00Z", "2027-01-01T20:05:00Z")
    danada = sitio.get(f"/nota/{c}")
    assert danada.status_code == 500 and "no se puede leer" in texto_de(danada)


def test_con_todas_las_fechas_danadas_los_listados_responden(sitio, almacen):
    almacen._db.execute("UPDATE notas SET visto_en = 'infinity'")
    almacen._db.execute("UPDATE temas SET asignada_en = 'infinity'")
    almacen._db.commit()

    for ruta in [*PAGINAS, *API, f"/historia/{sitio.ids['a']}"]:
        assert sitio.get(ruta).status_code == 200, ruta


# --- API


def test_api_buscar(sitio):
    datos = sitio.get("/api/buscar?q=corregido").json()

    (hallada,) = datos["notas"]
    assert datos["total"] == 1 and datos["siguiente"] is None
    assert hallada["id"] == sitio.ids["a2"]
    assert hallada["visto_en"] == "2027-01-01T20:05:00Z"
    assert hallada["version"] == hallada["versiones"] == 2


def test_api_pagina_con_el_enlace_siguiente(destino, almacen):
    for i in range(45):
        historia(almacen, almacen.guardar(nota(f"n{i}", hora=i)))
    web_ = cliente(destino)

    for ruta, clave in (("/api/buscar?q=huachicol1", "notas"),
                        ("/api/historias?medios=1", "historias")):
        ids = []
        while ruta:
            datos = web_.get(ruta).json()
            ids += [x["id"] for x in datos[clave]]
            ruta = datos["siguiente"]
        assert len(ids) == len(set(ids)) == 45


def test_una_historia_enorme_va_por_paginas(destino, almacen):
    ids = [almacen.guardar(nota(f"n{i}", hora=i, texto="t" * 250)) for i in range(120)]
    historia(almacen, *ids)
    web_, ruta, vistas = cliente(destino), f"/api/historias/{ids[0]}", []

    while ruta:
        datos = web_.get(ruta).json()
        assert len(datos["notas"]) <= 50 and datos["total_notas"] == 120
        vistas += [n["id"] for n in datos["notas"]]
        ruta = datos["siguiente"]

    assert vistas == ids
    assert web_.get(f"/historia/{ids[0]}").text.count('rel="next"') == 1


def test_api_historia(sitio):
    datos = sitio.get(f"/api/historias/{sitio.ids['a']}").json()

    assert datos["medios_independientes"] == ["Medio a", "Medio c"]
    assert [n["id"] for n in datos["notas"]] == [
        sitio.ids[x] for x in ("a", "b", "a2", "c")]
    assert datos["notas"][1]["relacion"] == {"tipo": "copia", "id": sitio.ids["a"]}


def test_api_nota(sitio):
    datos = sitio.get(f"/api/notas/{sitio.ids['a2']}").json()

    primera, segunda = datos["versiones_guardadas"]
    assert primera["cambios"] is None
    assert segunda["cambios"]["titulo_antes"] == "Título a"
    assert segunda["cambios"]["fragmentos"][-1]["agregado"] == "Fe de erratas: eran cinco."
    assert datos["historia"] == sitio.ids["a"]
    assert datos["sello"]["lote"] == 1 and datos["sello"]["coincide"] is True
    assert "texto" not in datos


def test_api_medios(sitio):
    datos = sitio.get("/api/medios").json()

    assert [m["nombre"] for m in datos["medios"]] == ["Medio a", "Medio b", "Medio c"]
    assert (datos["medios"][0]["notas"], datos["medios"][0]["versiones"]) == (1, 2)


@pytest.mark.parametrize("ruta, estado", [
    ("/api/notas/999", 404), ("/api/historias/999", 404), ("/api/nada", 404),
    ("/api/notas/x", 404), ("/api/buscar?pagina=0", 400), ("/api/notas/999/prueba", 404),
])
def test_los_errores_de_la_api_son_json(sitio, ruta, estado):
    respuesta = sitio.get(ruta)

    assert respuesta.status_code == estado
    assert set(respuesta.json()) == {"error"}


def test_openapi_describe_la_api(sitio):
    rutas = sitio.get("/api/openapi.json").json()["paths"]

    assert "/api/buscar" in rutas and "/" not in rutas


# --- Pruebas de existencia


def test_la_prueba_descargada_es_la_de_la_cadena(sitio, almacen):
    id = sitio.ids["a"]
    respuesta = sitio.get(f"/nota/{id}/prueba.json")

    assert respuesta.json() == prueba(almacen, id)
    assert comprobar(respuesta.json())
    assert f'filename="cotejo-nota-{id}.json"' in respuesta.headers["content-disposition"]
    assert sitio.get(f"/api/notas/{id}/prueba").json() == respuesta.json()


def test_una_nota_sin_sellar_no_tiene_prueba(sitio, almacen):
    id = almacen.guardar(nota("z"))

    respuesta = sitio.get(f"/nota/{id}/prueba.json")
    assert respuesta.status_code == 409 and "sin sellar" in texto_de(respuesta)
    assert "prueba.json" not in sitio.get(f"/nota/{id}").text


@pytest.fixture
def buena(sitio, almacen):
    return prueba(almacen, sitio.ids["a"])


def test_comprobador_con_texto_y_con_archivo(sitio, buena):
    cuerpo = json.dumps(buena, indent=2)
    for envio in (
        {"data": {"texto": cuerpo.replace("\n", "\r\n")}},
        {"files": {"archivo": ("p.json", cuerpo.encode())}, "data": {"texto": ""}},
    ):
        respuesta = sitio.post("/comprobar", **envio)
        texto = texto_de(respuesta)
        assert respuesta.status_code == 200
        assert "es coherente" in texto and "este archivo tiene ese lote" in texto
        assert buena["lote"]["hash"] in texto


def test_comprobador_rechaza_lo_cambiado(sitio, buena):
    buena["nota"]["titulo"] = "Otro"
    respuesta = sitio.post("/comprobar", data={"texto": json.dumps(buena)})

    assert "no es válida" in texto_de(respuesta) and "Otro" not in texto_de(respuesta)


def test_una_prueba_coherente_de_otro_archivo(sitio, tmp_path):
    otro = abrir(str(tmp_path / "otro.db"))
    id = otro.guardar(nota("ajena"))
    sellar(otro)
    ajena = prueba(otro, id)
    otro.cerrar()

    datos = sitio.post("/api/comprobar", content=json.dumps(ajena)).json()
    assert (datos["coherente"], datos["lote_en_este_archivo"]) == (True, False)
    assert "no tiene ese lote" in texto_de(
        sitio.post("/comprobar", data={"texto": json.dumps(ajena)}))


def test_el_comprobador_funciona_sin_base(tmp_path, buena):
    ruta = tmp_path / "mala.db"
    ruta.write_text("no es SQLite" * 100)

    datos = cliente(str(ruta)).post("/api/comprobar", content=json.dumps(buena)).json()

    assert (datos["coherente"], datos["lote_en_este_archivo"]) == (True, None)


@pytest.mark.parametrize("cuerpo", [
    b"", b"{", b"[]", b"1", b"\xff", b"[" * 50_000, b'{"a":1,"a":2}', b"9" * 9000, b"NaN",
])
def test_comprobar_cualquier_cosa_no_falla(sitio, cuerpo):
    api = sitio.post("/api/comprobar", content=cuerpo)
    assert (api.status_code, api.json()["coherente"]) == (200, False)
    assert sitio.post(
        "/comprobar", files={"archivo": ("p.json", cuerpo)}).status_code == 200


@pytest.mark.parametrize("ruta", ["/comprobar", "/api/comprobar"])
def test_un_envio_enorme_se_corta(sitio, ruta):
    forma = {"content-type": "application/x-www-form-urlencoded"}
    assert sitio.post(ruta, content=b"x" * 100_000, headers=forma).status_code == 413

    enviados = 0

    def a_trozos():  # sin Content-Length
        nonlocal enviados
        for _ in range(100):
            enviados += 1
            yield b"x" * 10_000

    assert sitio.post(ruta, content=a_trozos(), headers=forma).status_code == 413


@pytest.mark.parametrize("tipo", [
    "multipart/form-data", "multipart/form-data; boundary=x", "text/plain", "",
])
def test_un_formulario_mal_hecho_no_falla(sitio, tipo):
    respuesta = sitio.post("/comprobar", content=b"basura", headers={"content-type": tipo})

    assert respuesta.status_code in (200, 400)


# --- La orden


def test_cotejo_web_arranca_con_sus_opciones(tmp_path, monkeypatch):
    llamadas = []
    monkeypatch.setattr(web.uvicorn, "run", lambda app, **o: llamadas.append((app, o)))
    monkeypatch.setenv("COTEJO_DB", str(tmp_path / "x.db"))

    cli.main(["web"])
    cli.main(["web", "--host", "0.0.0.0", "--puerto", "9000"])

    (app, primera), (_, segunda) = llamadas
    assert (primera["host"], primera["port"]) == ("127.0.0.1", 8000)
    assert (segunda["host"], segunda["port"]) == ("0.0.0.0", 9000)
    assert primera["access_log"] is False  # nadie anota quién buscó qué
    assert TestClient(app).get("/salud").status_code == 200
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("puerto", ["0", "65536", "x", "-1"])
def test_un_puerto_imposible(puerto, capsys):
    with pytest.raises(SystemExit):
        cli.main(["web", "--puerto", puerto])
    assert "puerto" in capsys.readouterr().err


def test_sin_el_extra_se_dice_cual_instalar(monkeypatch, capsys):
    import sys

    monkeypatch.setitem(sys.modules, "fastapi", None)
    for modulo in ("cotejo.web.app",):
        monkeypatch.delitem(sys.modules, modulo)

    with pytest.raises(SystemExit):
        cli.main(["web"])
    assert "cotejo[web]" in capsys.readouterr().err


def test_la_web_no_cambia_la_base(tmp_path):
    ruta = tmp_path / "a.db"
    almacen = abrir(str(ruta))
    id = almacen.guardar(nota())
    almacen.cerrar()
    antes = ruta.read_bytes()
    web_ = cliente(str(ruta))

    for pagina in [*PAGINAS, *API, f"/nota/{id}"]:
        web_.get(pagina)

    assert ruta.read_bytes() == antes
    with sqlite3.connect(ruta) as db:
        assert db.execute("SELECT count(*) FROM notas").fetchone() == (1,)

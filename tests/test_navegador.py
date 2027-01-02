"""El descargador con navegador, sin Node ni red: el guion es uno de mentira.

`test_navegador_real.py` prueba el guion de verdad con Chrome.
"""

import json
import sys
from contextlib import contextmanager

import pytest

from cotejo import cli, navegador as modulo
from cotejo.descargar import MEMORIA, ErrorDescarga
from cotejo.navegador import navegador

URL = "https://ejemplo.mx/nota"
ROBOTS = "https://ejemplo.mx/robots.txt"
HTML = "<html><body><p>hola ñ\u2028adiós</p></body></html>"

# Lee el trabajo, hace lo que diga el plan y anota lo que recibió.
GUION = """
import json, sys, time
plan = json.loads(open(sys.argv[1], encoding="utf-8").read())
recibido = [json.loads(sys.stdin.readline())]
for paso in plan["pasos"]:
    if "dormir" in paso:
        time.sleep(paso["dormir"])
        continue
    if "crudo" in paso:
        print(paso["crudo"], flush=True)
        continue
    print(json.dumps(paso), flush=True)
    if "permiso" in paso:
        recibido.append(json.loads(sys.stdin.readline()))
open(plan["recibido"], "w", encoding="utf-8").write(json.dumps(recibido))
sys.exit(plan["codigo"])
"""


@pytest.fixture
def guion(monkeypatch, tmp_path):
    class Falso:
        recibido_en = tmp_path / "recibido.json"

        def __init__(self):
            self.preparar({"estado": 200, "html": HTML})

        def preparar(self, *pasos, codigo=0):
            plan = tmp_path / "plan.json"
            plan.write_text(json.dumps(
                {"pasos": pasos, "codigo": codigo,
                 "recibido": str(self.recibido_en)}), encoding="utf-8")
            archivo = tmp_path / "falso.py"
            archivo.write_text(GUION, encoding="utf-8")
            monkeypatch.setattr(
                modulo, "ORDEN", [sys.executable, str(archivo), str(plan)])

        def recibido(self):
            return json.loads(self.recibido_en.read_text(encoding="utf-8"))

    monkeypatch.setattr(modulo, "DEPENDENCIAS", tmp_path)
    monkeypatch.setenv("COTEJO_CHROME", "/usr/bin/chrome-de-mentira")
    return Falso()


def test_devuelve_el_html_y_pasa_agente_y_limites(guion, red):
    assert navegador(URL) == HTML

    [trabajo] = guion.recibido()
    assert trabajo["url"] == URL
    assert trabajo["agente"] == "cotejo/0.1"
    assert trabajo["chrome"] == "/usr/bin/chrome-de-mentira"
    assert trabajo["proxy"].startswith("http://127.0.0.1:")
    assert 0 < trabajo["plazoMs"] < 60_000
    assert trabajo["maxHtml"] and trabajo["maxPeticiones"]
    assert red.urls() == [ROBOTS, URL]


def test_robots_se_mira_antes_de_abrir_el_navegador(guion, red):
    red.cuerpos[ROBOTS] = b"User-agent: *\nDisallow: /nota\n"

    with pytest.raises(ErrorDescarga, match="robots"):
        navegador(URL)

    assert not guion.recibido_en.exists()


def test_el_proxy_solo_deja_pasar_lo_aprobado(guion, monkeypatch):
    vistos = []

    @contextmanager
    def proxy(permitido):
        yield "http://127.0.0.1:1"
        vistos.extend(s for s in ("ejemplo.mx", "cdn.otro.mx") if permitido(s))

    monkeypatch.setattr(modulo, "proxy", proxy)
    guion.preparar(
        {"permiso": URL}, {"permiso": "https://cdn.otro.mx/x.js"},
        {"estado": 200, "html": HTML},
    )

    navegador(URL)

    assert vistos == ["ejemplo.mx"]


def test_el_guion_corre_con_tope_de_memoria_y_sin_la_configuracion(
    guion, monkeypatch, tmp_path
):
    monkeypatch.setenv("COTEJO_DB", "postgresql://u:clave@servidor/base")
    monkeypatch.setenv("https_proxy", "http://otro:1")
    espia = tmp_path / "espia.py"
    espia.write_text(
        "import json, os, resource, sys; sys.stdin.readline();"
        "print(json.dumps({'estado': 200, 'html': json.dumps(["
        "resource.getrlimit(resource.RLIMIT_DATA), list(os.environ)])}))")
    monkeypatch.setattr(modulo, "ORDEN", [sys.executable, str(espia)])

    limites, entorno = json.loads(navegador(URL))

    assert limites == [MEMORIA, MEMORIA]
    assert not {"COTEJO_DB", "COTEJO_CHROME", "https_proxy"} & set(entorno)


def test_espera_su_turno_tras_la_comprobacion(guion, red, reloj):
    red.cuerpos[ROBOTS] = b"User-agent: *\nCrawl-delay: 7\n"

    navegador(URL)

    assert reloj.pausas == [7, 7]


def test_la_pagina_solo_pide_a_su_sitio_y_lo_que_robots_permite(guion, red):
    red.cuerpos[ROBOTS] = b"User-agent: *\nDisallow: /api/\n"
    guion.preparar(
        {"permiso": "https://ejemplo.mx/app.js"},
        {"permiso": "https://www.ejemplo.mx/api/nota"},
        {"permiso": "https://cdn.otro.mx/api/x.js"},
        {"estado": 200, "html": HTML},
    )
    red.cuerpos["https://www.ejemplo.mx/robots.txt"] = red.cuerpos[ROBOTS]

    navegador(URL)

    assert guion.recibido()[1:] == [
        {"permitida": True}, {"permitida": False}, {"permitida": False},
    ]
    assert "https://cdn.otro.mx/robots.txt" not in red.urls()


@pytest.mark.parametrize("estado", [401, 403, 404, 429, 503])
def test_un_estado_de_error_se_conserva(guion, estado):
    guion.preparar({"estado": estado, "html": HTML})

    with pytest.raises(ErrorDescarga, match=str(estado)) as error:
        navegador(URL)

    assert error.value.estado == estado


@pytest.mark.parametrize("respuesta, mensaje", [
    ({"error": "redirige a otra página: https://ejemplo.mx/"}, "otra página"),
    ({"error": "respondió 429", "estado": 429}, "429"),
    ({"estado": 200, "html": " \n"}, "vacía"),
    ({"crudo": "no es json"}, "ininteligible"),
    ({"crudo": "[]"}, "ininteligible"),
    ({"estado": "200", "html": 3}, "ininteligible"),
])
def test_respuestas_que_son_errores(guion, respuesta, mensaje):
    guion.preparar(respuesta)

    with pytest.raises(ErrorDescarga, match=mensaje):
        navegador(URL)


def test_un_guion_que_muere_sin_contestar_es_un_error(guion):
    guion.preparar(codigo=3)

    with pytest.raises(ErrorDescarga, match="código 3"):
        navegador(URL)


def test_un_guion_colgado_se_corta(guion, monkeypatch):
    monkeypatch.setattr(modulo, "ESPERA_SEGUNDOS", 0.5)
    guion.preparar({"dormir": 30})

    with pytest.raises(ErrorDescarga, match="tardó"):
        navegador(URL)


@pytest.mark.parametrize("falta, mensaje", [
    ("node", "Node"), ("dependencias", "npm ci"), ("chrome", "Chrome"),
])
def test_sin_lo_necesario_falla_sin_pedir_nada(
    guion, red, monkeypatch, tmp_path, falta, mensaje
):
    if falta == "node":
        monkeypatch.setattr(modulo, "ORDEN", ["node-que-no-existe", "x.mjs"])
    elif falta == "dependencias":
        monkeypatch.setattr(modulo, "DEPENDENCIAS", tmp_path / "no-esta")
    else:
        monkeypatch.delenv("COTEJO_CHROME")
        monkeypatch.setattr(modulo, "NAVEGADORES", ("chrome-que-no-existe",))

    with pytest.raises(ErrorDescarga, match=mensaje):
        navegador(URL)

    assert red.urls() == []


@pytest.mark.parametrize("url", ["", "file:///etc/passwd", "--no-sandbox"])
def test_solo_acepta_http_y_https(guion, url):
    with pytest.raises(ErrorDescarga):
        navegador(url)

    assert not guion.recibido_en.exists()


def test_el_guion_no_apaga_el_sandbox_ni_usa_camuflaje():
    codigo = modulo.GUION.read_text(encoding="utf-8").lower()
    manifiesto = json.loads(
        (modulo.GUION.parent / "package.json").read_text(encoding="utf-8"))

    assert "no-sandbox" not in codigo and "disable-setuid" not in codigo
    assert "stealth" not in codigo
    assert list(manifiesto["dependencies"]) == ["puppeteer-core"]
    assert manifiesto["dependencies"]["puppeteer-core"][0].isdigit()  # fija
    assert (modulo.GUION.parent / "package-lock.json").is_file()


def test_la_linea_de_comandos_ofrece_navegador(monkeypatch, tmp_path):
    vistos = {}

    def ronda(fuentes, almacen, descargadores, embeber, **opciones):
        vistos.update(descargadores)
        raise SystemExit(0)

    monkeypatch.setattr(cli, "ronda", ronda)
    fuentes = tmp_path / "f.toml"
    fuentes.write_text(
        '[[fuente]]\nnombre = "A"\nrss = "https://a.example/feed"\n'
        'descargador = "navegador"\n', encoding="utf-8")

    with pytest.raises(SystemExit):
        cli.main(["ronda", "--fuentes", str(fuentes),
                  "--db", str(tmp_path / "c.db")])

    assert vistos["navegador"] is navegador
    assert list(vistos)[0] == "obscura"

"""El guion de verdad, con Chrome y un servidor en 127.0.0.1.

Se salta sin Node, sin `npm ci` en `node/` o sin Chrome.
"""

import re
import shutil
import subprocess
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from cotejo import cortesia, navegador as modulo, red
from cotejo.descargar import ErrorDescarga
from cotejo.navegador import navegador

pytestmark = pytest.mark.skipif(
    not shutil.which("node") or not modulo.DEPENDENCIAS.is_dir()
    or not modulo.buscar_chrome(),
    reason="sin Node, sin dependencias de node/ o sin Chrome",
)

PAGINA = ("<html><head><title>Nota</title></head><body>"
          "<p id=p>texto ñ</p>{}</body></html>")


def guion(codigo):
    return PAGINA.format(f"<script>{codigo}</script>")


def servir(paginas, direccion="127.0.0.1"):
    """Servidor local; `paginas`: ruta -> (estado, cabeceras, cuerpo)."""
    pedidas, agentes = Counter(), set()

    class Manejador(BaseHTTPRequestHandler):
        def do_GET(self):
            pedidas[self.path] += 1
            agentes.add(self.headers["User-Agent"])
            respuesta = paginas.get(self.path, (404, {}, ""))
            if callable(respuesta):
                respuesta = respuesta(pedidas[self.path])
            estado, cabeceras, cuerpo = respuesta
            self.send_response(estado)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            for clave, valor in cabeceras.items():
                self.send_header(clave, valor)
            self.end_headers()
            self.wfile.write(cuerpo.encode())

        do_POST = do_GET

        def log_message(self, *args):
            pass

    servidor = ThreadingHTTPServer((direccion, 0), Manejador)
    Thread(target=servidor.serve_forever, daemon=True).start()
    servidor.pedidas, servidor.agentes = pedidas, agentes
    servidor.base = f"http://{direccion}:{servidor.server_port}"
    return servidor


@pytest.fixture
def sitio(monkeypatch):
    paginas = {}
    servidor, privado = servir(paginas), servir({"/nota": ok("interna")})
    tercero = servir({}, "127.0.0.2")
    servidor.paginas, servidor.privado, servidor.tercero = paginas, privado, tercero
    monkeypatch.setattr(cortesia, "urlopen", red.urlopen)  # aquí, red de verdad
    # `privado` hace de máquina de la red interna; los otros, de públicos.
    monkeypatch.setattr(
        red, "_EXCEPCIONES_DE_PRUEBA",
        frozenset({servidor.server_address, tercero.server_address}))
    yield servidor
    for cada in (servidor, privado, tercero):
        cada.shutdown()
        cada.server_close()


def ok(cuerpo):
    return 200, {}, cuerpo


def test_ejecuta_javascript_y_solo_se_presenta_como_cotejo(sitio):
    sitio.paginas["/nota"] = ok(guion(
        "fetch('/dato').then(r => r.text()).then(t => p.textContent = t)"))
    sitio.paginas["/dato"] = ok("llegó por fetch")

    html = navegador(f"{sitio.base}/nota")

    assert "llegó por fetch" in html
    assert sitio.pedidas == {"/robots.txt": 1, "/nota": 2, "/dato": 1}
    assert sitio.agentes == {"cotejo/0.1"}


def test_sigue_diciendo_que_es_un_navegador_automatizado(sitio):
    sitio.paginas["/nota"] = ok(guion(
        "p.textContent = navigator.userAgent + ' ' + navigator.webdriver"))

    assert "cotejo/0.1 true" in navegador(f"{sitio.base}/nota")


def test_robots_tambien_vale_para_lo_que_pide_la_pagina(sitio):
    sitio.paginas["/robots.txt"] = ok("User-agent: *\nDisallow: /api/\n")
    sitio.paginas["/nota"] = ok(guion(
        "fetch('/api/x').catch(() => p.textContent = 'vedado')"))

    assert "vedado" in navegador(f"{sitio.base}/nota")
    assert "/api/x" not in sitio.pedidas


@pytest.mark.parametrize("cual", ["privado", "tercero"])
def test_no_llega_a_la_red_interna_ni_a_terceros(sitio, cual):
    otro = getattr(sitio, cual).base
    sitio.paginas["/nota"] = ok(PAGINA.format(
        f"<img src='{otro}/img'><iframe src='{otro}/marco'></iframe>"
        f"<script src='{otro}/guion.js'></script>"
        "<script>"
        f"fetch('{otro}/fetch', {{mode: 'no-cors'}}).catch(() => 0);"
        f"new WebSocket('{otro}/ws'.replace('http', 'ws'));"
        f"window.open('{otro}/ventana');"
        f"navigator.sendBeacon('{otro}/baliza', 'x');"
        "</script>"))

    navegador(f"{sitio.base}/nota")

    assert getattr(sitio, cual).pedidas == {}


def test_una_pagina_privada_no_se_abre(sitio):
    with pytest.raises(ErrorDescarga, match="robots|pública"):
        navegador(f"{sitio.privado.base}/nota")

    assert sitio.privado.pedidas == {}


@pytest.mark.parametrize("codigo", [
    "location.href = '/otra'",
    "history.replaceState({}, '', '/x'); location.href = '/otra'",
])
def test_no_sigue_a_otra_pagina(sitio, codigo):
    sitio.paginas["/nota"] = ok(guion(codigo))
    sitio.paginas["/otra"] = ok("otra")

    with pytest.raises(ErrorDescarga, match="otra página"):
        navegador(f"{sitio.base}/nota")

    assert "/otra" not in sitio.pedidas


def test_una_redireccion_solo_al_navegador_no_se_sigue(sitio):
    sitio.paginas["/nota"] = lambda veces: (
        ok("nota") if veces == 1 else (302, {"Location": "/muro"}, ""))

    with pytest.raises(ErrorDescarga, match="otra página"):
        navegador(f"{sitio.base}/nota")

    assert "/muro" not in sitio.pedidas


@pytest.mark.parametrize("estado", [403, 429, 503])
def test_un_bloqueo_se_respeta_sin_reintentar(sitio, estado):
    # Como un reto antibots: bloquea y pide recargar.
    sitio.paginas["/nota"] = lambda veces: (
        ok("nota") if veces == 1
        else (estado, {"Refresh": "0"}, guion("location.reload()")))

    with pytest.raises(ErrorDescarga) as error:
        navegador(f"{sitio.base}/nota")

    assert error.value.estado == estado
    assert sitio.pedidas["/nota"] == 2


def test_un_429_a_una_peticion_de_la_pagina_es_un_error(sitio):
    sitio.paginas["/nota"] = ok(guion("fetch('/dato')"))
    sitio.paginas["/dato"] = (429, {}, "")

    with pytest.raises(ErrorDescarga) as error:
        navegador(f"{sitio.base}/nota")

    assert error.value.estado == 429


@pytest.mark.parametrize("limite, codigo, mensaje", [
    ("MAX_HTML", "p.textContent = 'x'.repeat(5000)", "grande"),
    ("MAX_PETICIONES", "for (let i = 0; i < 20; i++) fetch('/d' + i)", "peticiones"),
])
def test_limites_de_tamano(sitio, monkeypatch, limite, codigo, mensaje):
    monkeypatch.setattr(modulo, limite, {"MAX_PETICIONES": 5}.get(limite, 2000))
    sitio.paginas["/nota"] = ok(guion(codigo))

    with pytest.raises(ErrorDescarga, match=mensaje):
        navegador(f"{sitio.base}/nota")


def test_una_pagina_que_no_termina_se_corta_en_plazo(sitio, monkeypatch):
    monkeypatch.setattr(modulo, "ESPERA_SEGUNDOS", 8)
    sitio.paginas["/nota"] = ok(guion("for (;;) {}"))

    with pytest.raises(ErrorDescarga):
        navegador(f"{sitio.base}/nota")


def test_una_pagina_que_acapara_memoria_se_abandona(sitio):
    sitio.paginas["/nota"] = ok(guion(
        "const a = []; while (true) a.push({x: [1, 2, 3]})"))

    # En una máquina lenta se acaba antes el tiempo que la memoria.
    with pytest.raises(ErrorDescarga, match="se cayó|tardó"):
        navegador(f"{sitio.base}/nota")


def test_el_tope_de_memoria_llega_a_chrome(sitio):
    # Pide 2.5 GB de diez en diez MB.
    sitio.paginas["/nota"] = ok(guion(
        "const a = []; try { while (a.length < 250)"
        " a.push(new Uint8Array(1e7).fill(1)) } catch { }"
        " p.textContent = `bloques ${a.length}.`"))

    html = navegador(f"{sitio.base}/nota")

    assert 0 < int(re.search(r"bloques (\d+)\.", html)[1]) < 180


def test_una_pagina_normal_no_deja_procesos(sitio):
    sitio.paginas["/nota"] = ok(PAGINA.format(""))

    navegador(f"{sitio.base}/nota")

    restos = subprocess.run(
        ["pgrep", "-af", f"user-agent={cortesia.AGENTE}.*proxy-server"],
        capture_output=True, encoding="utf-8",
    ).stdout
    assert restos == ""


def test_sin_workers_ni_websocket_que_se_salten_robots(sitio):
    sitio.paginas["/nota"] = ok(guion(
        "p.textContent = [typeof Worker, typeof SharedWorker, typeof WebSocket]"))

    assert "undefined,undefined,undefined" in navegador(f"{sitio.base}/nota")

"""El guion de verdad, con Chrome y un servidor en 127.0.0.1.

Se salta sin Node, sin `npm ci` en `node/` o sin Chrome.
"""

import json
import shutil
import subprocess
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.request import urlopen

import pytest

from cotejo import cortesia, navegador as modulo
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


def servir(paginas):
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

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
    Thread(target=servidor.serve_forever, daemon=True).start()
    servidor.pedidas, servidor.agentes = pedidas, agentes
    servidor.base = f"http://127.0.0.1:{servidor.server_port}"
    return servidor


@pytest.fixture
def sitio(monkeypatch):
    paginas = {}
    servidor, privado = servir(paginas), servir({"/nota": ok("interna")})
    servidor.paginas, servidor.privado = paginas, privado
    monkeypatch.setattr(cortesia, "urlopen", urlopen)  # aquí, red de verdad
    # Solo este servidor; el otro hace de máquina de la red interna.
    monkeypatch.setattr(
        modulo, "PRIVADAS_PERMITIDAS", (f"127.0.0.1:{servidor.server_port}",))
    yield servidor
    for cada in (servidor, privado):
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


def test_no_llega_a_direcciones_privadas(sitio):
    otro = sitio.privado.base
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

    assert sitio.privado.pedidas == {}


def test_una_pagina_privada_no_se_abre(sitio):
    with pytest.raises(ErrorDescarga, match="privada"):
        navegador(f"{sitio.privado.base}/nota")

    # urllib ya la comprobó, como con obscura; el navegador no la pidió.
    assert sitio.privado.pedidas == {"/robots.txt": 1, "/nota": 1}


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
    ("MAX_BYTES", "fetch('/gordo')", "bytes"),
    ("MAX_PETICIONES", "for (let i = 0; i < 20; i++) fetch('/d' + i)", "peticiones"),
])
def test_limites_de_tamano(sitio, monkeypatch, limite, codigo, mensaje):
    monkeypatch.setattr(modulo, limite, {"MAX_PETICIONES": 5}.get(limite, 2000))
    sitio.paginas["/nota"] = ok(guion(codigo))
    sitio.paginas["/gordo"] = ok("x" * 50_000)

    with pytest.raises(ErrorDescarga, match=mensaje):
        navegador(f"{sitio.base}/nota")


def test_una_pagina_que_no_termina_se_corta_en_plazo(sitio, monkeypatch):
    monkeypatch.setattr(modulo, "ESPERA_SEGUNDOS", 8)
    sitio.paginas["/nota"] = ok(guion("for (;;) {}"))

    with pytest.raises(ErrorDescarga):
        navegador(f"{sitio.base}/nota")


def test_que_direcciones_son_publicas():
    casos = {
        "8.8.8.8": True, "189.240.1.1": True, "2606:4700::1111": True,
        "127.0.0.1": False, "10.1.2.3": False, "172.16.0.1": False,
        "192.168.1.1": False, "169.254.169.254": False, "100.64.0.1": False,
        "0.0.0.0": False, "224.0.0.1": False, "255.255.255.255": False,
        "::1": False, "::": False, "fe80::1": False, "fd00::1": False,
        "::ffff:127.0.0.1": False, "64:ff9b::7f00:1": False,
        "2002:7f00:1::": False, "no-es-ip": False,
    }
    codigo = (
        f"import {{ esPublica }} from {json.dumps(modulo.GUION.as_uri())};"
        f"console.log(JSON.stringify({json.dumps(list(casos))}.map(esPublica)))"
    )

    salida = subprocess.run(
        ["node", "--input-type=module", "-e", codigo],
        capture_output=True, encoding="utf-8", check=True, timeout=30,
    ).stdout

    assert dict(zip(casos, json.loads(salida))) == casos


def test_el_proxy_solo_conecta_con_lo_aprobado_y_publico():
    codigo = f"""
    import {{ crearProxy }} from {json.dumps(modulo.GUION.as_uri())};
    import http from 'node:http';
    import net from 'node:net';
    let tocado = 0;
    const interno = net.createServer((c) => {{ tocado += 1; c.end(); }});
    await new Promise((l) => interno.listen(0, '127.0.0.1', l));
    const destino = `127.0.0.1:${{interno.address().port}}`;
    const estados = [];
    for (const aprobados of [new Set(), new Set([destino, `localhost:1`])]) {{
      const proxy = crearProxy(
        {{ aprobados, permitidas: [], maxBytes: 1000, alPasarse() {{}} }});
      await new Promise((l) => proxy.listen(0, '127.0.0.1', l));
      for (const [method, path] of [
        ['GET', `http://${{destino}}/`], ['CONNECT', destino],
        ['CONNECT', 'localhost:1'],
      ]) {{
        estados.push(await new Promise((l) => {{
          const p = http.request(
            {{ host: '127.0.0.1', port: proxy.address().port, method, path }});
          p.on('response', (r) => l(r.statusCode));
          p.on('connect', (r) => l(r.statusCode));
          p.end();
        }}));
      }}
      proxy.closeAllConnections(); proxy.close();
    }}
    console.log(JSON.stringify([estados, tocado]));
    process.exit(0);
    """

    salida = subprocess.run(
        ["node", "--input-type=module", "-e", codigo],
        capture_output=True, encoding="utf-8", check=True, timeout=30,
    ).stdout

    assert json.loads(salida) == [[403] * 6, 0]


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

"""Contra el obscura instalado y un servidor en 127.0.0.1; sin él, se saltan.

Comprueban lo que `descargar` da por hecho de `obscura mcp`.
"""

import shutil
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from cotejo import cortesia, descargar, red
from cotejo.descargar import ErrorDescarga, obscura

pytestmark = pytest.mark.skipif(
    not shutil.which("obscura"), reason="sin obscura instalado"
)

NOTA = "<html><head><title>Nota</title></head><body><p>texto ñ</p><p>a\u2028b\u2029c\u0085d</p>{}</body></html>"
GUION = (
    "<script>setTimeout(() => document.body.append('tardío'), 400);"
    "history.replaceState({}, '', '/otra')</script>"
)


@pytest.fixture
def sitio(monkeypatch):
    """El segundo que pide cada página es obscura, tras la comprobación."""
    pedidas = Counter()
    agentes = set()

    class Manejador(BaseHTTPRequestHandler):
        def do_GET(self):
            pedidas[self.path] += 1
            agentes.add(self.headers["User-Agent"])
            segunda = pedidas[self.path] > 1
            estado, destino, cuerpo = 200, None, NOTA.format("")
            if self.path == "/robots.txt":
                cuerpo = ""
            elif self.path == "/js":
                cuerpo = NOTA.format(GUION)
            elif self.path == "/sin-temporizadores":
                cuerpo = NOTA.format("<script>window.setTimeout = () => 0</script>")
            elif self.path == "/bloqueo" and segunda:
                estado = 429
            elif self.path == "/redirige" and segunda:
                estado, destino = 302, "/"
            elif self.path == "/redirige-js":
                cuerpo = NOTA.format("<script>location.href = '/'</script>")
            self.send_response(estado)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            if destino:
                self.send_header("Location", destino)
            self.end_headers()
            self.wfile.write(cuerpo.encode())

        def log_message(self, *args):
            pass

    monkeypatch.setattr(cortesia, "urlopen", red.urlopen)  # aquí, red de verdad
    monkeypatch.setattr(descargar, "_OPCIONES_DE_PRUEBA", ("--allow-private-network",))
    with ThreadingHTTPServer(("127.0.0.1", 0), Manejador) as servidor:
        monkeypatch.setattr(red, "_EXCEPCIONES_DE_PRUEBA", {servidor.server_address})
        Thread(target=servidor.serve_forever, daemon=True).start()
        servidor.pedidas, servidor.agentes = pedidas, agentes
        servidor.base = f"http://127.0.0.1:{servidor.server_port}"
        yield servidor
        servidor.shutdown()


def test_baja_la_pagina_con_dos_peticiones_y_un_robots(sitio):
    html = obscura(f"{sitio.base}/nota")

    assert "texto ñ" in html and "a\u2028b\u2029c\u0085d" in html
    assert sitio.pedidas == {"/robots.txt": 1, "/nota": 2}
    assert sitio.agentes == {"cotejo/0.1"}


def test_espera_a_javascript_y_tolera_que_cambie_la_direccion(sitio):
    assert "tardío</body>" in obscura(f"{sitio.base}/js")


def test_una_pagina_que_impide_esperar_se_baja_igual(sitio):
    assert "texto ñ" in obscura(f"{sitio.base}/sin-temporizadores")


def test_bloqueo_en_la_segunda_peticion(sitio):
    with pytest.raises(ErrorDescarga) as error:
        obscura(f"{sitio.base}/bloqueo")

    assert error.value.estado == 429


@pytest.mark.parametrize("ruta", ["/redirige", "/redirige-js"])
def test_redireccion_en_la_segunda_peticion(sitio, ruta):
    with pytest.raises(ErrorDescarga, match="otra página"):
        obscura(sitio.base + ruta)


def pagina(guion):
    cuerpo = NOTA.format(f"<script>{guion}</script>").encode()
    return lambda manejador: manejador.responder(
        cuerpo, **{"Content-Type": "text/html; charset=utf-8"}
    )


@pytest.fixture
def hostil(servir, monkeypatch):
    """Un sitio sin robots.txt, al que se le pone la página en `/nota`."""
    monkeypatch.setattr(descargar, "_OPCIONES_DE_PRUEBA", ("--allow-private-network",))
    sitio = servir()
    sitio.rutas["/robots.txt"] = lambda manejador: manejador.responder(b"")
    return sitio


def test_la_pagina_solo_llega_a_su_propio_sitio(hostil, servir):
    tercero, interno = servir("127.0.0.2"), servir(publico=False)
    hostil.rutas["/nota"] = pagina(
        "".join(
            f"""
            for (let i = 0; i < 50; i++) fetch('{s.base}/f' + i, {{method: 'POST'}});
            document.body.append(Object.assign(new Image(), {{src: '{s.base}/img'}}));
            new WebSocket('ws://{s.lugar[0]}:{s.lugar[1]}/ws');
            """
            for s in (tercero, interno)
        )
        + "fetch('/propia')"
    )

    assert "texto ñ" in obscura(f"{hostil.base}/nota")
    assert ("GET", "/propia") in hostil.pedidas
    assert tercero.pedidas == interno.pedidas == []


def test_sin_la_opcion_de_prueba_no_se_abre_la_red_interna(hostil, monkeypatch):
    monkeypatch.setattr(descargar, "_OPCIONES_DE_PRUEBA", ())
    monkeypatch.setenv("OBSCURA_ALLOW_PRIVATE_NETWORK", "1")

    with pytest.raises(ErrorDescarga, match="private"):
        obscura(f"{hostil.base}/nota")


@pytest.mark.parametrize(
    "guion",
    [
        "document.body.append('A'.repeat(200e6))",
        "document.body.append('A'.repeat(6e6))",
        "const a = []; while (true) a.push({x: [1, 2, 3]})",
    ],
    ids=["texto", "html", "objetos"],
)
def test_una_pagina_que_acapara_memoria_se_abandona(hostil, tope_memoria, guion):
    hostil.rutas["/nota"] = pagina(guion)

    with pytest.raises(ErrorDescarga, match="obscura falló"):
        obscura(f"{hostil.base}/nota")

"""Límite por visitante, plazo para enviar y contacto público."""

import json
import logging
import socket
import threading
import time

import pytest

pytest.importorskip("fastapi", reason="sin el extra cotejo[web]")
pytest.importorskip("httpx2", reason="sin httpx2")

from fastapi.testclient import TestClient  # noqa: E402

from cotejo import cli  # noqa: E402
from cotejo.almacen import abrir  # noqa: E402
from cotejo.web import app as web  # noqa: E402
from cotejo.web import limite, proteger  # noqa: E402
from cotejo.web.ajustes import Ajustes  # noqa: E402

CORREO = "correcciones@ejemplo.mx"


class Reloj:
    ahora = 100.0

    def __call__(self):
        return self.ahora


@pytest.fixture
def reloj_web(monkeypatch):
    falso = Reloj()
    monkeypatch.setattr(limite, "monotonic", falso)
    return falso


@pytest.fixture
def base(tmp_path):
    ruta = str(tmp_path / "a.db")
    abrir(ruta).cerrar()
    return ruta


def desde(app, ip="9.9.9.9"):
    return TestClient(app, client=(ip, 5000), raise_server_exceptions=False)


def ajustes(**entorno):
    return Ajustes.leer({f"COTEJO_{k}": v for k, v in entorno.items()})


def agotar(cliente, ruta="/api/medios", **opciones):
    """Pide hasta que lo frenan; cuántas le dieron."""
    for n in range(1000):
        if cliente.get(ruta, **opciones).status_code == 429:
            return n
    raise AssertionError("nunca frenó")


# --- Ajustes


def test_ajustes_por_omision():
    assert ajustes() == Ajustes() == Ajustes(contacto=None, limite=120, proxies=())
    assert ajustes(CONTACTO=" ", WEB_LIMITE="", PROXY="") == Ajustes()


@pytest.mark.parametrize("mal", [
    {"WEB_LIMITE": "x"}, {"WEB_LIMITE": "-1"}, {"WEB_LIMITE": "1.5"}, {"PROXY": "caddy"},
    {"PROXY": "10.0.0.0/33"}, {"PROXY": "10.0.0.5/8"}, {"PROXY": "0.0.0.0/0"},
    {"PROXY": "::/0"},
    {"CONTACTO": "javascript:alert(1)"}, {"CONTACTO": "http://"}, {"CONTACTO": "sin arroba"},
    {"CONTACTO": "a@b"}, {"CONTACTO": "a@b.mx\nX: y"}, {"CONTACTO": 'https://x.mx/"y'},
    {"CONTACTO": "a@b.mx?bcc=c@d.mx"}, {"CONTACTO": "https://[mal"},
])
def test_un_ajuste_malo_no_arranca(mal, tmp_path, monkeypatch, capsys):
    (nombre, valor), = mal.items()
    monkeypatch.setattr(web.uvicorn, "run", lambda *_, **__: pytest.fail("arrancó"))
    monkeypatch.setenv(f"COTEJO_{nombre}", valor)

    with pytest.raises(SystemExit) as salida:
        cli.main(["web", "--db", str(tmp_path / "a.db")])

    assert salida.value.code == 2
    assert f"COTEJO_{nombre}" in capsys.readouterr().err


def test_uvicorn_no_cambia_la_direccion_por_su_cuenta(base, monkeypatch):
    opciones = {}
    monkeypatch.setattr(web.uvicorn, "run", lambda app, **o: opciones.update(o))

    cli.main(["web", "--db", base])

    assert opciones["proxy_headers"] is False


# --- El límite


def test_frena_a_quien_pide_de_mas_y_luego_lo_deja(base, reloj_web):
    uno = desde(web.crear(base, ajustes(WEB_LIMITE="60")))

    assert agotar(uno) == 15  # un cuarto de golpe
    frenada = uno.get("/buscar")
    assert frenada.status_code == 429
    assert frenada.headers["retry-after"] == "1"
    assert "text/html" in frenada.headers["content-type"]
    assert "default-src 'none'" in frenada.headers["content-security-policy"]
    assert set(uno.get("/api/medios").json()) == {"error"}
    assert uno.head("/").status_code == 429

    reloj_web.ahora += 2
    assert agotar(uno) == 2
    reloj_web.ahora += 3600
    assert agotar(uno) == 15


def test_cada_visitante_tiene_su_cuenta(base, reloj_web):
    app = web.crear(base, ajustes(WEB_LIMITE="8"))

    agotar(desde(app, "9.9.9.9"))

    assert desde(app, "9.9.9.8").get("/").status_code == 200


def test_una_red_ipv6_es_un_visitante(base, reloj_web):
    app = web.crear(base, ajustes(WEB_LIMITE="8"))

    agotar(desde(app, "2001:db8:1:2::1"))

    assert desde(app, "2001:db8:1:2:ffff::9").get("/").status_code == 429
    assert desde(app, "2001:db8:1:3::1").get("/").status_code == 200


def test_ipv4_en_ipv6_no_junta_a_todos(base, reloj_web):
    app = web.crear(base, ajustes(WEB_LIMITE="8"))

    agotar(desde(app, "::ffff:9.9.9.9"))

    assert desde(app, "9.9.9.9").get("/").status_code == 429
    assert desde(app, "::ffff:9.9.9.8").get("/").status_code == 200


@pytest.mark.parametrize("ruta", ["/salud", "/estatico/estilo.css"])
def test_lo_que_no_toca_la_base_no_cuenta(base, reloj_web, ruta):
    uno = desde(web.crear(base, ajustes(WEB_LIMITE="4")))

    for _ in range(20):
        assert uno.get(ruta).status_code == 200
    agotar(uno)
    assert uno.get(ruta).status_code == 200


def test_se_puede_apagar(base):
    uno = desde(web.crear(base, ajustes(WEB_LIMITE="0")))

    assert {uno.get("/metodo").status_code for _ in range(200)} == {200}


def test_la_memoria_tiene_tope(monkeypatch, reloj_web):
    monkeypatch.setattr(limite, "MAX_VISITANTES", 100)
    cuentas = limite.Cuentas(60)

    for n in range(1000):
        cuentas.espera(str(n))

    assert len(cuentas) == 100


def test_por_el_tope_no_se_olvida_a_quien_sigue_pidiendo(monkeypatch, reloj_web):
    monkeypatch.setattr(limite, "MAX_VISITANTES", 3)
    cuentas = limite.Cuentas(4)

    assert cuentas.espera("insistente") == 0
    for n in range(20):
        assert cuentas.espera("insistente") > 0
        cuentas.espera(str(n))


# --- Detrás de un proxy


def test_sin_proxy_declarado_la_cabecera_no_sirve_para_evadir(base, reloj_web, caplog):
    uno = desde(web.crear(base, ajustes(WEB_LIMITE="40")))

    with caplog.at_level(logging.WARNING):
        dadas = [uno.get("/metodo", headers={"X-Forwarded-For": f"1.1.1.{n}"}).status_code
                 for n in range(20)]

    assert dadas == [200] * 10 + [429] * 10
    (aviso,) = [r.getMessage() for r in caplog.records if "COTEJO_PROXY" in r.getMessage()]
    assert "1.1.1." not in aviso and "9.9.9.9" not in aviso


def test_con_proxy_cuenta_la_direccion_que_el_pone(base, reloj_web):
    app = web.crear(base, ajustes(WEB_LIMITE="8", PROXY="172.30.0.0/24, 10.0.0.2"))
    for ip in ("172.30.0.7", "10.0.0.2"):
        proxy = desde(app, ip)
        agotar(proxy, headers={"X-Forwarded-For": f"1.1.1.1, 5.5.5.{ip[-1]}"})
        # Lo que escribe el visitante va antes de lo que agrega el proxy.
        assert proxy.get("/", headers={
            "X-Forwarded-For": f"8.8.8.8, 5.5.5.{ip[-1]}"}).status_code == 429
        assert proxy.get("/", headers=[
            ("X-Forwarded-For", "8.8.8.8"),
            ("X-Forwarded-For", f"5.5.5.{ip[-1]}")]).status_code == 429
        assert proxy.get("/", headers={
            "X-Forwarded-For": "5.5.5.200"}).status_code == 200


@pytest.mark.parametrize("valor", ["", "basura", "1.1.1.1, ", "1.1.1.1, x"])
def test_una_cabecera_que_no_vale_cuenta_como_el_proxy(base, reloj_web, valor):
    proxy = desde(web.crear(base, ajustes(WEB_LIMITE="8", PROXY="10.0.0.2")), "10.0.0.2")

    agotar(proxy, headers={"X-Forwarded-For": valor})

    assert proxy.get("/").status_code == 429


# --- Plazo para enviar


@pytest.fixture
def de_verdad(base):
    """La web en un puerto, con uvicorn."""
    import uvicorn

    servidor = uvicorn.Server(uvicorn.Config(
        web.crear(base), host="127.0.0.1", port=0, log_level="error"))
    hilo = threading.Thread(target=servidor.run, daemon=True)
    hilo.start()
    while not servidor.started:
        time.sleep(0.01)
    yield servidor.servers[0].sockets[0].getsockname()
    servidor.should_exit = True
    hilo.join(10)


@pytest.mark.parametrize("ruta", ["/comprobar", "/api/comprobar"])
def test_un_envio_a_medias_se_corta(de_verdad, monkeypatch, ruta):
    monkeypatch.setattr(proteger, "PLAZO_ENVIO", 0.5)
    with socket.create_connection(de_verdad, timeout=10) as conexion:
        conexion.sendall(
            f"POST {ruta} HTTP/1.1\r\nHost: x\r\nContent-Length: 1000\r\n"
            "Content-Type: application/x-www-form-urlencoded\r\n\r\ntexto=".encode())
        inicio, recibido = time.monotonic(), b""
        goteo = threading.Event()

        def gotear():  # mandar algo de vez en cuando no alarga el plazo
            while not goteo.wait(0.1):
                try:
                    conexion.sendall(b"x")
                except OSError:
                    return

        hilo = threading.Thread(target=gotear)
        hilo.start()
        try:
            while trozo := conexion.recv(65536):
                recibido += trozo
        except ConnectionResetError:
            pass
        goteo.set()
        hilo.join()

    assert recibido.startswith(b"HTTP/1.1 408")
    assert time.monotonic() - inicio < 5


def test_un_envio_completo_no_se_corta(de_verdad):
    with socket.create_connection(de_verdad, timeout=10) as conexion:
        conexion.sendall(b"POST /api/comprobar HTTP/1.1\r\nHost: x\r\n"
                         b"Content-Length: 2\r\n\r\n{")
        time.sleep(0.2)
        conexion.sendall(b"}")
        assert conexion.recv(100).startswith(b"HTTP/1.1 200")


# --- Contacto


@pytest.mark.parametrize("contacto, enlace", [
    (CORREO, f"mailto:{CORREO}"),
    ("https://ejemplo.mx/contacto?a=1&b=2", "https://ejemplo.mx/contacto?a=1&amp;b=2"),
])
def test_el_contacto_sale_en_todas_las_paginas_y_en_la_api(base, contacto, enlace):
    uno = desde(web.crear(base, ajustes(CONTACTO=contacto, WEB_LIMITE="0")))

    for ruta in ("/", "/buscar", "/medios", "/comprobar", "/metodo", "/nada"):
        assert f'href="{enlace}"' in uno.get(ruta).text
    assert uno.get("/api/contacto").json() == {"contacto": contacto}
    assert contacto in json.dumps(uno.get("/api/openapi.json").json()["info"]["contact"])


def test_sin_contacto_no_se_inventa(base):
    uno = desde(web.crear(base, ajustes(WEB_LIMITE="0")))

    assert "mailto:" not in uno.get("/metodo").text
    assert uno.get("/api/contacto").json() == {"contacto": None}
    assert "contact" not in uno.get("/api/openapi.json").json()["info"]


def test_el_contacto_no_depende_de_la_base(tmp_path):
    uno = desde(web.crear(str(tmp_path / "no.db"), ajustes(CONTACTO=CORREO)))

    assert CORREO in uno.get("/").text
    assert uno.get("/api/contacto").status_code == 200


def test_cotejo_web_lee_el_entorno(base, monkeypatch):
    apps = []
    monkeypatch.setattr(web.uvicorn, "run", lambda app, **_: apps.append(app))
    monkeypatch.setenv("COTEJO_CONTACTO", CORREO)
    monkeypatch.setenv("COTEJO_WEB_LIMITE", "4")

    cli.main(["web", "--db", base])

    uno = desde(apps[0])
    assert uno.get("/api/contacto").json() == {"contacto": CORREO}
    assert uno.get("/metodo").status_code == 429



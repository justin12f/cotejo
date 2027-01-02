"""El proxy del navegador, contra servidores en 127.0.0.0/8."""

import socket
from contextlib import closing
from http.client import HTTPConnection
from urllib.parse import urlsplit

import pytest

from cotejo import salida
from cotejo.salida import proxy


def pedir(por, url, metodo="GET", cuerpo=None, **cabeceras):
    with closing(HTTPConnection(urlsplit(por).netloc, timeout=5)) as conexion:
        conexion.request(metodo, url, cuerpo, cabeceras)
        respuesta = conexion.getresponse()
        return respuesta.status, respuesta.read()


def tunel(por, destino, datos):
    """Estado del CONNECT y lo que responde el destino."""
    partes = urlsplit(por)
    with socket.create_connection((partes.hostname, partes.port), 5) as conexion:
        conexion.sendall(f"CONNECT {destino} HTTP/1.1\r\n\r\n".encode())
        estado = conexion.recv(12)[-3:]
        conexion.sendall(datos)
        recibido = b""
        try:
            while trozo := conexion.recv(65536):
                recibido += trozo
        except ConnectionResetError:
            pass
        return int(estado), recibido


def test_deja_pasar_al_sitio(servir):
    sitio = servir()
    sitio.rutas["/x?a=1"] = lambda p: p.responder(
        p.cuerpo + p.headers["X-Algo"].encode() + str(p.headers["Proxy-Algo"]).encode()
    )

    with proxy(lambda servidor: servidor == "127.0.0.1") as por:
        respuesta = pedir(
            por, f"{sitio.base}/x?a=1", "POST", b"datos",
            **{"X-Algo": "-si-", "Proxy-Algo": "no"},
        )

    assert respuesta == (200, b"datos-si-None")
    assert sitio.pedidas == [("POST", "/x?a=1")]


def test_tunel(servir):
    sitio = servir()
    peticion = b"GET /x HTTP/1.1\r\nConnection: close\r\n\r\n"

    with proxy(lambda servidor: True) as por:
        estado, recibido = tunel(por, f"127.0.0.1:{sitio.server_port}", peticion)

    assert estado == 200
    assert recibido.endswith(b"hola")


def test_otro_sitio_no_recibe_nada(servir):
    tercero = servir("127.0.0.2")

    with proxy(lambda servidor: servidor == "127.0.0.1") as por:
        assert pedir(por, f"{tercero.base}/x")[0] == 403
        assert tunel(por, f"127.0.0.2:{tercero.server_port}", b"")[0] == 403

    assert tercero.pedidas == []


def test_una_direccion_interna_no_recibe_nada(servir):
    interno = servir(publico=False)

    with proxy(lambda servidor: True) as por:
        assert pedir(por, f"{interno.base}/x")[0] == 502
        assert tunel(por, f"127.0.0.1:{interno.server_port}", b"")[0] == 502

    assert interno.pedidas == []


def test_tope_de_conexiones(servir, monkeypatch):
    monkeypatch.setattr(salida, "MAXIMO_CONEXIONES", 2)
    sitio = servir()

    with proxy(lambda servidor: True) as por:
        estados = [pedir(por, f"{sitio.base}/x")[0] for _ in range(3)]

    assert estados == [200, 200, 403]
    assert len(sitio.pedidas) == 2


def test_tope_de_bytes(servir, monkeypatch):
    monkeypatch.setattr(salida, "MAXIMO_BYTES", 200_000)
    sitio = servir()
    sitio.rutas["/x"] = lambda p: p.responder(b"x" * 5_000_000)

    with proxy(lambda servidor: True) as por:
        _, recibido = tunel(
            por, f"127.0.0.1:{sitio.server_port}", b"GET /x HTTP/1.1\r\n\r\n"
        )

    assert len(recibido) <= 200_000


@pytest.mark.parametrize("url", ["/x", "ftp://127.0.0.1/x", "http://a:x/"])
def test_peticion_sin_sentido(url):
    with proxy(lambda servidor: True) as por:
        assert pedir(por, url)[0] == 400
        assert tunel(por, "[", b"")[0] == 400

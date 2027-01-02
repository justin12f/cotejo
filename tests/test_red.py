"""Conexiones salientes, contra servidores en 127.0.0.0/8. Sin internet."""

import shutil
import socket
import ssl
import subprocess
import time
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

from cotejo import red
from cotejo.cortesia import abrir
from cotejo.red import DireccionNoPermitida, es_publica


def pedir(url, maximo=1000):
    with red.urlopen(Request(url), timeout=5) as respuesta:
        return respuesta.read(maximo)


@pytest.mark.parametrize(
    "direccion, publica",
    [
        ("8.8.8.8", True),
        ("2606:4700::1111", True),
        ("::ffff:8.8.8.8", True),
        ("64:ff9b::808:808", True),
        ("127.0.0.1", False),
        ("0.0.0.0", False),
        ("10.1.2.3", False),
        ("172.17.0.1", False),
        ("192.168.1.1", False),
        ("100.64.0.1", False),
        ("169.254.169.254", False),
        ("224.0.0.1", False),
        ("255.255.255.255", False),
        ("::", False),
        ("::1", False),
        ("fe80::1", False),
        ("fe80::1%1", False),
        ("fc00::1", False),
        ("ff02::1", False),
        ("::ffff:127.0.0.1", False),
        ("::127.0.0.1", False),
        ("64:ff9b::7f00:1", False),
        ("2002:7f00:1::", False),
    ],
)
def test_es_publica(direccion, publica):
    assert es_publica(direccion) is publica


def test_sin_excepciones_por_omision():
    assert red._EXCEPCIONES_DE_PRUEBA == frozenset()


@pytest.mark.parametrize("servidor", ["127.0.0.1", "localhost", "[::ffff:127.0.0.1]"])
def test_no_se_conecta_a_una_direccion_interna(servir, servidor):
    interno = servir(publico=False)

    with pytest.raises(URLError) as error:
        pedir(f"http://{servidor}:{interno.server_port}/x")

    assert isinstance(error.value.reason, DireccionNoPermitida)
    assert interno.pedidas == []


def resolver(monkeypatch, *respuestas):
    """El DNS da una lista de direcciones distinta a cada consulta."""
    consultas = []
    pendientes = list(respuestas)

    def falso(servidor, puerto, *args, **kwargs):
        consultas.append(servidor)
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, puerto))
            for ip in pendientes.pop(0)
        ]

    monkeypatch.setattr(red.socket, "getaddrinfo", falso)
    return consultas


def test_se_conecta_a_la_direccion_revisada(servir, monkeypatch):
    sitio = servir()
    consultas = resolver(monkeypatch, ["127.0.0.1"])

    assert pedir(f"http://medio.test:{sitio.server_port}/x") == b"hola"
    assert consultas == ["medio.test"]  # no se vuelve a preguntar


def test_basta_una_direccion_interna_para_no_conectar(servir, monkeypatch):
    sitio = servir()
    resolver(monkeypatch, ["127.0.0.1", "127.0.0.2"])

    with pytest.raises(URLError, match="pública"):
        pedir(f"http://medio.test:{sitio.server_port}/x")
    assert sitio.pedidas == []


@pytest.mark.parametrize("estado", [301, 302, 303, 307, 308])
def test_cada_redireccion_se_revisa_antes_de_pedirla(servir, estado):
    sitio, interno = servir(), servir(publico=False)
    sitio.rutas["/a"] = lambda p: p.responder(estado=estado, Location="/b")
    sitio.rutas["/b"] = lambda p: p.responder(
        estado=estado, Location=f"{interno.base}/accion"
    )

    with pytest.raises(URLError, match="pública"):
        pedir(f"{sitio.base}/a")

    assert sitio.pedidas == [("GET", "/a"), ("GET", "/b")]
    assert interno.pedidas == []


def test_sigue_una_redireccion_publica(servir):
    sitio = servir()
    sitio.rutas["/a"] = lambda p: p.responder(estado=302, Location="/b")

    with abrir(f"{sitio.base}/a") as respuesta:
        assert respuesta.geturl() == f"{sitio.base}/b"
        assert respuesta.read() == b"hola"


@pytest.mark.parametrize("destino", ["ftp://127.0.0.1:1/x", "file:///etc/hostname"])
def test_no_sigue_otros_esquemas(servir, destino):
    sitio = servir()
    sitio.rutas["/a"] = lambda p: p.responder(estado=302, Location=destino)

    with pytest.raises(URLError):
        pedir(f"{sitio.base}/a")


@pytest.mark.parametrize("url", ["ftp://127.0.0.1/x", "file:///etc/hostname", "data:,x"])
def test_solo_http_y_https(url):
    with pytest.raises(URLError):
        pedir(url)


def test_no_usa_los_proxies_del_entorno(servir, monkeypatch):
    sitio, ajeno = servir(), servir()
    monkeypatch.setenv("http_proxy", ajeno.base)

    assert pedir(f"{sitio.base}/x") == b"hola"
    assert ajeno.pedidas == []


def test_un_error_http_conserva_el_estado(servir):
    sitio = servir()
    sitio.rutas["/x"] = lambda p: p.responder(estado=429)

    with pytest.raises(HTTPError) as error:
        pedir(f"{sitio.base}/x")
    error.value.close()
    assert error.value.code == 429


def gotear(trozo, antes=b""):
    """Nunca termina, pero nunca calla: una espera por lectura no lo corta."""
    def ruta(pagina):
        pagina.wfile.write(antes)
        while True:
            pagina.wfile.write(trozo)
            time.sleep(0.05)
    return ruta


@pytest.mark.parametrize(
    "antes",
    [b"HTTP/1.1 200 OK\r\n\r\n", b"HTTP/1.1 200 OK\r\nX-Larga: ", b""],
    ids=["cuerpo", "cabecera", "estado"],
)
def test_el_plazo_es_de_toda_la_peticion(servir, monkeypatch, antes):
    monkeypatch.setattr(red, "PLAZO_SEGUNDOS", 0.5)
    sitio = servir()
    sitio.rutas["/x"] = gotear(b"a", antes)

    inicio = time.monotonic()
    with pytest.raises(TimeoutError):
        pedir(f"{sitio.base}/x", 100_000)
    assert time.monotonic() - inicio < 3


def test_el_plazo_incluye_las_redirecciones(servir, monkeypatch):
    monkeypatch.setattr(red, "PLAZO_SEGUNDOS", 0.5)
    sitio = servir()

    def lenta(pagina):
        time.sleep(0.2)
        pagina.responder(estado=302, Location=pagina.path + "a")

    for i in range(1, 9):
        sitio.rutas["/" + "a" * i] = lenta

    with pytest.raises((TimeoutError, URLError)):
        pedir(f"{sitio.base}/a")
    assert len(sitio.pedidas) < 5


def test_no_lee_el_cuerpo_de_una_redireccion(servir, tope_memoria):
    sitio = servir()

    def enorme(pagina):
        pagina.send_response(302)
        pagina.send_header("Location", "/b")
        pagina.end_headers()
        while True:
            pagina.wfile.write(b"x" * 1_000_000)

    sitio.rutas["/a"] = enorme

    assert pedir(f"{sitio.base}/a") == b"hola"


@pytest.fixture
def https(tmp_path, monkeypatch):
    """Servidor TLS para medio.test, con un certificado propio; da su puerto."""
    if not shutil.which("openssl"):
        pytest.skip("sin openssl")
    clave, certificado = tmp_path / "clave.pem", tmp_path / "cert.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
         "-subj", "/CN=medio.test", "-addext", "subjectAltName=DNS:medio.test",
         "-keyout", clave, "-out", certificado],
        check=True, capture_output=True,
    )
    contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    contexto.load_cert_chain(certificado, clave)
    escucha = socket.create_server(("127.0.0.1", 0))

    def atender():
        while True:
            try:
                crudo, _ = escucha.accept()
            except OSError:
                return
            try:
                with contexto.wrap_socket(crudo, server_side=True) as conexion:
                    peticion = conexion.recv(65536)
                    conexion.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                    while b"/lenta" in peticion:
                        conexion.sendall(b"a")
                        time.sleep(0.05)
                    conexion.sendall(b"segura")
            except OSError:
                pass

    Thread(target=atender, daemon=True).start()
    confiado = ssl.create_default_context(cafile=certificado)
    confiado.sslsocket_class = red._TLS.sslsocket_class
    monkeypatch.setattr(red, "_TLS", confiado)
    puerto = escucha.getsockname()[1]
    monkeypatch.setattr(red, "_EXCEPCIONES_DE_PRUEBA", {("127.0.0.1", puerto)})
    yield puerto
    escucha.close()


def test_https_comprueba_el_nombre_y_no_la_direccion(https, monkeypatch):
    resolver(monkeypatch, ["127.0.0.1"], ["127.0.0.1"])

    assert pedir(f"https://medio.test:{https}/x") == b"segura"
    with pytest.raises(URLError, match="CERTIFICATE_VERIFY_FAILED"):
        pedir(f"https://otro.test:{https}/x")


def test_el_plazo_tambien_vale_en_https(https, monkeypatch):
    monkeypatch.setattr(red, "PLAZO_SEGUNDOS", 1)
    resolver(monkeypatch, ["127.0.0.1"])

    with pytest.raises(TimeoutError):
        pedir(f"https://medio.test:{https}/lenta", 100_000)

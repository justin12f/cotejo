"""Fixtures compartidas.

Las pruebas del almacén corren contra SQLite y contra Postgres; las de
Postgres se saltan sin `COTEJO_TEST_PG` (un DSN `postgresql://` de una base
desechable). Cada prueba usa su propio esquema y lo borra al terminar.
"""

import os
import resource
import uuid
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from threading import Thread
from urllib.error import HTTPError

import pytest

from cotejo import cortesia
from cotejo import red as modulo_red
from cotejo.almacen import abrir


def _esquema_temporal():
    dsn = os.environ.get("COTEJO_TEST_PG")
    if not dsn:
        pytest.skip("sin COTEJO_TEST_PG")
    import psycopg

    esquema = f"prueba_{uuid.uuid4().hex}"
    with psycopg.connect(dsn, autocommit=True) as db:
        # En public, para que borrar el esquema no se lleve la extensión.
        db.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")
        db.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm SCHEMA public")
        db.execute(f"CREATE SCHEMA {esquema}")
    union = "&" if "?" in dsn else "?"
    try:
        yield f"{dsn}{union}options=-csearch_path%3D{esquema}%2Cpublic"
    finally:
        with psycopg.connect(dsn, autocommit=True) as db:
            db.execute(f"DROP SCHEMA {esquema} CASCADE")


@pytest.fixture(params=["sqlite", "postgres"])
def destino(request, tmp_path):
    """Dónde está la base, como se le daría a `--db`."""
    if request.param == "sqlite":
        yield str(tmp_path / "almacen.db")
    else:
        yield from _esquema_temporal()


@pytest.fixture
def almacen(destino):
    alm = abrir(destino)
    yield alm
    alm.cerrar()


class Reloj:
    """Reloj de mentira: dormir solo adelanta la hora y queda anotado."""

    def __init__(self):
        self.ahora = 1000.0
        self.pausas = []

    def monotonic(self):
        return self.ahora

    def sleep(self, segundos):
        self.pausas.append(segundos)
        self.ahora += segundos


class Respuesta(BytesIO):
    def __init__(self, url, cuerpo=b""):
        super().__init__(cuerpo)
        self.url = url
        self.leidos = 0

    def read(self, *args):
        datos = super().read(*args)
        self.leidos += len(datos)
        return datos

    def geturl(self):
        return self.url


class Red:
    """Sustituye a urlopen; sin configurar, robots.txt responde 404."""

    def __init__(self):
        self.peticiones = []
        self.respuestas = []
        self.errores = {}  # url -> excepción
        self.destinos = {}  # url -> url final tras redirecciones
        self.cuerpos = {}  # url -> bytes

    def __call__(self, peticion, timeout):
        url = peticion.full_url
        self.peticiones.append((url, peticion.get_header("User-agent"), timeout))
        if url in self.errores:
            raise self.errores[url]
        if url.endswith("/robots.txt") and url not in self.cuerpos:
            raise HTTPError(url, 404, "error", Message(), BytesIO(b""))
        respuesta = Respuesta(
            self.destinos.get(url, url), self.cuerpos.get(url, b"<html>hola</html>")
        )
        self.respuestas.append(respuesta)
        return respuesta

    def urls(self):
        return [url for url, _, _ in self.peticiones]

    @property
    def agentes(self):
        return {agente for _, agente, _ in self.peticiones}


@pytest.fixture(autouse=True)
def reloj(monkeypatch):
    """Ninguna prueba espera de verdad ni hereda visitas de otra."""
    falso = Reloj()
    monkeypatch.setattr(cortesia, "time", falso)
    monkeypatch.setattr(cortesia, "_ultimas", {})
    monkeypatch.setattr(cortesia, "_cache_robots", {})
    return falso


@pytest.fixture(autouse=True)
def red(monkeypatch):
    """Ninguna prueba toca la red."""
    falsa = Red()
    monkeypatch.setattr(cortesia, "urlopen", falsa)
    return falsa


@pytest.fixture
def tope_memoria():
    """La prueba no puede pedir más de 500 MB sobre lo que ya usa el proceso."""
    with open("/proc/self/status") as estado:
        [datos] = [int(x.split()[1]) * 1024 for x in estado if x.startswith("VmData")]
    suave, duro = resource.getrlimit(resource.RLIMIT_DATA)
    resource.setrlimit(resource.RLIMIT_DATA, (datos + 500 * 1024**2, duro))
    yield
    resource.setrlimit(resource.RLIMIT_DATA, (suave, duro))


class Sitio(ThreadingHTTPServer):
    """Servidor en 127.0.0.1. `rutas`: qué hace con cada una; anota lo pedido."""

    daemon_threads = True

    def __init__(self, direccion="127.0.0.1"):
        super().__init__((direccion, 0), _Pagina)
        self.rutas = {}  # ruta -> función que recibe el manejador
        self.pedidas = []
        self.lugar = (direccion, self.server_port)
        self.base = f"http://{direccion}:{self.server_port}"

    def handle_error(self, *args):
        pass  # el cliente cortó


class _Pagina(BaseHTTPRequestHandler):
    def _atender(self):
        self.server.pedidas.append((self.command, self.path))
        largo = int(self.headers.get("Content-Length", 0))
        self.cuerpo = self.rfile.read(largo)
        self.server.rutas.get(self.path, _Pagina.responder)(self)

    do_GET = do_POST = _atender

    def responder(self, cuerpo=b"hola", estado=200, **cabeceras):
        self.send_response(estado)
        self.send_header("Content-Length", str(len(cuerpo)))
        for nombre, valor in cabeceras.items():
            self.send_header(nombre, valor)
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, *args):
        pass


@pytest.fixture
def servir(monkeypatch):
    """Abre servidores de verdad y deja a `cotejo.red` llegar a los públicos."""
    sitios = []

    def abrir_sitio(direccion="127.0.0.1", publico=True):
        sitio = Sitio(direccion)
        sitios.append(sitio)
        Thread(target=sitio.serve_forever, args=(0.02,), daemon=True).start()
        if publico:
            monkeypatch.setattr(
                modulo_red,
                "_EXCEPCIONES_DE_PRUEBA",
                modulo_red._EXCEPCIONES_DE_PRUEBA | {sitio.lugar},
            )
        return sitio

    monkeypatch.setattr(cortesia, "urlopen", modulo_red.urlopen)
    yield abrir_sitio
    for sitio in sitios:
        sitio.shutdown()
        sitio.server_close()


@pytest.fixture(autouse=True)
def sin_deepseek(monkeypatch):
    """Ninguna prueba llama a la API de verdad, aunque la máquina tenga clave."""
    from cotejo.analisis import deepseek

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("COTEJO_DEEPSEEK_MODELO", raising=False)
    monkeypatch.setattr(deepseek, "URL", "http://127.0.0.1:9/apagado")

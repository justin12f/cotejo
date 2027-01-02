"""Conexiones a internet: solo a direcciones públicas y con un plazo total.

Los enlaces y las redirecciones los escriben otros. Cada conexión resuelve el
nombre una vez, revisa las direcciones y se conecta a una de esas mismas: un
cambio de DNS entre la revisión y la conexión no sirve de nada. Como cada
redirección abre otra conexión, también se revisa. No se usan proxies.
"""

import ipaddress
import math
import socket
import ssl
import time
from http.client import HTTPConnection, HTTPSConnection
from urllib.request import (
    HTTPDefaultErrorHandler, HTTPErrorProcessor, HTTPHandler, HTTPRedirectHandler,
    HTTPSHandler, OpenerDirector, Request, UnknownHandler,
)

PLAZO_SEGUNDOS = 60  # una petición completa, con sus redirecciones y su lectura

# Pares (dirección, puerto) no públicos que se admiten. Solo para las pruebas,
# que los ponen con monkeypatch: a propósito no hay opción ni variable de entorno.
_EXCEPCIONES_DE_PRUEBA: frozenset[tuple[str, int]] = frozenset()

_IPV6_PUBLICO = ipaddress.ip_network("2000::/3")
_6TO4 = ipaddress.ip_network("2002::/16")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class DireccionNoPermitida(OSError):
    """El nombre lleva a una dirección que no es pública."""


def es_publica(direccion: str) -> bool:
    """Si es una dirección de internet, también mirando la IPv4 que lleve dentro."""
    ip = ipaddress.ip_address(direccion)
    if ip.version == 6:
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip not in _IPV6_PUBLICO or ip in _6TO4:
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


class _ConPlazo:
    """Cada lectura espera, como mucho, lo que quede hasta `fin`."""

    fin = math.inf

    def recv_into(self, *args, **kwargs):
        resto = self.fin - time.monotonic()
        if resto <= 0:
            raise TimeoutError("se agotó el plazo de la petición")
        if resto < self.gettimeout():
            self.settimeout(resto)
        return super().recv_into(*args, **kwargs)


class _Enchufe(_ConPlazo, socket.socket):
    pass


class _EnchufeTLS(_ConPlazo, ssl.SSLSocket):
    pass


_TLS = ssl.create_default_context()
_TLS.set_alpn_protocols(["http/1.1"])
_TLS.sslsocket_class = _EnchufeTLS


def conectar(servidor: str, puerto: int, espera: float, fin: float = math.inf):
    """Socket conectado a `servidor`, si todas sus direcciones son públicas."""
    direcciones = socket.getaddrinfo(servidor, puerto, type=socket.SOCK_STREAM)
    for *_, destino in direcciones:
        if destino[:2] not in _EXCEPCIONES_DE_PRUEBA and not es_publica(destino[0]):
            raise DireccionNoPermitida(f"{servidor}: no es una dirección pública")

    fallo: OSError = OSError(f"{servidor}: sin direcciones")
    for familia, tipo, protocolo, _, destino in direcciones:
        resto = fin - time.monotonic()
        if resto <= 0:
            raise TimeoutError("se agotó el plazo de la petición")
        enchufe = _Enchufe(familia, tipo, protocolo)
        enchufe.settimeout(min(espera, resto))
        enchufe.fin = fin
        try:
            enchufe.connect(destino)
        except OSError as error:
            enchufe.close()
            fallo = error
            continue
        return enchufe
    raise fallo


class _Conexion(HTTPConnection):
    def __init__(self, *args, fin: float, **kwargs):
        super().__init__(*args, **kwargs)
        self._fin = fin

    def connect(self):
        self.sock = conectar(self.host, self.port, self.timeout, self._fin)


class _ConexionTLS(HTTPSConnection):
    def __init__(self, *args, fin: float, **kwargs):
        super().__init__(*args, context=_TLS, **kwargs)
        self._fin = fin

    def connect(self):
        enchufe = conectar(self.host, self.port, self.timeout, self._fin)
        try:
            self.sock = _TLS.wrap_socket(enchufe, server_hostname=self.host)
        except BaseException:
            enchufe.close()
            raise
        self.sock.fin = self._fin


class _HTTP(HTTPHandler):
    def http_open(self, peticion):
        return self.do_open(_Conexion, peticion, fin=peticion.fin)


class _HTTPS(HTTPSHandler):
    def https_open(self, peticion):
        return self.do_open(_ConexionTLS, peticion, fin=peticion.fin)


class _Redirecciones(HTTPRedirectHandler):
    def redirect_request(self, peticion, respuesta, *args):
        nueva = super().redirect_request(peticion, respuesta, *args)
        if nueva is not None:
            nueva.fin = peticion.fin  # el plazo es uno para toda la cadena
            # urllib leería entero el cuerpo de la redirección, sin límite.
            respuesta.close()
        return nueva


# Sin los manejadores de ftp, file, data ni proxies que pone urllib.
_abridor = OpenerDirector()
for _manejador in (
    UnknownHandler, _HTTP, _HTTPS, HTTPDefaultErrorHandler, _Redirecciones,
    HTTPErrorProcessor,
):
    _abridor.add_handler(_manejador())


def urlopen(peticion: Request, timeout: float):
    """Como el de urllib. `timeout` limita cada espera; el plazo, el total."""
    peticion.fin = time.monotonic() + PLAZO_SEGUNDOS
    return _abridor.open(peticion, timeout=timeout)

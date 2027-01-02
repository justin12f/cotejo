"""Proxy local por el que sale el navegador mientras abre una página.

El JavaScript de una página puede pedir lo que quiera. Por aquí solo llega al
sitio de la propia página, con un tope de conexiones y de bytes, y las
direcciones se revisan igual que en el resto de Cotejo (`red`).
"""

import selectors
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer
from urllib.parse import urlsplit

from cotejo import red

ESPERA_SEGUNDOS = 20
MAXIMO_CONEXIONES = 200
MAXIMO_BYTES = 50_000_000  # todo lo que baja y sube una página


class _Servidor(ThreadingTCPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, permitido: Callable[[str], bool]):
        super().__init__(("127.0.0.1", 0), _Manejador)
        self.permitido = permitido
        self._conexiones = MAXIMO_CONEXIONES
        self._bytes = MAXIMO_BYTES
        self._candado = threading.Lock()

    def admitir(self) -> bool:
        with self._candado:
            self._conexiones -= 1
            return self._conexiones >= 0

    def gastar(self, cuantos: int) -> bool:
        with self._candado:
            self._bytes -= cuantos
            return self._bytes >= 0

    def handle_error(self, request, client_address):
        pass  # una conexión cortada a medias: lo normal al cerrar el navegador


class _Manejador(BaseHTTPRequestHandler):
    rbufsize = 0  # lo que siga a las cabeceras se copia desde el socket
    timeout = ESPERA_SEGUNDOS

    def _atender(self) -> None:
        self.close_connection = True
        tunel = self.command == "CONNECT"
        try:
            destino = urlsplit(f"//{self.path}" if tunel else self.path)
            servidor = destino.hostname
            puerto = destino.port or (443 if tunel else 80)
        except ValueError:
            return self.send_error(400)
        if not servidor or destino.scheme != ("" if tunel else "http"):
            return self.send_error(400)
        if not self.server.permitido(servidor) or not self.server.admitir():
            return self.send_error(403)
        try:
            remoto = red.conectar(servidor, puerto, ESPERA_SEGUNDOS)
        except (OSError, ValueError):
            return self.send_error(502)
        with remoto:
            if tunel:
                self.wfile.write(b"HTTP/1.1 200 OK\r\n\r\n")
            else:
                remoto.sendall(self._cabeceras(destino))
            self._copiar(remoto)

    do_CONNECT = do_GET = do_HEAD = do_POST = _atender
    do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _atender

    def _cabeceras(self, destino) -> bytes:
        """Las de la petición, como las espera el servidor de destino."""
        ruta = (destino.path or "/") + (f"?{destino.query}" if destino.query else "")
        lineas = [f"{self.command} {ruta} HTTP/1.1"]
        lineas += [
            f"{nombre}: {valor}"
            for nombre, valor in self.headers.items()
            if nombre.lower() not in ("connection", "keep-alive")
            and not nombre.lower().startswith("proxy-")
        ]
        return ("\r\n".join(lineas) + "\r\nConnection: close\r\n\r\n").encode("latin-1")

    def _copiar(self, remoto) -> None:
        """De un lado al otro hasta que uno cierre o se acabe el cupo."""
        otro = {self.connection: remoto, remoto: self.connection}
        with selectors.DefaultSelector() as selector:
            for enchufe in otro:
                selector.register(enchufe, selectors.EVENT_READ)
            while listos := selector.select(ESPERA_SEGUNDOS):
                for clave, _ in listos:
                    datos = clave.fileobj.recv(65536)
                    if not datos or not self.server.gastar(len(datos)):
                        return
                    otro[clave.fileobj].sendall(datos)

    def log_message(self, *args):
        pass


@contextmanager
def proxy(permitido: Callable[[str], bool]) -> Iterator[str]:
    """URL del proxy, que solo deja pasar a los servidores que `permitido` acepte."""
    with _Servidor(permitido) as servidor:
        hilo = threading.Thread(target=servidor.serve_forever, args=(0.05,), daemon=True)
        hilo.start()
        try:
            yield f"http://127.0.0.1:{servidor.server_address[1]}"
        finally:
            servidor.shutdown()
            hilo.join()

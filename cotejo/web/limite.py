"""Límite de peticiones por visitante."""

import logging
import math
from collections import OrderedDict
from collections.abc import Callable
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from time import monotonic

from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from cotejo.web.ajustes import Ajustes, Red

registro = logging.getLogger("uvicorn.error")
# Al pasar de aquí se olvida al que lleva más tiempo sin pedir nada.
MAX_VISITANTES = 10_000
RAFAGA = 4  # de golpe se puede pedir un cuarto de lo de un minuto
SIN_CUENTA = ("/salud", "/estatico/")  # no tocan la base


def _ip(texto: str) -> IPv4Address | IPv6Address | None:
    try:
        ip = ip_address(texto.strip())
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


class Cuentas:
    """Lo que le queda a cada visitante, solo en memoria."""

    def __init__(self, por_minuto: int):
        self.ritmo = por_minuto / 60
        self.maximo = max(1.0, por_minuto / RAFAGA)
        self._quedan: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._quedan)

    def espera(self, quien: str) -> float:
        """Descuenta una petición; si no le quedan, segundos que debe esperar."""
        ahora = monotonic()
        quedan, antes = self._quedan.pop(quien, (self.maximo, ahora))
        quedan = min(self.maximo, quedan + (ahora - antes) * self.ritmo)
        permitida = quedan >= 1
        self._quedan[quien] = (quedan - permitida, ahora)
        if len(self._quedan) > MAX_VISITANTES:
            self._quedan.popitem(last=False)
        return 0 if permitida else (1 - quedan) / self.ritmo


class Limitar:
    """Responde 429 a quien pide de más."""

    def __init__(
        self, app: ASGIApp, ajustes: Ajustes, respuesta: Callable[[Request], Response]
    ):
        self.app = app
        self.proxies: tuple[Red, ...] = ajustes.proxies
        self.cuentas = Cuentas(ajustes.limite) if ajustes.limite else None
        self.respuesta = respuesta
        self.avisado = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and self.cuentas is not None
            and not scope["path"].startswith(SIN_CUENTA)
        ):
            espera = self.cuentas.espera(self._quien(scope))
            if espera:
                respuesta = self.respuesta(Request(scope))
                respuesta.headers["Retry-After"] = str(math.ceil(espera))
                await respuesta(scope, receive, send)
                return
        await self.app(scope, receive, send)

    def _quien(self, scope: Scope) -> str:
        """La IP de quien pide; en IPv6, su red, que es lo que se le da a cada uno.

        X-Forwarded-For la puede escribir cualquiera. Solo vale si la conexión
        viene de un proxy declarado, y de ella solo el último valor: es el que
        puso ese proxy.
        """
        directa = (scope.get("client") or ("",))[0]
        ip = _ip(directa)
        reenviada = Headers(scope=scope).getlist("x-forwarded-for")
        if reenviada:
            if ip is not None and any(ip in red for red in self.proxies):
                ip = _ip(reenviada[-1].rpartition(",")[2]) or ip
            elif not self.avisado:
                self.avisado = True
                registro.warning(
                    "Llega X-Forwarded-For de una dirección que no está en COTEJO_PROXY"
                    " y no se usa. Si hay un proxy delante, decláralo: si no, todos sus"
                    " visitantes comparten un solo límite.")
        if ip is None:
            return directa
        return str(ip_network((ip, 64), strict=False) if ip.version == 6 else ip)

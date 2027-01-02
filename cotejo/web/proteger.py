"""Lo que se aplica a todas las respuestas, también a las de error."""

import asyncio
from time import monotonic

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Una prueba ocupa unos 3 kB.
MAX_CUERPO = 64 * 1024
PLAZO_ENVIO = 10  # segundos para recibirlo entero
CABECERAS = {
    # Sin guiones, y nada de otros sitios: aunque se colara HTML, no haría nada.
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self';"
        " base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    # Un medio no se entera de qué nota o búsqueda llevó hasta él.
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
}


class Proteger:
    """Pone las cabeceras, limita lo que se recibe y cuánto tarda, y responde a HEAD."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        sin_cuerpo = scope["method"] == "HEAD"
        declarado = Headers(scope=scope).get("content-length", "")
        recibido = int(declarado) if declarado.isdecimal() else 0
        hasta = monotonic() + PLAZO_ENVIO
        completo = False

        async def recibir() -> Message:
            nonlocal recibido, completo
            # Falla al leer el cuerpo, dentro de la aplicación, que da la respuesta.
            if recibido > MAX_CUERPO:
                raise HTTPException(413)
            if completo:  # ya solo puede llegar que se fue: sin plazo
                return await receive()
            try:
                async with asyncio.timeout(hasta - monotonic()):
                    mensaje = await receive()
            except TimeoutError:
                # Sin cerrar, quedaría esperando el resto.
                raise HTTPException(408, headers={"Connection": "close"}) from None
            completo = not mensaje.get("more_body", False)
            if not declarado:
                recibido += len(mensaje.get("body", b""))
                if recibido > MAX_CUERPO:
                    raise HTTPException(413)
            return mensaje

        async def enviar(mensaje: Message) -> None:
            if mensaje["type"] == "http.response.start":
                MutableHeaders(scope=mensaje).update(CABECERAS)
            elif sin_cuerpo and mensaje["type"] == "http.response.body":
                mensaje = {**mensaje, "body": b""}
            await send(mensaje)

        if sin_cuerpo:
            scope = {**scope, "method": "GET"}
        await self.app(scope, recibir, enviar)

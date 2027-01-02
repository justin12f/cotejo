"""Cliente mínimo de DeepSeek. Opcional: sin DEEPSEEK_API_KEY no se usa.

Forma de la API, nombres de modelo y errores según https://api-docs.deepseek.com,
consultada el 1 de enero de 2027. Nunca reintenta por su cuenta: cada petición
cuenta para el tope, salga como salga.
"""

import json
import os
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

URL = "https://api.deepseek.com/chat/completions"
MODELO = "deepseek-flash"
VARIABLE_CLAVE = "DEEPSEEK_API_KEY"
ESPERA_SEGUNDOS = 120
MAXIMO_RESPUESTA = 1024 * 1024  # bytes
# Llamadas por ejecución: lo normal y lo que nadie puede pasar.
LLAMADAS = 20
TOPE_LLAMADAS = 200

MOTIVOS = {
    401: "no acepta la clave",
    402: "la cuenta no tiene saldo",
    403: "no permite la petición",
    429: "pide ir más despacio",
}


class Detenido(Exception):
    """No tiene sentido seguir llamando en esta ejecución."""


class TopeAlcanzado(Detenido):
    """Se hicieron todas las llamadas permitidas."""


class Pasajero(Exception):
    """No hubo respuesta que leer: falló la conexión, el servicio o la petición."""


class Inservible(Exception):
    """Respondió, pero no con lo que se le pidió. Pudo cobrarse: lleva el uso."""

    def __init__(self, mensaje: str, uso: "Uso | None" = None):
        super().__init__(mensaje)
        self.uso = uso or Uso()


@dataclass
class Uso:
    """Tokens, según la API."""

    entrada: int = 0
    cache: int = 0  # de los de entrada, los que ya tenía
    salida: int = 0

    def sumar(self, otro: "Uso") -> None:
        self.entrada += otro.entrada
        self.cache += otro.cache
        self.salida += otro.salida


@dataclass
class Respuesta:
    datos: object  # el JSON que escribió el modelo: sin revisar
    uso: Uso


class _SinRedirigir(HTTPRedirectHandler):
    """urllib repetiría la clave ante el sitio de destino."""

    def redirect_request(self, *args):
        return None


_abrir = build_opener(ProxyHandler({}), _SinRedirigir).open


def clave_del_entorno() -> str | None:
    return (os.environ.get(VARIABLE_CLAVE) or "").strip() or None


def _uso(datos: dict) -> Uso:
    uso = datos.get("usage")

    def leer(clave: str) -> int:
        valor = uso.get(clave) if isinstance(uso, dict) else None
        # El límite: que una cifra absurda quepa en la base.
        return valor if type(valor) is int and 0 <= valor < 2**31 else 0

    return Uso(
        leer("prompt_tokens"), leer("prompt_cache_hit_tokens"),
        leer("completion_tokens"),
    )


class DeepSeek:
    """Hace como mucho `maximo` peticiones en toda su vida."""

    def __init__(self, clave: str, maximo: int = LLAMADAS):
        # http.client repite en su error una cabecera mal formada, clave incluida.
        if not clave or not all("!" <= c <= "~" for c in clave):
            raise ValueError(f"{VARIABLE_CLAVE} está vacía o tiene caracteres raros")
        if not 1 <= maximo <= TOPE_LLAMADAS:
            raise ValueError(f"las llamadas van de 1 a {TOPE_LLAMADAS}")
        self._clave = clave
        self.modelo = os.environ.get("COTEJO_DEEPSEEK_MODELO") or MODELO
        self.maximo = maximo
        self.llamadas = 0

    def _enviar(self, cuerpo: dict) -> bytes:
        if self.llamadas >= self.maximo:
            raise TopeAlcanzado(f"se llegó al tope de {self.maximo} llamadas")
        self.llamadas += 1
        peticion = Request(
            URL,
            data=json.dumps(cuerpo).encode("ascii"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._clave}",
            },
        )
        try:
            with _abrir(peticion, timeout=ESPERA_SEGUNDOS) as respuesta:
                crudo = respuesta.read(MAXIMO_RESPUESTA + 1)
        except HTTPError as error:
            # El cuerpo del error no se enseña: puede citar parte de la clave.
            error.close()
            # 400 y 422: la petición o el nombre del modelo; no es culpa de la nota.
            if error.code in (400, 422) or error.code >= 500:
                raise Pasajero(f"DeepSeek respondió {error.code}") from None
            motivo = MOTIVOS.get(error.code, "respuesta inesperada")
            raise Detenido(f"DeepSeek respondió {error.code}: {motivo}") from None
        except (OSError, HTTPException) as error:
            raise Pasajero(f"sin respuesta de DeepSeek: {type(error).__name__}") from None
        if len(crudo) > MAXIMO_RESPUESTA:
            raise Pasajero("la respuesta de DeepSeek es demasiado larga")
        return crudo

    def pedir(self, sistema: str, datos: dict, max_tokens: int) -> Respuesta:
        """Manda `datos` como JSON, aparte de las instrucciones de `sistema`.

        Lanza `Detenido`, `Pasajero` o `Inservible`.
        """
        crudo = self._enviar({
            "model": self.modelo,
            "messages": [
                {"role": "system", "content": sistema},
                {"role": "user", "content": json.dumps(datos, ensure_ascii=False)},
            ],
            # Por omisión razona antes de responder, y eso también se cobra.
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "temperature": 0,
            "max_tokens": max_tokens,
            "stream": False,
        })
        try:
            sobre = json.loads(crudo)
            opcion = sobre["choices"][0]
            motivo, contenido = opcion["finish_reason"], opcion["message"]["content"]
            uso = _uso(sobre)
        except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
            raise Pasajero("respuesta de DeepSeek ininteligible") from None
        if motivo in ("insufficient_system_resource", "aborted"):
            raise Pasajero("DeepSeek no terminó la respuesta")
        if motivo != "stop":  # cortada por larga o filtrada
            raise Inservible("la respuesta quedó incompleta", uso)
        try:
            return Respuesta(json.loads(contenido), uso)
        except (ValueError, TypeError, RecursionError):
            raise Inservible("el modelo no respondió con JSON", uso) from None

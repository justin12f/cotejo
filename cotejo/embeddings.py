"""Vectores de texto con el Ollama local."""

import json
import math
import os
from collections.abc import Callable
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

URL_OLLAMA = "http://127.0.0.1:11434/api/embed"
MODELO = "bge-m3"
MAXIMO_CARACTERES = 8000
# La primera llamada carga el modelo y en CPU puede tardar.
ESPERA_SEGUNDOS = 120
# Fallos seguidos tras los que se deja de insistir.
FALLOS_OLLAMA = 3

Embeber = Callable[[str], list[float] | None]

# Sin proxies: el texto no debe salir de la máquina.
_abrir = build_opener(ProxyHandler({})).open


def modelo_actual() -> str:
    """El modelo con el que se calculan los vectores."""
    return os.environ.get("COTEJO_MODELO") or MODELO


def embeber(texto: str) -> list[float] | None:
    """Vector del texto; None si Ollama no responde o responde mal."""
    cuerpo = {
        "model": modelo_actual(),
        "input": texto[:MAXIMO_CARACTERES],
    }
    peticion = Request(
        URL_OLLAMA,
        data=json.dumps(cuerpo).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with _abrir(peticion, timeout=ESPERA_SEGUNDOS) as respuesta:
            vector = json.load(respuesta)["embeddings"][0]
        if not vector or not all(math.isfinite(x) for x in vector):
            return None
        return [float(x) for x in vector]
    except HTTPError as error:
        error.close()
        return None
    except Exception:
        # Sin vector la nota queda pendiente; la captura sigue.
        return None


def recordar(funcion: Embeber) -> Embeber:
    """Envuelve `funcion` para no calcular dos veces seguidas el mismo texto.

    Se pasa a `clasificar` y, después de guardar, se vuelve a llamar con el
    texto de la nota para obtener el vector.
    """
    ultimo: tuple[str, list[float] | None] | None = None

    def con_memoria(texto: str) -> list[float] | None:
        nonlocal ultimo
        if ultimo is None or ultimo[0] != texto:
            ultimo = (texto, funcion(texto))
        return ultimo[1]

    return con_memoria

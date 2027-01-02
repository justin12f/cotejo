"""Ejecuta una función en otro proceso, con plazo y tope de memoria.

Para los lectores de contenido ajeno (HTML, RSS): si uno se atasca o pide
demasiada memoria se pierde esa página, no la ronda.
"""

import multiprocessing
import pickle
import resource
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")

# forkserver: cada proceso sale de uno limpio, sin la conexión a la base ni los
# hilos de este, y con los lectores ya importados.
_CONTEXTO = multiprocessing.get_context("forkserver")
_CONTEXTO.set_forkserver_preload(["cotejo.limpiar", "cotejo.descubrir"])


def _hijo(emisor, memoria: int, funcion: Callable, args: tuple) -> None:
    resource.setrlimit(resource.RLIMIT_DATA, (memoria, memoria))
    try:
        emisor.send((True, funcion(*args)))
    except Exception as error:
        try:
            pickle.loads(pickle.dumps(error))
        except Exception:
            error = RuntimeError(repr(error))
        emisor.send((False, error))


def aislar(funcion: Callable[..., T], *args, plazo: float, memoria: int) -> T:
    """Lo que devuelva `funcion(*args)`, o su error.

    TimeoutError si pasan `plazo` segundos; `memoria` va en bytes.
    """
    receptor, emisor = _CONTEXTO.Pipe(duplex=False)
    proceso = _CONTEXTO.Process(
        target=_hijo, args=(emisor, memoria, funcion, args), daemon=True
    )
    try:
        proceso.start()
        emisor.close()
        if not receptor.poll(plazo):
            raise TimeoutError(f"no terminó en {plazo} segundos")
        try:
            bien, valor = receptor.recv()
        except EOFError:
            raise RuntimeError("el proceso murió sin responder") from None
    finally:
        emisor.close()
        receptor.close()
        if proceso.pid is not None:
            proceso.kill()
            proceso.join()
    if not bien:
        raise valor
    return valor

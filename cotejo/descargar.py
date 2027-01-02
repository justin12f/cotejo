"""Descarga de páginas con obscura, respetando robots.txt.

Se usa `obscura mcp` y no `obscura fetch` porque solo el primero dice con qué
estado HTTP y en qué URL cargó la página que entrega. A cambio no revisa
robots.txt: de eso se encarga `cortesia` antes de cada petición.
"""

import json
import os
import re
import resource
import string
import subprocess
import threading
from collections import deque
from collections.abc import Callable
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlsplit

from cotejo.cortesia import AGENTE, ErrorDescarga, abrir, exigir_permiso, turno
from cotejo.descubrir import normalizar
from cotejo.limpiar import MAXIMO_HTML
from cotejo.salida import proxy

ESPERA_SEGUNDOS = 60

# Memoria de datos de obscura. Al arrancar ya reserva 1.1 GB, casi sin usarlos:
# a la página le quedan unos 700 MB.
MEMORIA = 1792 * 1024**2
# La página controla su JavaScript: la salida se limita también al leerla.
MAXIMO_SALIDA = 40_000_000
# Solo para las pruebas, que lo ponen con monkeypatch.
_OPCIONES_DE_PRUEBA: tuple[str, ...] = ()

HTML = f"""
(() => {{
  const html = document.documentElement.outerHTML;
  if (html.length > {MAXIMO_HTML}) throw new Error("la página es demasiado grande");
  return html;
}})()
"""
# Termina cuando el HTML lleva segundo y medio sin cambiar, o a los 5 segundos.
ESPERAR_HTML_ESTABLE = """
new Promise(listo => {
  const inicio = Date.now();
  let anterior = "", iguales = 0;
  const mirar = () => {
    const html = document.documentElement.outerHTML;
    iguales = html === anterior ? iguales + 1 : 0;
    anterior = html;
    if (iguales >= 6 || Date.now() - inicio > 5000) listo("");
    else setTimeout(mirar, 250);
  };
  mirar();
})
"""

# Ids de las llamadas a obscura cuya respuesta importa.
NAVEGAR, LEER_HTML, LEER_PETICIONES = 1, 3, 4

# Recibe una URL y devuelve el HTML de la página.
Descargador = Callable[[str], str]


def _es_web(url: str) -> bool:
    return url.lower().startswith(("http://", "https://"))


def _mismo_sitio(uno: str, otro: str) -> bool:
    """Si dos servidores son el mismo, o uno es subdominio del otro."""
    a, b = (servidor.removeprefix("www.") for servidor in (uno, otro))
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def _misma_pagina(una: str, otra: str) -> bool:
    """Si dos URL solo difieren en esquema, subdominio, rastreo o `/` final."""
    a, b = (urlsplit(normalizar(url)) for url in (una, otra))
    return (
        _mismo_sitio(a.hostname or "", b.hostname or "")
        and unquote(a.path).rstrip("/") == unquote(b.path).rstrip("/")
        and unquote(a.query) == unquote(b.query)
    )


def _exigir_misma_pagina(url: str, final: str) -> None:
    """Archivar otra página como si fuera `url` inventaría un cambio."""
    if not _misma_pagina(url, final):
        raise ErrorDescarga(f"{url}: redirige a otra página: {final}")


def _comprobar(url: str) -> str:
    """URL final de la página, si responde bien y robots.txt la permite."""
    try:
        # Solo se codifica lo que no es ASCII, como las tildes de una ruta.
        codificada = quote(url, safe=string.punctuation)
        exigir_permiso(codificada)  # antes de pedir la página
        with abrir(codificada) as respuesta:
            final = respuesta.geturl()
        if not _es_web(final):
            raise ErrorDescarga(f"{url}: redirige fuera de http: {final!r}")
        _exigir_misma_pagina(codificada, final)
        exigir_permiso(final)
    except ErrorDescarga:
        raise
    except Exception as error:
        estado = None
        if isinstance(error, HTTPError):
            estado = error.code
            error.close()
        raise ErrorDescarga(
            f"{url}: no se pudo comprobar: {error}", estado
        ) from error
    return final


def _llamada(id: int, herramienta: str, **argumentos) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": id,
        "method": "tools/call",
        "params": {"name": herramienta, "arguments": argumentos},
    }


def _leer(salida: str) -> dict[int, str]:
    """Texto de la respuesta a cada llamada, por id."""
    textos = {}
    # splitlines() también cortaría en U+2028 y otros que el HTML puede traer.
    for linea in salida.split("\n"):
        if not linea.strip():
            continue
        respuesta = json.loads(linea)
        if respuesta.get("id") not in (NAVEGAR, LEER_HTML, LEER_PETICIONES):
            continue
        resultado = respuesta["result"]
        texto = resultado["content"][0]["text"]
        if resultado.get("isError"):
            raise ErrorDescarga(f"obscura falló: {texto}")
        textos[respuesta["id"]] = texto
    return textos


def _entorno() -> dict[str, str]:
    """El de Cotejo, sin su configuración ni lo que abriría otra salida a la red."""
    return {
        nombre: valor
        for nombre, valor in os.environ.items()
        if not nombre.startswith("COTEJO_")
        and not nombre.upper().endswith("_PROXY")
        and nombre != "OBSCURA_ALLOW_PRIVATE_NETWORK"
    }


def _ejecutar(comando: list[str], entrada: str) -> subprocess.CompletedProcess:
    """Como `subprocess.run`, con tope de memoria y de salida."""
    proceso = subprocess.Popen(
        comando,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_entorno(),
    )
    vencido = threading.Event()

    def cortar() -> None:
        vencido.set()
        proceso.kill()

    alarma = threading.Timer(ESPERA_SEGUNDOS, cortar)
    # De los avisos solo interesa el final; hay que leerlos para que no se atasque.
    avisos: deque[bytes] = deque(maxlen=2)
    lector = threading.Thread(
        target=lambda: avisos.extend(iter(lambda: proceso.stderr.read1(4096), b"")),
        daemon=True,
    )
    with proceso:
        try:
            # Antes de darle la página: hasta entonces no corre nada ajeno.
            resource.prlimit(proceso.pid, resource.RLIMIT_DATA, (MEMORIA, MEMORIA))
            alarma.start()
            lector.start()
            try:
                proceso.stdin.write(entrada.encode())
                proceso.stdin.close()
            except BrokenPipeError:
                pass  # murió antes de leer: lo dirá su código
            salida = proceso.stdout.read(MAXIMO_SALIDA + 1)
            if len(salida) > MAXIMO_SALIDA:
                raise ValueError("obscura devolvió demasiados datos")
            codigo = proceso.wait()
        finally:
            alarma.cancel()
            proceso.kill()
            if lector.ident is not None:
                lector.join()
    if vencido.is_set():
        raise subprocess.TimeoutExpired(comando, ESPERA_SEGUNDOS)
    return subprocess.CompletedProcess(
        comando, codigo, salida.decode("utf-8", "replace"),
        b"".join(avisos).decode("utf-8", "replace"),
    )


def _navegar(url: str) -> tuple[int, str, str]:
    """Estado HTTP, URL final y HTML de la página que cargó obscura."""
    mensajes = [
        {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "cotejo", "version": "0.1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        _llamada(NAVEGAR, "browser_navigate", url=url),
        # Si la página no deja esperar, se toma el HTML que haya.
        _llamada(
            2, "browser_evaluate", expression=ESPERAR_HTML_ESTABLE, timeoutMs=10_000
        ),
        _llamada(LEER_HTML, "browser_evaluate", expression=HTML),
        _llamada(LEER_PETICIONES, "browser_network_requests"),
    ]
    try:
        sitio = urlsplit(url).hostname or ""
        with turno(url), proxy(lambda otro: _mismo_sitio(otro, sitio)) as salida:
            proceso = _ejecutar(
                ["obscura", "mcp", "--user-agent", AGENTE, "--proxy", salida,
                 *_OPCIONES_DE_PRUEBA],
                "".join(json.dumps(mensaje) + "\n" for mensaje in mensajes),
            )
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise ErrorDescarga(f"{url}: no se pudo bajar: {error}") from error

    if proceso.returncode != 0:
        motivo = proceso.stderr.strip() or f"código {proceso.returncode}"
        raise ErrorDescarga(f"{url}: obscura falló: {motivo}")
    try:
        textos = _leer(proceso.stdout)
        html, peticiones = textos[LEER_HTML], textos[LEER_PETICIONES]
    except ErrorDescarga as error:
        raise ErrorDescarga(f"{url}: {error}") from error
    except (ValueError, LookupError, TypeError, AttributeError) as error:
        raise ErrorDescarga(
            f"{url}: respuesta de obscura ininteligible: {error!r}"
        ) from error

    # La primera petición de la lista es la propia página; el resto, sus partes.
    documento = re.match(r"\[(\d{3})\] GET (\S+)", peticiones)
    if documento is None:
        raise ErrorDescarga(f"{url}: obscura no informó el estado HTTP")
    return int(documento[1]), documento[2], html


def obscura(url: str) -> str:
    """HTML de la página según obscura, ya ejecutado su JavaScript.

    No se disfraza ni usa proxies: si el sitio bloquea, se respeta.
    Antes revisa robots.txt y pide la página con urllib, para no abrir el
    navegador ante un error HTTP o una redirección a otra página. Como la
    segunda petición puede acabar distinto, se vuelve a mirar en ella.
    """
    if not _es_web(url):
        raise ErrorDescarga(f"{url!r}: solo se admiten URL http y https")
    estado, final, html = _navegar(_comprobar(url))

    if not 200 <= estado < 300:
        raise ErrorDescarga(f"{url}: respondió {estado} a obscura", estado)
    _exigir_misma_pagina(url, final)
    if not html.strip():
        raise ErrorDescarga(f"{url}: respuesta vacía")
    return html

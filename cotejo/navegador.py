"""Descarga con Chrome (Node y Puppeteer), para sitios que obscura no pinta.

Opcional: solo lo usan las fuentes con `descargador = "navegador"`. Sigue las
mismas reglas que `descargar.obscura`: robots.txt, pausas, `cotejo/0.1`, la misma
salida a la red, el mismo tope de memoria y ningún intento de sortear un bloqueo. Ver docs/navegador.md.
"""

import json
import os
import resource
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

from cotejo.cortesia import AGENTE, ErrorDescarga, exigir_permiso, turno
from cotejo.descargar import (
    ESPERA_SEGUNDOS, MAXIMO_SALIDA, MEMORIA, _comprobar, _entorno, _es_web,
    _mismo_sitio,
)
from cotejo.salida import proxy

GUION = Path(__file__).resolve().parent.parent / "node" / "navegar.mjs"
DEPENDENCIAS = GUION.parent / "node_modules" / "puppeteer-core"
ORDEN = ["node", str(GUION)]
NAVEGADORES = (
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
)

MAX_HTML = 5 * 1024 * 1024  # el HTML ya pintado
MAX_PETICIONES = 100


def buscar_chrome() -> str | None:
    """La variable COTEJO_CHROME o el primer Chrome o Chromium instalado."""
    return os.environ.get("COTEJO_CHROME") or next(
        filter(None, map(shutil.which, NAVEGADORES)), None
    )


def _requisitos(url: str) -> str:
    """Ruta de Chrome, si está todo lo necesario."""
    if not shutil.which(ORDEN[0]):
        raise ErrorDescarga(f"{url}: el descargador `navegador` necesita Node")
    if not DEPENDENCIAS.is_dir():
        raise ErrorDescarga(f"{url}: faltan dependencias: `npm ci` en {GUION.parent}")
    chrome = buscar_chrome()
    if not chrome:
        raise ErrorDescarga(f"{url}: no hay Chrome ni Chromium (COTEJO_CHROME)")
    return chrome


def _permitida(url: str, pagina: str) -> bool:
    """Si la página puede pedir `url`: solo a su propio sitio y según robots.txt."""
    try:
        servidor, sitio = (urlsplit(cada).hostname or "" for cada in (url, pagina))
        if not _mismo_sitio(servidor, sitio):
            return False
        exigir_permiso(url)
    except Exception:
        return False
    return True


def _conversar(url: str, trabajo: dict, aprobados: set[str]) -> dict:
    """Ejecuta el guion, contesta sus preguntas y devuelve su resultado.

    En `aprobados` quedan los servidores a los que el proxy deja llegar.
    """
    vencido = threading.Event()
    with tempfile.TemporaryFile() as errores:
        proceso = subprocess.Popen(
            ORDEN, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errores,
            encoding="utf-8", errors="replace", env=_entorno(),
        )

        def cortar() -> None:
            vencido.set()
            proceso.terminate()  # así puppeteer cierra Chrome
            try:
                proceso.wait(5)
            except subprocess.TimeoutExpired:
                proceso.kill()

        def enviar(mensaje: dict) -> None:
            proceso.stdin.write(json.dumps(mensaje) + "\n")
            proceso.stdin.flush()

        alarma = threading.Timer(ESPERA_SEGUNDOS, cortar)
        alarma.start()
        try:
            # Antes de darle la página. Chrome lo hereda: vale para cada proceso.
            resource.prlimit(proceso.pid, resource.RLIMIT_DATA, (MEMORIA, MEMORIA))
            enviar(trabajo)
            while linea := proceso.stdout.readline(MAXIMO_SALIDA):
                mensaje = json.loads(linea)
                if "permiso" not in mensaje:
                    return mensaje
                permitida = _permitida(mensaje["permiso"], url)
                if permitida:
                    aprobados.add(urlsplit(mensaje["permiso"]).hostname)
                enviar({"permitida": permitida})
            proceso.wait()
        finally:
            alarma.cancel()
            try:
                proceso.communicate(timeout=10)
            except (subprocess.TimeoutExpired, OSError, ValueError):
                proceso.kill()
                proceso.wait()

        if vencido.is_set():
            raise ErrorDescarga(f"{url}: el navegador tardó demasiado")
        errores.seek(0)
        motivo = errores.read()[-2000:].decode("utf-8", "replace").strip()
        raise ErrorDescarga(
            f"{url}: el navegador falló (código {proceso.returncode}): {motivo}"
        )


def navegador(url: str) -> str:
    """HTML de la página pintada por Chrome."""
    if not _es_web(url):
        raise ErrorDescarga(f"{url!r}: solo se admiten URL http y https")
    chrome = _requisitos(url)
    final = _comprobar(url)  # robots.txt, estado HTTP y redirecciones

    aprobados: set[str] = set()
    trabajo = {
        "url": final,
        "agente": AGENTE,
        "chrome": chrome,
        # Menos que la alarma, para que el guion alcance a cerrar Chrome.
        "plazoMs": int(ESPERA_SEGUNDOS * 800),
        "maxHtml": MAX_HTML,
        "maxPeticiones": MAX_PETICIONES,
    }
    try:
        with turno(final), proxy(aprobados.__contains__) as salida:
            resultado = _conversar(final, trabajo | {"proxy": salida}, aprobados)
        error = resultado.get("error")
        estado = resultado.get("estado")
        if error is not None:
            raise ErrorDescarga(f"{url}: {error}", estado)
        html = resultado["html"]
        if not isinstance(estado, int) or not isinstance(html, str):
            raise TypeError(resultado)
    except ErrorDescarga:
        raise
    except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
        raise ErrorDescarga(
            f"{url}: respuesta del navegador ininteligible: {error!r}"
        ) from error

    if not 200 <= estado < 300:
        raise ErrorDescarga(f"{url}: respondió {estado} al navegador", estado)
    if not html.strip():
        raise ErrorDescarga(f"{url}: respuesta vacía")
    return html

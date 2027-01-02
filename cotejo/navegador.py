"""Descarga con Chrome (Node y Puppeteer), para sitios que obscura no pinta.

Opcional: solo lo usan las fuentes con `descargador = "navegador"`. Sigue las
mismas reglas que `descargar.obscura`: robots.txt, pausas, `cotejo/0.1` y
ningún intento de sortear un bloqueo. Ver docs/navegador.md.
"""

import json
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

from cotejo.cortesia import AGENTE, ErrorDescarga, exigir_permiso, turno
from cotejo.descargar import ESPERA_SEGUNDOS, _comprobar, _es_web

GUION = Path(__file__).resolve().parent.parent / "node" / "navegar.mjs"
DEPENDENCIAS = GUION.parent / "node_modules" / "puppeteer-core"
ORDEN = ["node", str(GUION)]
NAVEGADORES = (
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
)

MAX_BYTES = 15 * 1024 * 1024  # todo lo que baja una página
MAX_HTML = 5 * 1024 * 1024  # el HTML ya pintado
MAX_PETICIONES = 100
# Servidores privados a los que sí se puede llegar. Solo para las pruebas.
PRIVADAS_PERMITIDAS: tuple[str, ...] = ()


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


def _mismo_sitio(una: str, otra: str) -> bool:
    a, b = (
        (urlsplit(url).hostname or "").removeprefix("www.") for url in (una, otra)
    )
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def _permiso(url: str, pagina: str) -> dict:
    """Si la página puede pedir `url`. A terceros no se les mira robots.txt."""
    mismo = _mismo_sitio(url, pagina)
    permitida = True
    if mismo:
        try:
            exigir_permiso(url)
        except Exception:
            permitida = False
    return {"permitida": permitida, "mismoSitio": mismo}


def _conversar(url: str, trabajo: dict) -> dict:
    """Ejecuta el guion, contesta sus preguntas y devuelve su resultado."""
    vencido = threading.Event()
    with tempfile.TemporaryFile() as errores:
        proceso = subprocess.Popen(
            ORDEN, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errores,
            encoding="utf-8", errors="replace",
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
            enviar(trabajo)
            for linea in proceso.stdout:
                mensaje = json.loads(linea)
                if "permiso" not in mensaje:
                    return mensaje
                enviar(_permiso(mensaje["permiso"], url))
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

    trabajo = {
        "url": final,
        "agente": AGENTE,
        "chrome": chrome,
        # Menos que la alarma, para que el guion alcance a cerrar Chrome.
        "plazoMs": int(ESPERA_SEGUNDOS * 800),
        "maxBytes": MAX_BYTES,
        "maxHtml": MAX_HTML,
        "maxPeticiones": MAX_PETICIONES,
        "permitidas": list(PRIVADAS_PERMITIDAS),
    }
    try:
        with turno(final):
            resultado = _conversar(final, trabajo)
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

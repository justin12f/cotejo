"""Una ronda: descubrir, descargar, limpiar, deduplicar, guardar, agrupar y sellar."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

from cotejo.agrupar import UMBRAL_TEMA, agrupar, completar_vectores
from cotejo.almacen.base import Almacen, Excluida
from cotejo.cortesia import SitioOmitido
from cotejo.deduplicar import clasificar
from cotejo.descargar import Descargador, ErrorDescarga
from cotejo.descubrir import descubrir
from cotejo.embeddings import FALLOS_OLLAMA, Embeber, recordar
from cotejo.limpiar import limpiar_aparte
from cotejo.modelos import Fuente
from cotejo.sello import CadenaRota, sellar

RECHAZOS_403 = 3
DESAPARECIDA = (404, 410)
# Una fuente no puede quedarse con la ronda: lo que falte, en la siguiente.
MAXIMO_INTENTOS = 200  # notas nuevas que se intentan por fuente
PLAZO_FUENTE = 30 * 60  # segundos para sus revisitas, y otros tantos para lo nuevo


@dataclass
class Resumen:
    """Qué pasó en una ronda."""

    nuevas: int = 0
    versiones: int = 0
    copias: int = 0
    parecidas: int = 0
    sin_cambios: int = 0
    descartadas: int = 0  # sin texto suficiente
    errores: int = 0
    sin_vector: int = 0  # en todo el archivo, al terminar
    agrupadas: int = 0  # puestas en una historia
    selladas: int = 0  # metidas en un lote
    cadena_rota: bool = False  # lotes alterados: no se selló nada
    segundos: float = 0.0


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def ronda(
    fuentes: list[Fuente],
    almacen: Almacen,
    descargadores: dict[str, Descargador],
    embeber: Embeber,
    *,
    limite: int | None = None,
    umbral: float = UMBRAL_TEMA,
    reloj: Callable[[], datetime] = _ahora,
) -> Resumen:
    """Captura las fuentes una tras otra; un fallo se registra y se sigue.

    Baja las URLs del RSS que no estén archivadas (como mucho `limite` notas
    nuevas por fuente) y vuelve a visitar las que toque revisar, sin pedir las
    excluidas y dentro de
    MAXIMO_INTENTOS y PLAZO_FUENTE. Las pausas entre
    peticiones las pone `cortesia`. Al terminar calcula los vectores que
    falten en el archivo, agrupa por tema con `umbral` y sella lo nuevo.
    """
    inicio = time.monotonic()
    resumen = Resumen()
    cerrados: set[str] = set()  # sitios a los que no se les pide más
    rechazos: dict[str, int] = {}  # 403 seguidos por sitio
    fallos_seguidos = 0

    def anotar_error(fuente: str, mensaje: str) -> None:
        almacen.registrar_error(fuente, mensaje)
        resumen.errores += 1

    def vectorizar(texto: str) -> list[float] | None:
        """`embeber`, sin insistir cuando Ollama no contesta."""
        nonlocal fallos_seguidos
        if fallos_seguidos >= FALLOS_OLLAMA:
            return None
        vector = embeber(texto)
        if vector is not None:
            fallos_seguidos = 0
            return vector
        fallos_seguidos += 1
        if fallos_seguidos == FALLOS_OLLAMA:
            anotar_error(
                "Ollama",
                f"Ollama no responde ({FALLOS_OLLAMA} fallos seguidos): el resto"
                " de la ronda queda sin vector",
            )
        return None

    def capturar(url: str, fuente: Fuente, descargar: Descargador) -> bool:
        """Visita una URL; True si guardó una nota de una URL nueva."""
        nota = limpiar_aparte(descargar(url), url, fuente.nombre, reloj())
        if nota is None:
            resumen.descartadas += 1
            return False
        almacen.registrar_vuelta(url, nota.visto_en)

        memo = recordar(vectorizar)
        etiqueta, otro, puntaje = clasificar(nota, almacen, memo)
        if etiqueta == "igual":
            resumen.sin_cambios += 1
            return False

        # El vector, antes de guardar: es lo lento, y una interrupción ahí no
        # debe dejar la nota sin su enlace.
        vector = memo(nota.texto)
        id = almacen.guardar(nota)
        if vector is None:
            resumen.sin_vector += 1
        else:
            almacen.guardar_vector(id, vector)
        # Con rondas solapadas `guardar` puede devolver la nota con la que casó.
        if etiqueta in ("copia", "parecida") and otro != id:
            almacen.enlazar(id, otro, etiqueta, puntaje)
        almacen.marcar_visto(id, nota.visto_en)

        match etiqueta:
            case "version":
                resumen.versiones += 1
                return False
            case "copia":
                resumen.copias += 1
            case "parecida":
                resumen.parecidas += 1
            case _:
                resumen.nuevas += 1
        return True

    def bloqueo(fuente: str, sitio: str, estado: int | None) -> None:
        """Un bloqueo se respeta: 429 a la primera; 403 si se repite."""
        if estado == 403:
            rechazos[sitio] = rechazos.get(sitio, 0) + 1
        if estado == 429 or rechazos.get(sitio, 0) >= RECHAZOS_403:
            cerrados.add(sitio)
            anotar_error(
                fuente,
                f"{sitio} respondió {estado}: no se le pide más en esta ronda",
            )

    def omitido(fuente: str, sitio: str, error: BaseException | None) -> None:
        """Un sitio que pide demasiada pausa no se visita: con un aviso basta."""
        if isinstance(error, SitioOmitido) and sitio not in cerrados:
            cerrados.add(sitio)
            anotar_error(fuente, f"{sitio}: no se le pide nada en esta ronda")

    def excluida(url: str) -> bool:
        """Si no se puede saber, no lo está: `guardar` lo vuelve a mirar."""
        try:
            return almacen.excluida(url)
        except Exception:
            return False

    def intentar(url: str, fuente: Fuente, descargar: Descargador) -> bool:
        sitio = urlsplit(url).netloc.lower()
        if sitio in cerrados:
            return False
        try:
            guardada = capturar(url, fuente, descargar)
        except Excluida:  # la excluyeron mientras se bajaba
            return False
        except Exception as error:  # una nota rara no detiene la ronda
            if excluida(url):  # ídem: que su dirección no quede en `errores`
                return False
            anotar_error(fuente.nombre, f"{url}: {error!r}")
            if isinstance(error, ErrorDescarga):
                bloqueo(fuente.nombre, sitio, error.estado)
                # Solo una nota archivada puede desaparecer.
                if (error.estado in DESAPARECIDA
                        and almacen.id_ultima(url) is not None):
                    almacen.registrar_ausencia(url, error.estado, reloj())
            omitido(fuente.nombre, sitio, error)
            return False
        rechazos.pop(sitio, None)
        return guardada

    # Se decide antes de empezar, para no revisitar lo recién guardado.
    revisitas: dict[str, list[str]] = {}
    for url in almacen.por_revisar(reloj()):
        try:
            versiones = almacen.versiones(url)
        except Exception as error:
            anotar_error("Revisitas", f"{url}: {error!r}")
            continue
        if versiones:  # puede quedar una visita cuya nota ya no está
            revisitas.setdefault(versiones[-1].fuente, []).append(url)

    for fuente in fuentes:
        descargar = descargadores.get(fuente.descargador)
        if descargar is None:
            anotar_error(
                fuente.nombre, f"descargador desconocido: {fuente.descargador!r}"
            )
            continue

        try:
            enlaces = descubrir(fuente)
        except Exception as error:  # sin RSS aún se pueden revisitar sus notas
            anotar_error(fuente.nombre, str(error))
            bloqueo(
                fuente.nombre,
                urlsplit(fuente.rss).netloc.lower(),
                getattr(error, "estado", None),
            )
            omitido(
                fuente.nombre, urlsplit(fuente.rss).netloc.lower(), error.__cause__
            )
            enlaces = []

        hasta = time.monotonic() + PLAZO_FUENTE
        for url in revisitas.get(fuente.nombre, []):
            if time.monotonic() >= hasta:
                anotar_error(fuente.nombre, "sin tiempo para más revisitas")
                break
            if excluida(url):
                continue
            intentar(url, fuente, descargar)
            # Aunque falle o no cambie cuenta como visita: no insistir enseguida.
            # Con el sitio cerrado no: queda pendiente para otra ronda.
            if urlsplit(url).netloc.lower() not in cerrados:
                almacen.marcar_visto(almacen.id_ultima(url), reloj())

        guardadas = intentos = 0
        hasta = time.monotonic() + PLAZO_FUENTE
        for url in enlaces:
            if limite is not None and guardadas >= limite:
                break
            if urlsplit(url).netloc.lower() in cerrados:
                continue
            try:
                if almacen.excluida(url) or almacen.id_ultima(url) is not None:
                    continue
            except Exception as error:
                anotar_error(fuente.nombre, f"{url}: {error!r}")
                continue
            if intentos >= MAXIMO_INTENTOS or time.monotonic() >= hasta:
                anotar_error(
                    fuente.nombre,
                    f"se dejan enlaces para otra ronda tras {intentos} intentos",
                )
                break
            intentos += 1
            guardadas += intentar(url, fuente, descargar)

    try:
        resumen.sin_vector = completar_vectores(almacen, vectorizar)
    except Exception as error:
        anotar_error("Vectores", repr(error))
    try:
        resumen.agrupadas = agrupar(almacen, umbral)
    except Exception as error:  # lo capturado ya está guardado
        anotar_error("Agrupación", repr(error))
    try:
        sellado = sellar(almacen)
        resumen.selladas = sellado.lote.hojas if sellado.lote else 0
        if sellado.ilegibles:
            anotar_error("Sello", f"notas que no se pueden leer: {sellado.ilegibles}")
    except Exception as error:
        resumen.cadena_rota = isinstance(error, CadenaRota)
        anotar_error("Sello", repr(error))

    resumen.segundos = time.monotonic() - inicio
    return resumen

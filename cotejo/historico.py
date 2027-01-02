"""Captura del archivo antiguo de cada medio, a partir de sus sitemaps.

Lo capturado así se marca `del_archivo`: Cotejo prueba que decía eso el día que
lo vio, no el día en que se publicó. No se revisita, ni se compara por parecido,
ni se agrupa en historias: su fecha de captura no dice de cuándo es.
"""

import json
import os
import re
import shutil
import time
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit

from cotejo.almacen.base import Almacen, Excluida
from cotejo.cortesia import SitioOmitido, abrir, exigir_permiso
from cotejo.descargar import Descargador
from cotejo.descubrir import normalizar
from cotejo.limpiar import limpiar_aparte
from cotejo.modelos import Fuente
from cotejo.sello import sellar

MAXIMO_MAPA = 30_000_000  # bytes, ya descomprimido
MINIMO_LIBRE = 20 * 1024**3  # bytes de disco que no se tocan
RECHAZOS_403 = 3
ERRORES_SEGUIDOS = 20  # de un sitio, antes de dejarlo
SELLAR_CADA = 200  # notas
LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", re.S)


@dataclass
class Resumen:
    """Qué pasó en una pasada."""

    nuevas: int = 0
    copias: int = 0
    descartadas: int = 0  # sin texto suficiente
    errores: int = 0
    sin_disco: bool = False


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _bajar(url: str) -> bytes:
    exigir_permiso(url)
    with abrir(url) as respuesta:
        contenido = respuesta.read(MAXIMO_MAPA + 1)
        final = respuesta.geturl()
    exigir_permiso(final)
    return contenido


def _enlaces(contenido: bytes) -> tuple[list[str], bool]:
    """Direcciones de un sitemap y si es un índice de otros."""
    if contenido.startswith(b"\x1f\x8b"):
        contenido = zlib.decompressobj(wbits=31).decompress(contenido, MAXIMO_MAPA + 1)
    if len(contenido) > MAXIMO_MAPA:
        raise ValueError(f"el sitemap pasa de {MAXIMO_MAPA} bytes")
    texto = contenido.decode("utf-8", "replace")
    return [unescape(u.strip()) for u in LOC.findall(texto)], "<sitemapindex" in texto


def mas_nuevos_primero(mapas: list[str]) -> list[str]:
    """Por la fecha de la dirección y, si no la lleva, por su número."""
    def orden(url: str) -> tuple[int, int]:
        fecha = re.search(r"(20\d\d)-?(0[1-9]|1[0-2])(?:-?(\d\d))?", url)
        if fecha:
            return 1, int(fecha[1] + fecha[2] + (fecha[3] or "00"))
        numero = re.search(r"(\d+)\.xml", url)
        return 0, int(numero[1]) if numero else 1

    return sorted(mapas, key=orden, reverse=True)


def _dominio(url: str) -> str:
    servidor = (urlsplit(url).hostname or "").lower()
    return servidor.removeprefix("www.").removeprefix("editorial.")


def _propia(url: str, fuente: Fuente) -> bool:
    """Un sitemap no manda a Cotejo a pedir páginas de otro sitio."""
    if not url.startswith(("http://", "https://")):
        return False
    base, otro = _dominio(fuente.archivo), _dominio(url)
    return otro == base or otro.endswith("." + base)


def _es_nota(url: str) -> bool:
    """Descarta portadas y páginas sueltas como `/contacto/` o `/blog/`."""
    tramos = [t for t in urlsplit(url).path.split("/") if t]
    return len(tramos) > 1 or (bool(tramos) and tramos[0].count("-") >= 2)


class _Estado:
    """Mapas ya recorridos y direcciones que no merece la pena volver a pedir."""

    def __init__(self, ruta: Path):
        self.ruta = ruta
        datos = json.loads(ruta.read_text()) if ruta.exists() else {}
        self.hechos = set(datos.get("hechos", []))
        self.saltar = set(datos.get("saltar", []))
        self.cambios = 0

    def anotar(self, conjunto: set[str], url: str) -> None:
        conjunto.add(url)
        self.cambios += 1
        if self.cambios >= 50:
            self.guardar()

    def guardar(self) -> None:
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        nuevo = self.ruta.with_name(self.ruta.name + ".nuevo")
        nuevo.write_text(json.dumps(
            {"hechos": sorted(self.hechos), "saltar": sorted(self.saltar)}
        ))
        os.replace(nuevo, self.ruta)
        self.cambios = 0


def _pendientes(
    fuente: Fuente, estado: _Estado, bajar: Callable[[str], bytes]
) -> Iterator[str]:
    """Direcciones del archivo de un medio, de lo más nuevo a lo más viejo."""
    enlaces, indice = _enlaces(bajar(fuente.archivo))
    if indice:
        mapas = mas_nuevos_primero([
            m for m in enlaces
            if re.search(fuente.archivo_incluye or "", m) and _propia(m, fuente)
        ])
    else:
        mapas = [fuente.archivo]

    for numero, mapa in enumerate(mapas):
        if mapa in estado.hechos:
            continue
        urls = enlaces if mapa == fuente.archivo else _enlaces(bajar(mapa))[0]
        for url in urls:
            try:
                url = normalizar(url)
            except ValueError:
                continue
            if not (_propia(url, fuente) and _es_nota(url)):
                continue
            if fuente.archivo_servidor:
                url = urlsplit(url)._replace(netloc=fuente.archivo_servidor).geturl()
            yield url
        # El más nuevo (y un urlset único) aún recibe notas: se vuelve a leer.
        if indice and numero:
            estado.anotar(estado.hechos, mapa)


def historico(
    fuentes: list[Fuente],
    almacen: Almacen,
    descargadores: dict[str, Descargador],
    ruta_estado: str | Path,
    *,
    limite: int | None = None,
    segundos: float | None = None,
    min_libre: int = MINIMO_LIBRE,
    bajar: Callable[[str], bytes] = _bajar,
    reloj: Callable[[], datetime] = _ahora,
) -> Resumen:
    """Una nota de cada medio por turno, hasta `limite`, `segundos` o el final.

    Se puede cortar en cualquier momento: la siguiente pasada sigue donde iba.
    Un 429 deja el sitio a la primera y un 403, si se repite.
    """
    resumen = Resumen()
    ruta_estado = Path(ruta_estado)
    hasta = None if segundos is None else time.monotonic() + segundos
    estado = _Estado(ruta_estado)
    rechazos: dict[str, int] = {}
    seguidos: dict[str, int] = {}

    def anotar_error(fuente: str, mensaje: str) -> None:
        almacen.registrar_error(fuente, mensaje)
        resumen.errores += 1

    def sin_disco() -> bool:
        ruta_estado.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(ruta_estado.parent).free >= min_libre:
            return False
        resumen.sin_disco = True
        anotar_error("Archivo", "queda poco disco: no se captura más")
        return True

    def capturar(url: str, fuente: Fuente) -> None:
        html = descargadores[fuente.descargador](url)
        nota = limpiar_aparte(html, url, fuente.nombre, reloj())
        if nota is None:
            resumen.descartadas += 1
            estado.anotar(estado.saltar, url)
            return
        original = almacen.por_hash(nota.hash)
        id = almacen.guardar(nota, del_archivo=True)
        if original is not None and original != id:
            almacen.enlazar(id, original, "copia", 1.0)
            resumen.copias += 1
        resumen.nuevas += 1

    colas = {
        f.nombre: (f, _pendientes(f, estado, bajar))
        for f in fuentes
        if f.archivo and f.descargador in descargadores
    }
    selladas = 0
    try:
        while colas:
            for nombre, (fuente, cola) in list(colas.items()):
                if (
                    (limite is not None and resumen.nuevas >= limite)
                    or (hasta is not None and time.monotonic() >= hasta)
                    or sin_disco()
                ):
                    return resumen
                try:
                    url = next(
                        u for u in cola
                        if u not in estado.saltar
                        and not almacen.excluida(u)
                        and almacen.id_ultima(u) is None
                    )
                except StopIteration:
                    del colas[nombre]
                    continue
                except Exception as error:  # un sitemap que no se puede leer
                    anotar_error(nombre, f"archivo: {error}")
                    del colas[nombre]
                    continue
                try:
                    capturar(url, fuente)
                except Excluida:
                    pass
                except Exception as error:  # una nota rara no detiene la pasada
                    codigo = getattr(error, "estado", None)
                    anotar_error(nombre, f"{url}: {error!r}")
                    if codigo == 403:
                        rechazos[nombre] = rechazos.get(nombre, 0) + 1
                    elif codigo != 429:
                        estado.anotar(estado.saltar, url)
                    seguidos[nombre] = seguidos.get(nombre, 0) + 1
                    if (
                        codigo == 429
                        or isinstance(error, SitioOmitido)
                        or rechazos.get(nombre, 0) >= RECHAZOS_403
                        or seguidos[nombre] >= ERRORES_SEGUIDOS
                    ):
                        anotar_error(nombre, "archivo: se deja el sitio en esta pasada")
                        del colas[nombre]
                else:
                    seguidos.pop(nombre, None)
                    rechazos.pop(nombre, None)
                if resumen.nuevas - selladas >= SELLAR_CADA:
                    selladas = resumen.nuevas
                    sellar(almacen)
        return resumen
    finally:
        estado.guardar()
        if resumen.nuevas > selladas:
            sellar(almacen)

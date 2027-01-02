"""Limpieza de HTML: de la página descargada a una Nota."""

import hashlib
import re
import unicodedata
import warnings
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from htmldate import find_date
from urllib3.exceptions import DependencyWarning

# Al importarse, trafilatura carga el soporte SOCKS de urllib3, que avisa de que
# falta PySocks. Aquí no se usan proxies: se calla solo ese aviso.
with warnings.catch_warnings():
    warnings.filterwarnings(
        "ignore", message="SOCKS support in urllib3", category=DependencyWarning
    )
    import trafilatura

from cotejo.aislar import aislar
from cotejo.modelos import Nota

# Con menos texto suele ser una página de error, un muro de pago o un cascarón.
MINIMO_CARACTERES = 200

MAXIMO_HTML = 5_000_000  # caracteres
PLAZO_SEGUNDOS = 30
MEMORIA = 512 * 1024**2  # bytes

# htmldate mira, en este orden: metadatos, JSON-LD, la dirección de la página y
# marcas o fechas completas del cuerpo. Lo último es una conjetura: no todo lo
# que devuelve lo declaró el medio como fecha de publicación.
# Sin extensive_search no adivina a partir del texto corrido, y max_date=None
# admite las fechas de hoy.
PARAMETROS_FECHA = {
    "extensive_search": False,
    "original_date": True,
    "deferred_url_extractor": True,  # la dirección no trae hora
    "outputformat": "%Y-%m-%dT%H:%M:%S%z",
    "max_date": None,
}

# Si no hay fecha de publicación, htmldate da por buena la de modificación.
# Estos nombres la delatan (y el año del copyright), salvo que también digan
# que es la de publicación, como `class="published updated"`.
NO_ES_PUBLICACION = re.compile("modif|moddate|updat|lastdate|lastmod|revision|utime|copyright")
ES_PUBLICACION = re.compile("publi|creat|pubdate")
MODIFICACION_JSON = re.compile(r'"dateModified"\s*:\s*"[^"]*"')

ZONA_MEDIOS = ZoneInfo("America/Mexico_City")


def _sin_otras_fechas(html: str):
    """Árbol de la página sin las fechas que se sabe que no son de publicación."""
    arbol = trafilatura.load_html(html)
    if arbol is None:
        return None
    for elemento in arbol.xpath(
        "//comment() | //script | //meta | //time | //abbr | //*[@itemprop]"
    ):
        if elemento.getparent() is None:  # la raíz no se puede quitar
            continue
        if not isinstance(elemento.tag, str):  # un comentario
            elemento.drop_tree()
        elif elemento.tag == "script":
            if "ld+json" in elemento.get("type", ""):
                elemento.text = MODIFICACION_JSON.sub('""', elemento.text or "")
            else:
                elemento.drop_tree()
        else:
            nombres = " ".join(
                elemento.get(atributo, "")
                for atributo in ("name", "property", "itemprop", "http-equiv", "class")
            ).lower()
            if NO_ES_PUBLICACION.search(nombres) and not ES_PUBLICACION.search(nombres):
                elemento.drop_tree()
    return arbol


def _fecha_declarada(html: str, url: str) -> datetime | date | None:
    """Fecha de publicación: en UTC si trae hora; si no, solo el día.

    Una hora sin zona se toma como del centro de México. Una medianoche sin
    zona se trata como día sin hora: htmldate no permite distinguirlas.
    """
    arbol = _sin_otras_fechas(html)
    texto = None if arbol is None else find_date(arbol, url=url, **PARAMETROS_FECHA)
    if not texto:
        return None
    fecha = datetime.fromisoformat(texto)
    if fecha.tzinfo is None:
        if fecha.time() == time.min:
            return fecha.date()
        fecha = fecha.replace(tzinfo=ZONA_MEDIOS)
    return fecha.astimezone(timezone.utc)


def limpiar(html: str, url: str, fuente: str, visto_en: datetime) -> Nota | None:
    """Extrae la nota del HTML; None si no hay texto suficiente.

    Si el extractor revienta, el error se propaga: la ronda lo registra.
    """
    documento = trafilatura.bare_extraction(
        html,
        url=url,
        with_metadata=True,
        include_comments=False,
        date_extraction_params=PARAMETROS_FECHA,
    )
    if documento is None:
        return None
    texto = documento.text or ""
    normalizado = " ".join(unicodedata.normalize("NFC", texto).split())
    if len(normalizado) < MINIMO_CARACTERES:
        return None
    return Nota(
        url=url,
        fuente=fuente,
        titulo=documento.title or "",
        texto=texto,
        autor=documento.author or None,
        fecha_declarada=_fecha_declarada(html, url),
        visto_en=visto_en,
        hash=hashlib.sha256(normalizado.encode("utf-8")).hexdigest(),
    )


def limpiar_aparte(html: str, url: str, fuente: str, visto_en: datetime) -> Nota | None:
    """`limpiar` en otro proceso: una página no puede detener la ronda."""
    if len(html) > MAXIMO_HTML:
        raise ValueError(f"la página pasa de {MAXIMO_HTML} caracteres")
    return aislar(
        limpiar, html, url, fuente, visto_en, plazo=PLAZO_SEGUNDOS, memoria=MEMORIA
    )

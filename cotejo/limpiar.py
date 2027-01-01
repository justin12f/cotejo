"""Limpieza de HTML: de la página descargada a una Nota."""

import hashlib
import unicodedata
import warnings
from datetime import datetime, timezone

from urllib3.exceptions import DependencyWarning

# Al importarse, trafilatura carga el soporte SOCKS de urllib3, que avisa de que
# falta PySocks. Aquí no se usan proxies: se calla solo ese aviso.
with warnings.catch_warnings():
    warnings.filterwarnings(
        "ignore", message="SOCKS support in urllib3", category=DependencyWarning
    )
    import trafilatura

from cotejo.modelos import Nota

# Con menos texto suele ser una página de error, un muro de pago o un cascarón.
MINIMO_CARACTERES = 200

# Solo la fecha que declara la página: sin adivinarla del texto libre
# (extensive_search), la de publicación antes que la de modificación, con hora
# y zona, y admitiendo las de hoy (max_date=None llega al final del día).
PARAMETROS_FECHA = {
    "extensive_search": False,
    "original_date": True,
    "outputformat": "%Y-%m-%dT%H:%M:%S%z",
    "max_date": None,
}


def _fecha_utc(texto: str | None) -> datetime | None:
    if not texto:
        return None
    fecha = datetime.fromisoformat(texto)
    # Sin zona (p. ej. solo el día) se toma como UTC.
    if fecha.tzinfo is None:
        return fecha.replace(tzinfo=timezone.utc)
    return fecha.astimezone(timezone.utc)


def limpiar(html: str, url: str, fuente: str, visto_en: datetime) -> Nota | None:
    """Extrae la nota del HTML; None si no hay texto suficiente o algo falla."""
    try:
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
            fecha_declarada=_fecha_utc(documento.date),
            visto_en=visto_en,
            hash=hashlib.sha256(normalizado.encode("utf-8")).hexdigest(),
        )
    except Exception:
        # Una página rara no debe detener la captura.
        return None

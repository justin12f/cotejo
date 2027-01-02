"""El trozo de un texto que se puede enseñar en público, y solo ahí se busca.

Aparte de la web porque los almacenes también lo necesitan. Postgres lo tiene
guardado (`extracto_plegado`): si cambian estas reglas, hay que recalcularlo.
"""

MAX_EXTRACTO = 300
PARTE_EXTRACTO = 2  # como mucho, la mitad del texto


def legible(texto: str) -> str:
    """Una sola línea y sin caracteres de control: el texto viene de otros sitios."""
    return "".join(c for c in " ".join(texto.split()) if c.isprintable())


def _recortar(texto: str, maximo: int) -> str:
    """Como mucho `maximo` caracteres, sin partir palabras si se puede."""
    if len(texto) <= maximo:
        return texto
    if maximo < 2:
        return ""
    corto = texto[: maximo - 1]
    if texto[maximo - 1] != " ":
        corto = corto.rpartition(" ")[0] or corto
    return corto.rstrip() + "…"


def extracto(texto: str) -> str:
    """El principio de un texto, para reconocerlo."""
    suficiente = MAX_EXTRACTO * PARTE_EXTRACTO
    # Buscar lo calcula para todas las notas: casi siempre basta el principio.
    principio = legible(texto[: 2 * suficiente])
    if len(principio) < suficiente:
        principio = legible(texto)
    return _recortar(principio, min(MAX_EXTRACTO, len(principio) // PARTE_EXTRACTO))


def extracto_plegado(texto: str) -> str:
    """El extracto, listo para buscar en él sin distinguir mayúsculas."""
    return extracto(texto).casefold()

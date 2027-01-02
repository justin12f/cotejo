"""Lo que se deja ver de un texto: nunca entero, por derechos de autor."""

from dataclasses import dataclass
from difflib import SequenceMatcher

MAX_EXTRACTO = 300
# De cada versión se enseña, como mucho, la mitad en el extracto y un quinto en
# lo que cambió respecto de la anterior y otro en lo que cambió en la siguiente:
# ni sumándolo todo sale el texto completo.
PARTE_EXTRACTO = 2
PARTE_CAMBIOS = 5
MAX_CAMBIOS = 600
MAX_FRAGMENTO = 160
MAX_FRAGMENTOS = 8
CONTEXTO = 4  # palabras a cada lado de un cambio
JUNTAR = 2  # palabras iguales entre dos cambios que aún se ven como uno
MAX_PALABRAS = 5000  # compararlas cuesta más que en proporción


@dataclass
class Fragmento:
    """Un cambio, con unas palabras de alrededor."""

    previo: str
    quitado: str
    agregado: str
    luego: str


@dataclass
class Cambios:
    """Qué cambió entre dos versiones."""

    fragmentos: list[Fragmento]
    omitidos: int  # cambios que no se enseñan
    quitadas: int  # palabras
    agregadas: int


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
    texto = legible(texto)
    return _recortar(texto, min(MAX_EXTRACTO, len(texto) // PARTE_EXTRACTO))


def _tramos(a: list[str], b: list[str]) -> list[tuple[int, int, int, int]]:
    """Qué palabras de `a` pasaron a ser cuáles de `b`, de principio a fin."""
    inicio = 0
    while inicio < min(len(a), len(b)) and a[inicio] == b[inicio]:
        inicio += 1
    fin = 0
    while fin < min(len(a), len(b)) - inicio and a[-1 - fin] == b[-1 - fin]:
        fin += 1
    centro_a, centro_b = a[inicio : len(a) - fin], b[inicio : len(b) - fin]
    if not centro_a and not centro_b:
        return []
    if max(len(centro_a), len(centro_b)) > MAX_PALABRAS:
        return [(inicio, len(a) - fin, inicio, len(b) - fin)]

    tramos: list[tuple[int, int, int, int]] = []
    for tipo, a1, a2, b1, b2 in SequenceMatcher(None, centro_a, centro_b).get_opcodes():
        if tipo == "equal":
            continue
        a1, a2, b1, b2 = a1 + inicio, a2 + inicio, b1 + inicio, b2 + inicio
        if tramos and a1 - tramos[-1][1] <= JUNTAR:
            a1, _, b1, _ = tramos.pop()
        tramos.append((a1, a2, b1, b2))
    return tramos


def cambios(antes: str, ahora: str) -> Cambios:
    """Fragmentos cortos de lo que cambió entre dos versiones de un texto."""
    a, b = legible(antes).split(), legible(ahora).split()
    tramos = _tramos(a, b)
    quedan_a, quedan_b = (
        min(MAX_CAMBIOS, len(" ".join(palabras)) // PARTE_CAMBIOS) for palabras in (a, b)
    )
    fragmentos = []
    for n, (a1, a2, b1, b2) in enumerate(tramos):
        desde = tramos[n - 1][1] if n else 0
        hasta = tramos[n + 1][0] if n + 1 < len(tramos) else len(a)
        previo = " ".join(a[max(desde, a1 - CONTEXTO) : a1])
        luego = " ".join(a[a2 : min(hasta, a2 + CONTEXTO)])
        if 2 * len(previo + luego) > min(quedan_a, quedan_b, MAX_FRAGMENTO):
            previo = luego = ""  # lo cambiado importa más
        alrededor = len(previo + luego)
        quitado, agregado = " ".join(a[a1:a2]), " ".join(b[b1:b2])
        corto_a = _recortar(quitado, min(MAX_FRAGMENTO, quedan_a - alrededor))
        corto_b = _recortar(agregado, min(MAX_FRAGMENTO, quedan_b - alrededor))
        if (
            len(fragmentos) == MAX_FRAGMENTOS
            or (quitado and not corto_a)
            or (agregado and not corto_b)
        ):
            continue
        quedan_a -= alrededor + len(corto_a)
        quedan_b -= alrededor + len(corto_b)
        fragmentos.append(Fragmento(previo, corto_a, corto_b, luego))
    return Cambios(
        fragmentos,
        omitidos=len(tramos) - len(fragmentos),
        quitadas=sum(a2 - a1 for a1, a2, _, _ in tramos),
        agregadas=sum(b2 - b1 for _, _, b1, b2 in tramos),
    )

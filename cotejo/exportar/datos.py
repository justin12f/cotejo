"""Lo que se exporta: metadatos de cada nota y la cadena de lotes, sin textos."""

from collections.abc import Iterable
from dataclasses import asdict

from cotejo.almacen.base import Almacen, Fila, Hoja, Lote
from cotejo.modelos import Nota
from cotejo.sello import (
    ILEGIBLE, CadenaRota, _datos, _fallos_cadena, _hoja, _instante, _por_lote,
)

FORMATO_CADENA = "cotejo-cadena-1"
CAMPOS = (
    "id", "url", "fuente", "titulo", "autor", "fecha_declarada", "visto_en",
    "texto_sha256", "version", "versiones", "primera_id", "original_id",
    "tipo_enlace", "historia", "estado", "hoja", "lote", "posicion", "lote_hash",
    "lote_raiz", "lote_sellado_en",
)


def _registro(
    fila: Fila,
    nota: Nota | None,
    historia: int | None,
    sellada: Hoja | None,
    lote: Lote | None,
) -> dict:
    registro = dict.fromkeys(CAMPOS)
    try:
        datos = None if nota is None else _datos(nota)
        hoja = None if datos is None else _hoja(datos).hex()
    except ILEGIBLE:
        datos = hoja = None
    if datos is None:
        registro.update(
            url=str(fila.url), fuente=str(fila.fuente), titulo=str(fila.titulo),
            visto_en=_instante(fila.visto_en), estado="ilegible",
        )
    else:
        registro.update(datos)
        registro["autor"] = None if nota.autor is None else str(nota.autor)
        if sellada is None:
            registro["estado"] = "sin_sellar"
        else:
            registro["estado"] = "sellada" if hoja == sellada.hoja else "alterada"
    registro.update(
        id=fila.id, version=fila.version, versiones=fila.versiones,
        primera_id=fila.primera_id, original_id=fila.original_id,
        tipo_enlace=fila.tipo, historia=historia,
    )
    if sellada is not None:
        # La hoja sellada, no la de ahora: si difieren, se ve.
        registro.update(hoja=sellada.hoja, lote=sellada.lote,
                        posicion=sellada.posicion)
    if lote is not None:
        registro.update(lote_hash=lote.hash, lote_raiz=lote.raiz,
                        lote_sellado_en=lote.sellado_en)
    return registro


def registros(almacen: Almacen) -> list[dict]:
    """Un diccionario por nota, por id. Las borradas no salen: ver `cadena`."""
    with almacen.leyendo():
        # Toda nota contiene el texto vacío.
        filas = {fila.id: fila for fila in almacen.buscar("")}
        historias = {m.id: m.historia for m in almacen.miembros()}
        lotes = {lote.lote: lote for lote in almacen.lotes()}
        hojas = {hoja.id: hoja for hoja in almacen.hojas()}
        resultado = []
        # Las notas se leen de una en una: sus textos no se quedan en memoria.
        for selladas in (True, False):
            for id, nota in almacen.notas(selladas=selladas):
                sellada = hojas.get(id)
                resultado.append(_registro(
                    filas[id], nota, historias.get(id), sellada,
                    sellada and lotes.get(sellada.lote),
                ))
    return sorted(resultado, key=lambda r: r["id"])


def _lote(lote: Lote, hojas: Iterable[Hoja]) -> dict:
    return asdict(lote) | {"notas": [{"id": h.id, "hoja": h.hoja} for h in hojas]}


def cadena(almacen: Almacen) -> dict:
    """Los lotes con sus hojas. Lanza `CadenaRota` si están alterados."""
    with almacen.leyendo():
        lotes = almacen.lotes()
        por_lote = _por_lote(almacen.hojas())
    fallos = _fallos_cadena(lotes, por_lote)
    if fallos:
        raise CadenaRota("; ".join(f"lote {n}: {fallo}" for n, fallo in fallos))
    return {
        "formato": FORMATO_CADENA,
        "lotes": [_lote(lote, por_lote[lote.lote]) for lote in lotes],
    }

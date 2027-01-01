"""Capa 3: prueba de existencia, con un árbol de Merkle por lote (RFC 6962).

Cada nota es una hoja y cada lote lleva el hash del anterior. Así se nota si
alguien cambia lo sellado, pero la cadena vive en la misma base: quien la
controle puede rehacerla entera o quitarle los últimos lotes. Contra eso solo
sirve publicar fuera el hash de un lote, y eso se hace a mano.
"""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from cotejo.almacen.base import Almacen, Hoja, Lote
from cotejo.modelos import Nota

FORMATO = "cotejo-prueba-1"
ALCANCE = (
    "Demuestra solo que una nota con estos datos estaba en el lote cuyo hash es"
    " lote.hash. No demuestra las fechas: fecha_declarada, visto_en y sellado_en"
    " son lo que dice este archivo. Ante terceros solo cuenta si ese hash se"
    " publicó fuera del archivo; entonces la nota ya existía cuando se publicó."
    " Tampoco demuestra que el medio la publicara ni que lo que dice sea cierto."
    " texto_sha256 es el SHA-256 del texto archivado, en UTF-8."
)
# Lo que puede fallar al leer un dato que alguien cambió por otro cualquiera.
ILEGIBLE = (ArithmeticError, AttributeError, TypeError, ValueError)


class SinPrueba(Exception):
    """No se puede dar la prueba de una nota; el mensaje dice por qué."""


@dataclass
class Verificacion:
    """Qué se encontró al recalcular todo lo sellado."""

    lotes: int
    notas: int  # selladas
    sin_sellar: int
    alteradas: list[int]  # ids de notas
    borradas: list[int]
    fallos: list[tuple[int, str]]  # número de lote y qué le pasa
    ultimo: str | None  # hash del último lote

    @property
    def integro(self) -> bool:
        return not (self.alteradas or self.borradas or self.fallos)


# --- Hashes


def _canonico(datos: dict) -> bytes:
    """Un solo JSON posible para los mismos datos."""
    return json.dumps(
        datos, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _instante(fecha: datetime) -> str:
    return fecha.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _declarada(fecha: datetime | date | None) -> str | None:
    if fecha is None:
        return None
    # Un día sigue siendo un día, y una hora sin zona no se convierte: saldría
    # distinta según la zona de la máquina.
    if not isinstance(fecha, datetime) or fecha.tzinfo is None:
        return fecha.isoformat()
    return _instante(fecha)


def _datos(nota: Nota) -> dict:
    """Lo que se sella. El hash del texto se calcula: no vale el guardado."""
    return {
        "url": nota.url,
        "fuente": nota.fuente,
        "titulo": nota.titulo,
        "texto_sha256": hashlib.sha256(nota.texto.encode("utf-8")).hexdigest(),
        "fecha_declarada": _declarada(nota.fecha_declarada),
        "visto_en": _instante(nota.visto_en),
    }


def _hoja(datos: dict) -> bytes:
    return hashlib.sha256(b"\x00" + _canonico(datos)).digest()


def hoja(nota: Nota) -> bytes:
    """Hash de hoja de una nota."""
    return _hoja(_datos(nota))


def _hoja_legible(nota: Nota | None) -> bytes | None:
    """`hoja`, o None si la nota guardada no se puede leer."""
    try:
        return None if nota is None else hoja(nota)
    except ILEGIBLE:
        return None


def _nodo(izquierda: bytes, derecha: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + izquierda + derecha).digest()


def _subir(nivel: Sequence[bytes]) -> list[bytes]:
    """Nivel de arriba; la última, si no tiene pareja, sube tal cual."""
    arriba = [_nodo(*nivel[i : i + 2]) for i in range(0, len(nivel) - 1, 2)]
    return arriba + [nivel[-1]] if len(nivel) % 2 else arriba


def raiz(hojas: Sequence[bytes]) -> bytes:
    """Raíz del árbol de Merkle de unos hashes de hoja."""
    if not hojas:
        return hashlib.sha256(b"").digest()
    while len(hojas) > 1:
        hojas = _subir(hojas)
    return hojas[0]


def camino(hojas: Sequence[bytes], i: int) -> list[bytes]:
    """Hermanas de la hoja `i`, de abajo arriba: con ellas se llega a la raíz."""
    if not 0 <= i < len(hojas):
        raise IndexError(i)
    pasos = []
    while len(hojas) > 1:
        if i ^ 1 < len(hojas):
            pasos.append(hojas[i ^ 1])
        hojas = _subir(hojas)
        i //= 2
    return pasos


def _raiz_desde(
    actual: bytes, i: int, total: int, pasos: Sequence[bytes]
) -> bytes | None:
    """Raíz a la que llega un camino; None si no es del largo debido."""
    pendientes = iter(pasos)
    while total > 1:
        if i ^ 1 < total:
            hermana = next(pendientes, None)
            if hermana is None:
                return None
            actual = _nodo(hermana, actual) if i % 2 else _nodo(actual, hermana)
        i //= 2
        total = (total + 1) // 2
    return actual if next(pendientes, None) is None else None


def _hash_lote(datos: dict) -> str:
    """Hash de un lote: cubre todos sus datos menos el propio hash."""
    return hashlib.sha256(
        _canonico({c: v for c, v in datos.items() if c != "hash"})
    ).hexdigest()


# --- Sobre el almacén


def sellar(almacen: Almacen) -> Lote | None:
    """Mete en un lote nuevo las notas sin sellar; None si no hay ninguna.

    Una nota guardada que no se pueda leer se queda sin sellar.
    """
    with almacen.sellando():
        nuevas = [
            (id, h)
            for id, nota in almacen.notas(selladas=False)
            if (h := _hoja_legible(nota)) is not None
        ]
        if not nuevas:
            return None
        lotes = almacen.lotes()
        lote = Lote(
            lote=lotes[-1].lote + 1 if lotes else 1,
            anterior=lotes[-1].hash if lotes else None,
            raiz=raiz([h for _, h in nuevas]).hex(),
            hojas=len(nuevas),
            sellado_en=_instante(datetime.now(timezone.utc)),
            hash="",
        )
        lote.hash = _hash_lote(asdict(lote))
        almacen.agregar_lote(lote, [(id, h.hex()) for id, h in nuevas])
        return lote


def _fallos_lote(lote: Lote, anterior: Lote | None, hojas: list[Hoja]) -> list[str]:
    fallos = []
    debido = anterior.lote + 1 if anterior else 1
    if lote.lote != debido:
        fallos.append(f"en su lugar debería estar el lote {debido}, que falta")
    if lote.anterior != (anterior.hash if anterior else None):
        fallos.append("no enlaza con el hash del lote anterior")
    try:
        hash = _hash_lote(asdict(lote))
    except ILEGIBLE:
        hash = None
    if lote.hash != hash:
        fallos.append("sus datos no dan su hash")
    if [h.posicion for h in hojas] != list(range(len(hojas))) or (
        len(hojas) != lote.hojas
    ):
        fallos.append("le faltan o le sobran notas")
    try:
        calculada = raiz([bytes.fromhex(h.hoja) for h in hojas]).hex()
    except ILEGIBLE:
        calculada = None
    if lote.raiz != calculada:
        fallos.append("sus notas no dan su raíz")
    return fallos


def verificar(almacen: Almacen) -> Verificacion:
    """Recalcula todo lo sellado desde las notas guardadas.

    No puede ver que falten los últimos lotes, ni una cadena rehecha entera:
    para eso hay que comparar `ultimo` con un hash publicado fuera.
    """
    with almacen.leyendo():
        lotes = almacen.lotes()
        por_lote: dict[int, list[Hoja]] = {}
        faltan: dict[int, str] = {}  # notas selladas que aún no aparecen
        for h in almacen.hojas():
            por_lote.setdefault(h.lote, []).append(h)
            faltan[h.id] = h.hoja
        selladas = len(faltan)
        alteradas = []
        for id, nota in almacen.notas(selladas=True):
            actual = _hoja_legible(nota)
            if actual is None or actual.hex() != faltan[id]:
                alteradas.append(id)
            del faltan[id]
        sin_sellar = almacen.cuantas_sin_sellar()

    fallos = []
    anterior = None
    for lote in lotes:
        for fallo in _fallos_lote(lote, anterior, por_lote.pop(lote.lote, [])):
            fallos.append((lote.lote, fallo))
        anterior = lote
    fallos += [(numero, "no está, pero quedan notas suyas") for numero in por_lote]
    return Verificacion(
        lotes=len(lotes),
        notas=selladas,
        sin_sellar=sin_sellar,
        alteradas=alteradas,
        borradas=sorted(faltan),
        fallos=fallos,
        ultimo=lotes[-1].hash if lotes else None,
    )


def prueba(almacen: Almacen, id: int) -> dict:
    """Prueba de una nota, que se comprueba sin la base. Lanza `SinPrueba`."""
    with almacen.leyendo():
        sellada = almacen.hoja_de(id)
        try:
            nota = almacen.nota(id)
            datos = nota and _datos(nota)
        except ILEGIBLE:
            raise SinPrueba(f"la nota #{id} está alterada: no se puede leer") from None
        if sellada is None:
            raise SinPrueba(
                f"la nota #{id} no existe" if nota is None
                else f"la nota #{id} está sin sellar: usa `cotejo sellar`"
            )
        if datos is None:
            raise SinPrueba(f"la nota #{id} se selló, pero fue borrada")
        if _hoja(datos).hex() != sellada.hoja:
            raise SinPrueba(f"la nota #{id} fue alterada después de sellarla")
        lote = next((x for x in almacen.lotes() if x.lote == sellada.lote), None)
        hojas = list(almacen.hojas(sellada.lote))

    try:
        pasos = camino([bytes.fromhex(h.hoja) for h in hojas], sellada.posicion)
        resultado = {
            "formato": FORMATO,
            "alcance": ALCANCE,
            "nota": datos,
            "posicion": sellada.posicion,
            "camino": [paso.hex() for paso in pasos],
            "lote": asdict(lote),
        }
    except (*ILEGIBLE, IndexError):
        resultado = None
    if not comprobar(resultado):
        raise SinPrueba(
            f"el lote {sellada.lote} de la nota #{id} está alterado:"
            " usa `cotejo verificar`"
        )
    return resultado


# --- Sin el almacén


def _es_hash(valor: object) -> bool:
    # Una sola escritura: fromhex admite también mayúsculas y espacios.
    return isinstance(valor, str) and bool(re.fullmatch("[0-9a-f]{64}", valor))


def _tiene(valor: object, claves: set[str]) -> bool:
    return isinstance(valor, dict) and valor.keys() == claves


def _bien_formada(prueba: object) -> bool:
    """Exactamente los datos esperados: nada sin comprobar pasa por bueno."""
    if not _tiene(
        prueba, {"formato", "alcance", "nota", "posicion", "camino", "lote"}
    ):
        return False
    nota, lote = prueba["nota"], prueba["lote"]
    textos = {"url", "fuente", "titulo", "visto_en"}
    return (
        prueba["formato"] == FORMATO
        and prueba["alcance"] == ALCANCE
        and _tiene(nota, textos | {"texto_sha256", "fecha_declarada"})
        and all(isinstance(nota[c], str) for c in textos)
        and _es_hash(nota["texto_sha256"])
        and isinstance(nota["fecha_declarada"], str | None)
        and _tiene(
            lote, {"lote", "anterior", "raiz", "hojas", "sellado_en", "hash"}
        )
        and type(lote["lote"]) is type(lote["hojas"]) is int
        and lote["lote"] >= 1
        and (lote["anterior"] is None if lote["lote"] == 1
             else _es_hash(lote["anterior"]))
        and _es_hash(lote["raiz"])
        and _es_hash(lote["hash"])
        and isinstance(lote["sellado_en"], str)
        and type(prueba["posicion"]) is int
        and 0 <= prueba["posicion"] < lote["hojas"]
        and isinstance(prueba["camino"], list)
        and all(map(_es_hash, prueba["camino"]))
    )


def comprobar(prueba: dict) -> bool:
    """Si la prueba es coherente: de la nota se llega al hash del lote.

    Cualquiera puede fabricar un lote coherente: falta comparar ese hash con el
    que se publicó fuera. Con algo mal formado devuelve False.
    """
    if not _bien_formada(prueba):
        return False
    lote = prueba["lote"]
    try:
        raiz_nota = _raiz_desde(
            _hoja(prueba["nota"]),
            prueba["posicion"],
            lote["hojas"],
            [bytes.fromhex(paso) for paso in prueba["camino"]],
        )
        return (
            raiz_nota is not None
            and raiz_nota.hex() == lote["raiz"]
            and _hash_lote(lote) == lote["hash"]
        )
    except ValueError:  # texto que no se puede codificar en UTF-8
        return False


def _sin_repetidas(pares: list[tuple[str, object]]) -> dict:
    datos = dict(pares)
    if len(datos) != len(pares):
        # Quien lea el archivo podría ver un valor y aquí comprobarse otro.
        raise ValueError("hay claves repetidas")
    return datos


def leer_prueba(archivo: str | Path) -> object:
    """Lee el JSON de una prueba, sin comprobarla; ValueError si no lo es."""
    try:
        return json.loads(
            Path(archivo).read_text(encoding="utf-8"),
            object_pairs_hook=_sin_repetidas,
        )
    except RecursionError:
        raise ValueError("demasiados niveles") from None

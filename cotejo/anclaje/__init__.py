"""Anclar fuera del archivo los hashes de los lotes, con OpenTimestamps.

APAGADO: nada de Cotejo llama a este módulo salvo los comandos `anclar` y
`anclajes`. Publicar no se puede deshacer, así que `anclar` exige que quien lo
pide lo confirme y nombre el calendario; no hay ninguno por omisión. Necesita el
extra `cotejo[anclaje]`. Qué prueba y en quién hay que confiar: docs/anclaje.md.
"""

import hashlib
import struct
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from opentimestamps.calendar import DEFAULT_CALENDAR_WHITELIST, RemoteCalendar
from opentimestamps.core.notary import BitcoinBlockHeaderAttestation, PendingAttestation
from opentimestamps.core.op import OpSHA256
from opentimestamps.core.serialize import (
    BytesDeserializationContext, BytesSerializationContext, DeserializationError,
)
from opentimestamps.core.timestamp import (
    DetachedTimestampFile, Timestamp, make_merkle_tree,
)
from opentimestamps.timestamp import nonce_timestamp

from cotejo.almacen.base import Almacen, Lote, Recibo
from cotejo.cortesia import AGENTE
from cotejo.sello import ILEGIBLE, cadena, lote_canonico

ESPERA_SEGUNDOS = 10
# Un recibo de más de 256 pasos no se puede volver a leer. Lo que contesta un
# calendario al publicar es corto; el resto queda para el camino hasta el bloque.
PASOS_MAXIMOS = 100
# La cabecera la trae quien comprueba. La de Bitcoin no baja de aquí desde 2019:
# por debajo, cualquiera podría fabricar una a medida.
DIFICULTAD_MINIMA = 10**13
OBJETIVO_MAXIMO = 0xFFFF << 208  # el de dificultad 1


class SinConfirmar(Exception):
    """Se pidió publicar sin confirmarlo."""


class CabeceraInvalida(ValueError):
    """No es la cabecera de un bloque de Bitcoin; el mensaje dice por qué."""


@dataclass
class Anclado:
    """Qué hizo `anclar`."""

    lotes: list[Lote]  # los que no tenían recibo
    aceptaron: list[str]  # calendarios
    fallos: list[tuple[str, str]]  # calendario y qué pasó


@dataclass
class Completado:
    """Qué hizo `completar`."""

    completados: int  # recibos que ganaron un bloque
    fallos: list[tuple[str, str]]


@dataclass
class Cabecera:
    raiz: bytes
    hora: datetime  # la que puso el minero
    hash: str  # como lo muestran los exploradores


@dataclass
class Bloque:
    """Bloque de Bitcoin al que dice llegar un recibo."""

    altura: int
    raiz: str  # de Merkle, como la muestran los exploradores
    hora: datetime | None = None  # None: sin contrastar con una cabecera
    hash: str | None = None


@dataclass
class Revisado:
    """Qué dice el recibo de un lote."""

    lote: int
    enviado_en: str
    problema: str | None = None
    pendientes: list[str] = field(default_factory=list)  # calendarios
    bloques: list[Bloque] = field(default_factory=list)


@dataclass
class Revision:
    recibos: list[Revisado]
    sin_recibo: list[int]  # números de lote
    ajenas: list[str]  # hashes de las cabeceras que no son de ningún recibo


# --- Recibos


def _escribir(sello: Timestamp) -> bytes:
    contexto = BytesSerializationContext()
    DetachedTimestampFile(OpSHA256(), sello).serialize(contexto)
    return contexto.getbytes()


def _leer(recibo: Recibo) -> Timestamp | None:
    """El sello de un recibo; None si no se entiende o es de otro hash."""
    try:
        archivo = DetachedTimestampFile.deserialize(
            BytesDeserializationContext(recibo.recibo)
        )
    except (*ILEGIBLE, DeserializationError):
        return None
    if archivo.file_hash_op != OpSHA256() or archivo.file_digest.hex() != recibo.hash:
        return None
    return archivo.timestamp


def _nodos(sello: Timestamp) -> Iterator[Timestamp]:
    yield sello
    for siguiente in sello.ops.values():
        yield from _nodos(siguiente)


def _pasos(sello: Timestamp) -> int:
    return 1 + max(map(_pasos, sello.ops.values()), default=0)


def _bloques(sello: Timestamp) -> set[tuple[int, bytes]]:
    return {
        (atestacion.height, mensaje)
        for mensaje, atestacion in sello.all_attestations()
        if isinstance(atestacion, BitcoinBlockHeaderAttestation) and len(mensaje) == 32
    }


def _pendientes(sello: Timestamp) -> list[tuple[Timestamp, str]]:
    """Dónde falta el bloque y a qué calendario pedírselo."""
    return [
        (nodo, atestacion.uri)
        for nodo in _nodos(sello)
        for atestacion in nodo.attestations
        if isinstance(atestacion, PendingAttestation) and not _bloques(nodo)
    ]


# --- Con la red


def _calendario(url: str) -> str:
    """La dirección, acabada en `/`; ValueError si no se admite."""
    partes = urlsplit(url)
    partes.port  # lanza ValueError si no es un número
    local = partes.hostname in ("127.0.0.1", "::1", "localhost")
    if (
        not partes.hostname
        or partes.scheme != "https" and not (partes.scheme == "http" and local)
        or "@" in partes.netloc
        or partes.query
        or partes.fragment
    ):
        raise ValueError(f"no es la dirección https de un calendario: {url!r}")
    return url.rstrip("/") + "/"


def pendientes(almacen: Almacen) -> list[Lote]:
    """Lotes sin recibo. Lanza `CadenaRota` si los lotes están alterados."""
    anclados = {recibo.hash for recibo in almacen.recibos()}
    return [lote for lote in cadena(almacen) if lote.hash not in anclados]


def anclar(
    almacen: Almacen, calendarios: Sequence[str], *, confirmado: bool
) -> Anclado:
    """PUBLICA, sin vuelta atrás, un hash que cubre todos los lotes sin recibo.

    Es un solo hash, que no deja ver el de ningún lote: cada uno se mezcla antes
    con un número al azar. El recibo de cada lote lleva el camino.
    """
    if confirmado is not True:
        raise SinConfirmar("publicar no se puede deshacer: hay que confirmarlo")
    urls = list(dict.fromkeys(map(_calendario, calendarios)))
    if not urls:
        raise ValueError("falta el calendario")
    hecho = Anclado(pendientes(almacen), [], [])
    if not hecho.lotes:
        return hecho

    sellos = [Timestamp(bytes.fromhex(lote.hash)) for lote in hecho.lotes]
    # Lo que se le añada a la punta aparece al final de todos los sellos.
    punta = make_merkle_tree([nonce_timestamp(sello) for sello in sellos])
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for url in urls:
        try:
            respuesta = RemoteCalendar(url, AGENTE).submit(punta.msg, ESPERA_SEGUNDOS)
            if not (_pendientes(respuesta) or _bloques(respuesta)):
                raise ValueError("su recibo no dice nada")
            if _pasos(respuesta) > PASOS_MAXIMOS:
                raise ValueError("su recibo es demasiado largo")
        except Exception as error:  # la biblioteca lanza de todo
            hecho.fallos.append((url.rstrip("/"), str(error) or type(error).__name__))
            continue
        punta.merge(respuesta)
        # Tras cada respuesta: ya está publicado y el recibo no se puede repetir.
        for lote, sello in zip(hecho.lotes, sellos):
            almacen.guardar_recibo(
                Recibo(lote.hash, lote.lote, _escribir(sello), ahora)
            )
        hecho.aceptaron.append(url.rstrip("/"))
    return hecho


def completar(almacen: Almacen, calendarios: Iterable[str] = ()) -> Completado:
    """Pide a los calendarios el camino hasta el bloque. No publica nada nuevo.

    La dirección viene escrita en el recibo, así que solo se pregunta a los
    públicos conocidos y a los de `calendarios`.
    """
    admitidos = {_calendario(url) for url in calendarios}
    respuestas: dict[tuple[str, bytes], Timestamp | None] = {}
    fallos: dict[str, str] = {}

    def pedir(uri: str, compromiso: bytes) -> Timestamp | None:
        propio = uri.rstrip("/") + "/" in admitidos
        if not propio and uri not in DEFAULT_CALENDAR_WHITELIST:
            fallos[uri] = "no es un calendario conocido: no se le preguntó"
            return None
        try:
            return RemoteCalendar(_calendario(uri), AGENTE).get_timestamp(
                compromiso, ESPERA_SEGUNDOS
            )
        except Exception as error:
            fallos[uri] = str(error) or type(error).__name__
            return None

    completados = 0
    for recibo in almacen.recibos():
        sello = _leer(recibo)
        if sello is None:
            continue
        antes = _bloques(sello)
        for nodo, uri in _pendientes(sello):
            clave = (uri, nodo.msg)
            if clave not in respuestas:
                respuestas[clave] = pedir(*clave)
            if respuestas[clave] is not None:
                nodo.merge(respuestas[clave])
        if _bloques(sello) == antes:
            continue
        nuevo = Recibo(recibo.hash, recibo.lote, _escribir(sello), recibo.enviado_en)
        if _leer(nuevo) is None:  # demasiado largo: se queda el que había
            fallos[f"lote {recibo.lote}"] = "el recibo completo no se puede leer"
            continue
        almacen.guardar_recibo(nuevo)
        completados += 1
    return Completado(completados, list(fallos.items()))


# --- Sin la red


def leer_cabecera(datos: bytes) -> Cabecera:
    """Los 80 bytes de la cabecera de un bloque, si costó trabajo hacerla."""
    if len(datos) != 80:
        raise CabeceraInvalida("una cabecera son 80 bytes")
    hora, bits = struct.unpack_from("<II", datos, 68)
    exponente, mantisa = bits >> 24, bits & 0x7FFFFF
    objetivo = mantisa << 8 * (exponente - 3) if exponente > 3 else (
        mantisa >> 8 * (3 - exponente)
    )
    hash = hashlib.sha256(hashlib.sha256(datos).digest()).digest()
    if (
        bits & 0x800000
        or not 0 < objetivo < 2**256
        or int.from_bytes(hash, "little") > objetivo
    ):
        raise CabeceraInvalida("su prueba de trabajo no es válida")
    if OBJETIVO_MAXIMO / objetivo < DIFICULTAD_MINIMA:
        raise CabeceraInvalida(
            "tiene muy poco trabajo para ser de Bitcoin hoy: pudo fabricarse"
        )
    return Cabecera(
        raiz=datos[36:68],
        hora=datetime.fromtimestamp(hora, timezone.utc),
        hash=hash[::-1].hex(),
    )


def _revisar(
    recibo: Recibo, vigentes: set[str], cabeceras: dict[bytes, Cabecera]
) -> Revisado:
    revisado = Revisado(recibo.lote, recibo.enviado_en)
    sello = _leer(recibo)
    if sello is None:
        revisado.problema = "su recibo no se puede leer o es de otro hash"
        return revisado
    if recibo.hash not in vigentes:
        revisado.problema = (
            f"el hash anclado, {recibo.hash}, ya no está en la cadena:"
            " rehicieron o borraron lotes, o esta no es la base"
        )
    revisado.pendientes = sorted({uri for _, uri in _pendientes(sello)})
    for altura, raiz in sorted(_bloques(sello)):
        bloque = Bloque(altura, raiz[::-1].hex())
        if cabecera := cabeceras.get(raiz):
            bloque.hora, bloque.hash = cabecera.hora, cabecera.hash
        revisado.bloques.append(bloque)
    if not (revisado.problema or revisado.pendientes or revisado.bloques):
        revisado.problema = "su recibo no lleva a ningún bloque de Bitcoin"
    return revisado


def revisar(almacen: Almacen, cabeceras: Iterable[bytes] = ()) -> Revision:
    """Comprueba los recibos contra la cadena y las cabeceras que se den.

    Lanza `CadenaRota` o `CabeceraInvalida`. Que una cabecera sea la del bloque
    de esa altura no se ve aquí: hay que comparar su hash.
    """
    leidas = {c.raiz: c for c in map(leer_cabecera, cabeceras)}
    recibos = almacen.recibos()
    vigentes = {lote.hash: lote.lote for lote in cadena(almacen)}
    revisados = [_revisar(recibo, set(vigentes), leidas) for recibo in recibos]
    usadas = {bloque.hash for r in revisados for bloque in r.bloques}
    anclados = {recibo.hash for recibo in recibos}
    return Revision(
        recibos=revisados,
        sin_recibo=[n for hash, n in vigentes.items() if hash not in anclados],
        ajenas=[c.hash for c in leidas.values() if c.hash not in usadas],
    )


def exportar(almacen: Almacen, carpeta: str | Path) -> list[Path]:
    """Escribe `lote-N.json` y su `.ots`, que comprueba el cliente oficial (`ots`).

    No pisa nada: lanza FileExistsError si alguno de los archivos ya existe.
    """
    lotes = {lote.hash: lote for lote in cadena(almacen)}
    carpeta = Path(carpeta)
    archivos = {}
    for recibo in almacen.recibos():
        if recibo.hash in lotes and _leer(recibo) is not None:
            datos = carpeta / f"lote-{lotes[recibo.hash].lote}.json"
            archivos[datos] = lote_canonico(lotes[recibo.hash])
            archivos[datos.with_name(datos.name + ".ots")] = recibo.recibo
    for archivo in archivos:
        if archivo.exists():
            raise FileExistsError(f"ya existe {archivo}")
    carpeta.mkdir(parents=True, exist_ok=True)
    for archivo, contenido in archivos.items():
        with archivo.open("xb") as abierto:
            abierto.write(contenido)
    return [archivo for archivo in archivos if archivo.suffix == ".ots"]

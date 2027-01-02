#!/usr/bin/env python3
"""Comprueba lo exportado por Cotejo sin la base y sin instalar nada.

Solo usa la biblioteca estándar: se puede copiar este archivo y correrlo aparte.

    python3 verificador.py --cadena cadena.json [--notas notas.jsonl]
    python3 verificador.py --prueba prueba.json [--cadena cadena.json]
    ... [--hash HASH_PUBLICADO]

Repite por su cuenta las cuentas de `cotejo.sello` (árbol de Merkle, RFC 6962),
a propósito: así no hay que fiarse del programa que exportó.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

FORMATO_CADENA = "cotejo-cadena-1"
FORMATO_PRUEBA = "cotejo-prueba-1"
CAMPOS_HOJA = ("url", "fuente", "titulo", "texto_sha256", "fecha_declarada", "visto_en")
CAMPOS_LOTE = ("lote", "anterior", "raiz", "hojas", "sellado_en", "hash")
# Lo que puede fallar al recorrer un archivo hecho con mala intención.
MALFORMADO = (ArithmeticError, AttributeError, IndexError, KeyError, RecursionError,
              TypeError, ValueError)


class NoVale(Exception):
    """Algo no cuadra; el mensaje dice qué."""


def _exigir(condicion: object, mensaje: str) -> None:
    if not condicion:
        raise NoVale(mensaje)


def _sha256(datos: bytes) -> bytes:
    return hashlib.sha256(datos).digest()


def _canonico(datos: dict) -> bytes:
    return json.dumps(
        datos, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _hoja(datos: dict) -> str:
    nota = {campo: datos[campo] for campo in CAMPOS_HOJA}
    _exigir(
        all(isinstance(v, str) or (c == "fecha_declarada" and v is None)
            for c, v in nota.items()),
        "datos de una nota mal formados",
    )
    return _sha256(b"\x00" + _canonico(nota)).hex()


def _es_hash(valor: object) -> bool:
    return isinstance(valor, str) and bool(re.fullmatch("[0-9a-f]{64}", valor))


def _nodo(izquierda: bytes, derecha: bytes) -> bytes:
    return _sha256(b"\x01" + izquierda + derecha)


def _raiz(hojas: list[bytes]) -> bytes:
    while len(hojas) > 1:
        arriba = [_nodo(*hojas[i : i + 2]) for i in range(0, len(hojas) - 1, 2)]
        hojas = arriba + [hojas[-1]] if len(hojas) % 2 else arriba
    return hojas[0] if hojas else _sha256(b"")


def _hash_lote(lote: dict) -> str:
    return _sha256(
        _canonico({c: lote[c] for c in CAMPOS_LOTE if c != "hash"})
    ).hex()


def _revisar_lote(lote: dict) -> None:
    _exigir(type(lote["lote"]) is int and type(lote["hojas"]) is int
            and isinstance(lote["sellado_en"], str), "un lote está mal formado")
    _exigir(_es_hash(lote["raiz"]) and _es_hash(lote["hash"]),
            f"lote {lote['lote']}: sus hashes no son hashes")
    _exigir(_hash_lote(lote) == lote["hash"],
            f"lote {lote['lote']}: sus datos no dan su hash")


def comprobar_cadena(cadena: dict) -> dict[int, tuple[dict, int, str]]:
    """De cada nota sellada: su lote, su posición y su hoja."""
    _exigir(cadena.keys() == {"formato", "lotes"}
            and cadena["formato"] == FORMATO_CADENA
            and isinstance(cadena["lotes"], list), "no es una cadena de Cotejo")
    selladas: dict[int, tuple[dict, int, str]] = {}
    anterior = None
    for numero, lote in enumerate(cadena["lotes"], 1):
        _exigir(lote.keys() == {*CAMPOS_LOTE, "notas"}, "un lote está mal formado")
        _revisar_lote(lote)
        _exigir(lote["lote"] == numero, f"falta o sobra el lote {numero}")
        _exigir(lote["anterior"] == anterior,
                f"lote {numero}: no enlaza con el anterior")
        notas = lote["notas"]
        _exigir(len(notas) == lote["hojas"] > 0,
                f"lote {numero}: le faltan o le sobran notas")
        for posicion, nota in enumerate(notas):
            id, hoja = nota["id"], nota["hoja"]
            _exigir(nota.keys() == {"id", "hoja"} and type(id) is int
                    and _es_hash(hoja), f"lote {numero}: una hoja está mal formada")
            _exigir(id not in selladas, f"la nota #{id} está en dos sitios")
            selladas[id] = (lote, posicion, hoja)
        _exigir(_raiz([bytes.fromhex(n["hoja"]) for n in notas]).hex() == lote["raiz"],
                f"lote {numero}: sus notas no dan su raíz")
        anterior = lote["hash"]
    return selladas


def comprobar_notas(
    notas: list[dict], selladas: dict[int, tuple[dict, int, str]]
) -> tuple[list[str], int, int]:
    """Fallos, cuántas cuadran y cuántas están sin sellar."""
    fallos = []
    vistas: set[int] = set()
    bien = sin_sellar = 0
    for nota in notas:
        id = nota["id"]
        _exigir(type(id) is int, "una nota no tiene un id válido")
        if id in vistas:
            fallos.append(f"Nota #{id}: sale dos veces")
            continue
        vistas.add(id)
        if id not in selladas:
            if nota["estado"] == "sin_sellar" and nota["lote"] is None:
                sin_sellar += 1
            else:
                fallos.append(f"Nota #{id}: no está en la cadena o no se puede leer")
            continue
        lote, posicion, hoja = selladas[id]
        dice = (nota["estado"], nota["lote"], nota["posicion"], nota["hoja"],
                nota["lote_hash"], nota["lote_raiz"], nota["lote_sellado_en"])
        real = ("sellada", lote["lote"], posicion, hoja,
                lote["hash"], lote["raiz"], lote["sellado_en"])
        if dice != real:
            fallos.append(f"Nota #{id}: alterada, o su lote no es el de la cadena")
        elif _hoja(nota) != hoja:
            fallos.append(f"Nota #{id}: sus datos no dan su hoja")
        else:
            bien += 1
    fallos += [f"Nota #{id}: sellada pero no está en el archivo de notas"
               for id in sorted(selladas.keys() - vistas)]
    return fallos, bien, sin_sellar


def comprobar_prueba(prueba: dict) -> dict:
    """El lote de una prueba de `cotejo prueba`, si la nota llega hasta él."""
    _exigir(prueba.keys() == {"formato", "alcance", "nota", "posicion", "camino",
                              "lote"}
            and prueba["formato"] == FORMATO_PRUEBA
            and prueba["nota"].keys() == set(CAMPOS_HOJA)
            and prueba["lote"].keys() == set(CAMPOS_LOTE),
            "no es una prueba de Cotejo")
    lote = prueba["lote"]
    _revisar_lote(lote)
    i, total = prueba["posicion"], lote["hojas"]
    # 2**63: más no cabe en la base.
    _exigir(type(i) is int and 0 <= i < total < 2**63, "posición fuera del lote")
    actual = bytes.fromhex(_hoja(prueba["nota"]))
    _exigir(all(map(_es_hash, prueba["camino"])), "camino mal formado")
    pasos = iter(bytes.fromhex(paso) for paso in prueba["camino"])
    while total > 1:
        if i ^ 1 < total:
            hermana = next(pasos, None)
            _exigir(hermana is not None, "al camino le faltan pasos")
            actual = _nodo(hermana, actual) if i % 2 else _nodo(actual, hermana)
        i //= 2
        total = (total + 1) // 2
    _exigir(next(pasos, None) is None and actual.hex() == lote["raiz"],
            "la nota no lleva a la raíz del lote")
    return lote


def _sin_repetidas(pares: list[tuple[str, object]]) -> dict:
    datos = dict(pares)
    if len(datos) != len(pares):
        # Quien lea el archivo podría ver un valor y aquí comprobarse otro.
        raise ValueError("hay claves repetidas")
    return datos


def _leer(texto: str) -> object:
    return json.loads(texto, object_pairs_hook=_sin_repetidas)


def _verificar(args: argparse.Namespace) -> int:
    hashes: list[str] = []
    selladas = None
    if args.cadena:
        cadena = _leer(Path(args.cadena).read_text(encoding="utf-8"))
        selladas = comprobar_cadena(cadena)
        hashes = [lote["hash"] for lote in cadena["lotes"]]
        _exigir(hashes, "la cadena está vacía: no hay nada que comprobar")
        print(f"Cadena coherente. Lotes: {len(hashes)}. Selladas: {len(selladas)}")
        print(f"Hash del último lote: {hashes[-1]}")
    fallos: list[str] = []
    if args.notas:
        texto = Path(args.notas).read_text(encoding="utf-8")
        # Solo "\n" separa líneas en JSONL; splitlines() partiría de más.
        notas = [_leer(linea) for linea in texto.split("\n") if linea.strip()]
        fallos, bien, sin_sellar = comprobar_notas(notas, selladas)
        print(f"Notas que cuadran: {bien}")
        print(f"Sin sellar (no comprobadas): {sin_sellar}")
        print("El autor, las historias, los enlaces y las versiones no van en el"
              " hash: no se comprueban.")
    for archivo in args.prueba:
        lote = comprobar_prueba(_leer(Path(archivo).read_text(encoding="utf-8")))
        if selladas is None:
            hashes.append(lote["hash"])
        else:
            _exigir(lote["hash"] in hashes,
                    "el lote de la prueba no está en la cadena")
        print(f"Prueba coherente. Lote {lote['lote']}: {lote['hash']}")
    if args.hash:
        if args.hash.strip().lower() in hashes:
            print("El hash publicado es el de un lote de lo comprobado.")
        else:
            fallos.append("El hash publicado no es el de ningún lote")
    for fallo in fallos:
        print(fallo)
    if fallos:
        print("NO VALE.")
        return 1
    print("Coherente. No demuestra las fechas ni que lo dicho sea cierto. Quien"
          " tenga la base puede rehacer la cadena: compárala con un hash publicado"
          " fuera (--hash).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="verificador", description="Comprueba lo exportado por Cotejo."
    )
    parser.add_argument("--cadena", metavar="ARCHIVO", help="de `exportar cadena`")
    parser.add_argument("--notas", metavar="ARCHIVO", help="de `exportar jsonl`")
    parser.add_argument("--prueba", metavar="ARCHIVO", action="append", default=[],
                        help="de `cotejo prueba`; se puede repetir")
    parser.add_argument("--hash", metavar="HASH", help="uno publicado fuera")
    args = parser.parse_args(argv)
    if not (args.cadena or args.prueba):
        parser.error("hace falta --cadena o --prueba")
    if args.notas and not args.cadena:
        parser.error("--notas necesita --cadena")
    try:
        return _verificar(args)
    except NoVale as error:
        print(f"NO VALE: {error}.")
    except OSError as error:
        print(f"No se pudo leer: {error}")
    except MALFORMADO as error:
        print(f"No se pudo comprobar, archivo mal formado ({type(error).__name__}).")
    return 1


if __name__ == "__main__":
    sys.exit(main())

"""El subcomando `cotejo exportar`."""

import argparse
import os
import sqlite3
from pathlib import Path

from cotejo.agrupar import temas
from cotejo.almacen.base import Almacen
from cotejo.exportar import atom, datos, formatos
from cotejo.exportar.escribir import escribir
from cotejo.sello import ILEGIBLE, CadenaRota

FEEDS = ("historias.atom", "ediciones.atom")


class NoExportado(Exception):
    """No se exportó; el mensaje dice por qué."""


def _positivo(texto: str) -> int:
    numero = int(texto)
    if numero < 1:
        raise argparse.ArgumentTypeError("debe ser 1 o más")
    return numero


def registrar(comandos, comun: argparse.ArgumentParser) -> None:
    """Agrega `exportar` a los subcomandos de `cotejo`."""
    orden = comandos.add_parser(
        "exportar", help="sacar metadatos y hashes a archivos, sin los textos"
    )
    formatos_ = orden.add_subparsers(dest="formato", required=True)
    for nombre, ayuda, meta in (
        ("jsonl", "una nota por línea", "ARCHIVO"),
        ("csv", "para hojas de cálculo", "ARCHIVO"),
        ("cadena", "los lotes y sus hojas, para comprobarlos sin la base", "ARCHIVO"),
        ("atom", "historias recientes y ediciones detectadas", "CARPETA"),
    ):
        sub = formatos_.add_parser(nombre, parents=[comun], help=ayuda)
        sub.add_argument("--salida", required=True, metavar=meta)
        sub.add_argument("--sobrescribir", action="store_true",
                         help="reemplazar lo que ya exista")
        if nombre == "atom":
            sub.add_argument("--limite", type=_positivo, default=50, metavar="N",
                             help="entradas por fuente (por omisión: %(default)s)")
            sub.add_argument("--min-medios", type=_positivo, default=2, metavar="N",
                             help="medios independientes para que una historia salga"
                             " (por omisión: %(default)s)")


def _revisar(rutas: list[Path], base: str, sobrescribir: bool) -> None:
    """Antes de escribir nada: que no se pise la base ni algo que ya exista."""
    for ruta in rutas:
        if not ruta.parent.is_dir():
            raise NoExportado(f"no existe la carpeta {ruta.parent}")
        if ruta.exists() and os.path.exists(base) and os.path.samefile(ruta, base):
            raise NoExportado(f"{ruta} es la base de datos")
        if not sobrescribir and os.path.lexists(ruta):
            raise NoExportado(f"ya existe {ruta}; para reemplazarlo usa --sobrescribir")


def _contenidos(almacen: Almacen, args: argparse.Namespace) -> list[str]:
    if args.formato == "cadena":
        return [formatos.cadena_json(datos.cadena(almacen))]
    if args.formato == "jsonl":
        return [formatos.jsonl(datos.registros(almacen))]
    if args.formato == "csv":
        return [formatos.csv_texto(datos.registros(almacen))]
    registros = datos.registros(almacen)
    return [
        atom.historias(temas(almacen, args.min_medios), args.limite),
        atom.ediciones(registros, args.limite),
    ]


def exportar(almacen: Almacen, args: argparse.Namespace, base: str) -> str:
    """Escribe lo pedido y dice qué escribió. Lanza `NoExportado`."""
    salida = Path(args.salida)
    rutas = [salida / n for n in FEEDS] if args.formato == "atom" else [salida]
    try:
        _revisar(rutas, base, args.sobrescribir)
        for ruta, contenido in zip(rutas, _contenidos(almacen, args), strict=True):
            escribir(ruta, contenido, args.sobrescribir)
    except CadenaRota as error:
        raise NoExportado(
            f"los lotes están alterados: {error}. Mira `cotejo verificar`"
        ) from None
    except OSError as error:
        # No `str(error)`: citaría el archivo temporal.
        raise NoExportado(
            f"no se pudo escribir en {salida}: {error.strerror or error}"
        ) from None
    except (*ILEGIBLE, sqlite3.Error) as error:
        raise NoExportado(
            f"hay un dato ilegible en la base ({error}). Mira `cotejo verificar`"
        ) from None
    return "\n".join(f"Escrito: {ruta}" for ruta in rutas)

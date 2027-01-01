"""Comandos `cotejo ronda`, `cotejo buscar` y `cotejo historia`."""

import argparse
import os
from datetime import timezone

from cotejo.almacen import abrir
from cotejo.almacen.base import Fila
from cotejo.descargar import obscura
from cotejo.embeddings import embeber
from cotejo.fuentes import leer_fuentes
from cotejo.ronda import Resumen, ronda


def _natural(texto: str) -> int:
    numero = int(texto)
    if numero < 0:
        raise argparse.ArgumentTypeError("no puede ser negativo")
    return numero


def _argumentos() -> argparse.ArgumentParser:
    comun = argparse.ArgumentParser(add_help=False)
    comun.add_argument("--db", metavar="RUTA",
                       help="archivo SQLite o DSN postgresql:// (por omisión:"
                       " la variable COTEJO_DB o cotejo.db)")

    parser = argparse.ArgumentParser(
        prog="cotejo", description="Archivo de noticias de medios mexicanos."
    )
    comandos = parser.add_subparsers(dest="comando", required=True)

    orden = comandos.add_parser("ronda", parents=[comun], help="capturar notas")
    orden.add_argument("--fuentes", default="fuentes.toml", metavar="RUTA",
                       help="lista de medios (por omisión: %(default)s)")
    orden.add_argument("--limite", type=_natural, metavar="N",
                       help="máximo de notas nuevas por fuente")

    for nombre, ayuda in (
        ("buscar", "notas que contienen un texto"),
        ("historia", "cronología de un caso, con versiones, copias y parecidas"),
    ):
        orden = comandos.add_parser(nombre, parents=[comun], help=ayuda)
        orden.add_argument("texto", metavar="TEXTO")
    return parser


def _legible(texto: str) -> str:
    """Una sola línea y sin caracteres de control: el texto viene de la web."""
    return "".join(c for c in " ".join(texto.split()) if c.isprintable())


def _linea(fila: Fila) -> str:
    visto = fila.visto_en.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    partes = [f"#{fila.id}", visto, _legible(fila.fuente), _legible(fila.titulo),
              _legible(fila.url)]
    if fila.versiones > 1:
        partes.append(f"[versión {fila.version} de #{fila.primera_id}]")
    if fila.original_id is not None:
        relacion = "copia de" if fila.tipo == "copia" else "parecida a"
        partes.append(f"[{relacion} #{fila.original_id}]")
    return " | ".join(partes)


def _resumen(resumen: Resumen) -> str:
    return "\n".join((
        f"Nuevas: {resumen.nuevas}",
        f"Versiones: {resumen.versiones}",
        f"Copias: {resumen.copias}",
        f"Parecidas: {resumen.parecidas}",
        f"Sin cambios: {resumen.sin_cambios}",
        f"Descartadas: {resumen.descartadas}",
        f"Errores: {resumen.errores}",
        f"Sin vector: {resumen.sin_vector}",
        f"Tiempo: {resumen.segundos:.1f} s",
    ))


def main(argv: list[str] | None = None) -> None:
    parser = _argumentos()
    args = parser.parse_args(argv)

    if args.comando == "ronda":
        # Antes de abrir la base: una ruta mal escrita no debe crearla.
        try:
            fuentes = leer_fuentes(args.fuentes)
        except (OSError, ValueError, KeyError, TypeError) as error:
            parser.error(f"no se pudo leer {args.fuentes}: {error}")

    try:
        almacen = abrir(args.db or os.environ.get("COTEJO_DB") or "cotejo.db")
    except ModuleNotFoundError as error:
        if error.name != "psycopg":
            raise
        parser.error("para usar Postgres instala el extra: cotejo[postgres]")
    try:
        if args.comando == "ronda":
            descargadores = {"obscura": obscura}
            print(_resumen(ronda(
                fuentes, almacen, descargadores, embeber, limite=args.limite
            )))
            return
        consulta = almacen.historia if args.comando == "historia" else almacen.buscar
        filas = consulta(args.texto)
        for fila in filas:
            print(_linea(fila))
        if not filas:
            print("Sin resultados.")
    finally:
        almacen.cerrar()

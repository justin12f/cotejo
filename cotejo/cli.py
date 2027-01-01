"""Comandos de Cotejo.

Capturar y buscar: `ronda`, `buscar`, `historia`. Temas: `agrupar`, `temas`,
`tema`. Prueba de existencia: `sellar`, `verificar`, `prueba`, `comprobar`.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import NoReturn

from cotejo.agrupar import UMBRAL_TEMA, Tema, agrupar, tema, temas
from cotejo.almacen import abrir
from cotejo.almacen.base import Almacen, Fila
from cotejo.descargar import obscura
from cotejo.embeddings import embeber
from cotejo.fuentes import leer_fuentes
from cotejo.ronda import Resumen, ronda
from cotejo.sello import (
    SinPrueba, Verificacion, comprobar, leer_prueba, prueba, sellar, verificar,
)


def _natural(texto: str) -> int:
    numero = int(texto)
    if numero < 0:
        raise argparse.ArgumentTypeError("no puede ser negativo")
    return numero


def _umbral(texto: str) -> float:
    numero = float(texto)
    if not -1 <= numero <= 1:  # tampoco pasa "nan"
        raise argparse.ArgumentTypeError("un coseno va de -1 a 1")
    return numero


def _id(texto: str) -> int:
    numero = _natural(texto)
    if numero >= 2**63:  # no cabe en la base
        raise argparse.ArgumentTypeError("no es un id")
    return numero


def _argumentos() -> argparse.ArgumentParser:
    comun = argparse.ArgumentParser(add_help=False)
    comun.add_argument("--db", metavar="RUTA",
                       help="archivo SQLite o DSN postgresql:// (por omisión:"
                       " la variable COTEJO_DB o cotejo.db)")

    con_umbral = argparse.ArgumentParser(add_help=False)
    con_umbral.add_argument("--umbral", type=_umbral, default=UMBRAL_TEMA,
                            metavar="X",
                            help="coseno mínimo para entrar en una historia"
                            " (por omisión: %(default)s)")

    parser = argparse.ArgumentParser(
        prog="cotejo", description="Archivo de noticias de medios mexicanos."
    )
    comandos = parser.add_subparsers(dest="comando", required=True)

    orden = comandos.add_parser("ronda", parents=[comun, con_umbral],
                                help="capturar notas, agruparlas y sellarlas")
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

    orden = comandos.add_parser("agrupar", parents=[comun, con_umbral],
                                help="poner cada nota en una historia")
    orden.add_argument("--rehacer", action="store_true",
                       help="olvidar lo agrupado y calcularlo de nuevo")
    orden = comandos.add_parser("temas", parents=[comun],
                                help="historias publicadas por varios medios")
    orden.add_argument("--min-medios", type=_natural, default=2, metavar="N",
                       help="medios independientes (por omisión: %(default)s)")
    orden = comandos.add_parser("tema", parents=[comun],
                                help="cronología de una historia")
    orden.add_argument("id", type=_id, metavar="ID", help="el que da `temas`")

    comandos.add_parser("sellar", parents=[comun],
                        help="meter en un lote encadenado las notas sin sellar")
    comandos.add_parser("verificar", parents=[comun],
                        help="buscar cambios o borrados en lo ya sellado")
    orden = comandos.add_parser("prueba", parents=[comun],
                                help="prueba de una nota sellada, en JSON")
    orden.add_argument("id", type=_id, metavar="ID", help="el de la nota")
    orden = comandos.add_parser("comprobar",
                                help="comprobar una prueba, sin la base")
    orden.add_argument("archivo", metavar="ARCHIVO", help="lo que dio `prueba`")
    return parser


def _legible(texto: str) -> str:
    """Una sola línea y sin caracteres de control: el texto viene de la web."""
    return "".join(c for c in " ".join(texto.split()) if c.isprintable())


def _fecha(cuando: datetime) -> str:
    return cuando.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _linea(fila: Fila) -> str:
    visto = _fecha(fila.visto_en)
    partes = [f"#{fila.id}", visto, _legible(fila.fuente), _legible(fila.titulo),
              _legible(fila.url)]
    if fila.versiones > 1:
        partes.append(f"[versión {fila.version} de #{fila.primera_id}]")
    if fila.original_id is not None:
        relacion = "copia de" if fila.tipo == "copia" else "parecida a"
        partes.append(f"[{relacion} #{fila.original_id}]")
    return " | ".join(partes)


def _cuantos(n: int, uno: str, varios: str) -> str:
    return f"{n} {uno if n == 1 else varios}"


def _medios(grupo: Tema) -> str:
    return _cuantos(grupo.medios, "medio independiente", "medios independientes")


def _linea_tema(grupo: Tema) -> str:
    primera, ultima = grupo.notas[0], grupo.notas[-1]
    return " | ".join((
        f"#{grupo.id}",
        _medios(grupo),
        _cuantos(len(grupo.notas), "nota", "notas"),
        f"{_fecha(primera.visto_en)} a {_fecha(ultima.visto_en)}",
        _legible(primera.titulo),
    ))


def _cronologia(grupo: Tema) -> str:
    asignada = max(n.asignada_en for n in grupo.notas)
    lineas = [
        f"Historia #{grupo.id}: {_medios(grupo)}. Agrupación automática al"
        f" {_fecha(asignada)}; puede equivocarse."
    ]
    for nota in grupo.notas:
        puntaje = "" if nota.puntaje is None else f" | [coseno {nota.puntaje:.2f}]"
        lineas.append(_linea(nota) + puntaje)
    return "\n".join(lineas)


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
        f"Agrupadas: {resumen.agrupadas}",
        f"Selladas: {resumen.selladas}",
        f"Tiempo: {resumen.segundos:.1f} s",
    ))


def _sellado(almacen: Almacen) -> str:
    nuevo = sellar(almacen)
    lineas = [f"Selladas: {nuevo.hojas if nuevo else 0}"]
    lote = nuevo or next(reversed(almacen.lotes()), None)
    if lote:
        lineas += [
            "El hash del último lote solo prueba fechas ante terceros si se publica"
            " fuera de este archivo:",
            f"Lote {lote.lote}: {lote.hash}",
        ]
    return "\n".join(lineas)


def _revision(revision: Verificacion) -> str:
    lineas = [f"Nota #{id}: alterada después de sellarla" for id in revision.alteradas]
    lineas += [f"Nota #{id}: borrada después de sellarla" for id in revision.borradas]
    lineas += [f"Lote {numero}: {fallo}" for numero, fallo in revision.fallos]
    if revision.integro:
        lineas.append(
            "Sin cambios en lo sellado." if revision.lotes else "Nada sellado."
        )
    lineas += [
        f"Lotes: {revision.lotes}",
        f"Selladas: {revision.notas}",
        f"Sin sellar: {revision.sin_sellar}",
    ]
    if revision.ultimo:
        lineas += [
            "Si faltan los últimos lotes o se rehízo toda la cadena, aquí no se ve:"
            " compara con un hash publicado fuera.",
            f"Hash del último lote: {_legible(str(revision.ultimo))}",
        ]
    return "\n".join(lineas)


def _json(datos: dict) -> str:
    """JSON que se puede leer, con los caracteres de control escapados."""
    return "".join(
        c if c.isprintable() or c == "\n" else json.dumps(c)[1:-1]
        for c in json.dumps(datos, ensure_ascii=False, indent=2)
    )


def _comprobada(datos: dict) -> str:
    nota, lote = datos["nota"], datos["lote"]
    return "\n".join((
        "Prueba válida: la nota estaba en el lote.",
        datos["alcance"],
        *(f"{clave}: {_legible(valor or 'no consta')}"
          for clave, valor in nota.items()),
        f"Lote {lote['lote']}, sellado según el archivo:"
        f" {_legible(lote['sellado_en'])}",
        f"Hash del lote: {lote['hash']}",
    ))


def _fallar(mensaje: str) -> NoReturn:
    print(mensaje, file=sys.stderr)
    raise SystemExit(1)


def main(argv: list[str] | None = None) -> None:
    parser = _argumentos()
    args = parser.parse_args(argv)

    if args.comando == "comprobar":
        try:
            datos = leer_prueba(args.archivo)
        except (OSError, ValueError) as error:
            _fallar(f"La prueba no es válida: no se pudo leer {args.archivo}: {error}")
        if not comprobar(datos):
            _fallar("La prueba no es válida: está mal formada o la cambiaron.")
        print(_comprobada(datos))
        return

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
                fuentes, almacen, descargadores, embeber,
                limite=args.limite, umbral=args.umbral,
            )))
            return
        if args.comando == "agrupar":
            asignadas = agrupar(almacen, args.umbral, rehacer=args.rehacer)
            print(f"Agrupadas: {asignadas}")
            return
        if args.comando == "temas":
            grupos = temas(almacen, args.min_medios)
            print("\n".join(map(_linea_tema, grupos)) or "Sin resultados.")
            return
        if args.comando == "tema":
            grupo = tema(almacen, args.id)
            print(_cronologia(grupo) if grupo else "Sin resultados.")
            return
        if args.comando == "sellar":
            print(_sellado(almacen))
            return
        if args.comando == "verificar":
            revision = verificar(almacen)
            print(_revision(revision))
            if not revision.integro:
                raise SystemExit(1)
            return
        if args.comando == "prueba":
            try:
                print(_json(prueba(almacen, args.id)))
            except SinPrueba as error:
                _fallar(f"Sin prueba: {error}.")
            return
        consulta = almacen.historia if args.comando == "historia" else almacen.buscar
        filas = consulta(args.texto)
        for fila in filas:
            print(_linea(fila))
        if not filas:
            print("Sin resultados.")
    finally:
        almacen.cerrar()

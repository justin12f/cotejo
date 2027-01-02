"""Comandos de Cotejo.

Capturar y buscar: `ronda`, `buscar`, `historia`. Temas: `agrupar`, `temas`,
`tema`. Prueba de existencia: `sellar`, `verificar`, `prueba`, `comprobar`.
Publicarla fuera, solo si se pide y se confirma: `anclar`, `anclajes`.
Consultar desde el navegador: `web`. Sacar a archivos: `exportar`. No volver a
capturar una dirección: `excluir`. Los del
análisis están en `cotejo/analisis/comandos.py`.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit

from cotejo.agrupar import UMBRAL_TEMA, Tema, agrupar, completar_vectores, tema, temas
from cotejo.almacen import abrir
from cotejo.almacen.base import Almacen, Fila, SinVectores
from cotejo.descargar import obscura
from cotejo.embeddings import embeber
from cotejo.exportar.comando import NoExportado, exportar, registrar
from cotejo.fuentes import leer_fuentes
from cotejo.navegador import navegador
from cotejo.historico import MINIMO_LIBRE, historico
from cotejo.ronda import Resumen, ronda
from cotejo.sello import (
    CadenaRota, SinPrueba, Verificacion, comprobar, leer_prueba, prueba, sellar, verificar,
)


AVISO_ANCLAR = (
    "Anclar manda un hash de los lotes sin anclar a servidores públicos, que lo"
    " incluyen en la cadena de bloques de Bitcoin. Es público, para siempre y no se"
    " puede deshacer: nadie, tampoco tú, puede borrarlo. No sale ninguna nota ni el"
    " hash de ningún lote, solo uno derivado de ellos; el servidor ve tu IP y la hora."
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


def _puerto(texto: str) -> int:
    numero = int(texto)
    if not 1 <= numero <= 65535:
        raise argparse.ArgumentTypeError("un puerto va de 1 a 65535")
    return numero


def _url(texto: str) -> str:
    try:
        partes = urlsplit(texto)
        partes.port
    except ValueError:
        partes = None
    if not partes or partes.scheme not in ("http", "https") or not partes.hostname:
        raise argparse.ArgumentTypeError("debe ser una dirección http(s) completa")
    return texto


def _hash(texto: str) -> str:
    hash = texto.strip().lower()
    if not re.fullmatch("[0-9a-f]{64}", hash):
        raise argparse.ArgumentTypeError("son 64 cifras hexadecimales")
    return hash


def _cabecera(texto: str) -> bytes:
    if not re.fullmatch("[0-9a-fA-F]{160}", texto.strip()):
        raise argparse.ArgumentTypeError("son 160 cifras hexadecimales")
    return bytes.fromhex(texto)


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

    orden = comandos.add_parser(
        "historico", parents=[comun],
        help="capturar lo antiguo de cada medio, a partir de sus sitemaps",
        description="Va de lo más nuevo a lo más viejo, una nota de cada medio por"
        " turno, y sigue donde iba. Lo capturado no se revisita ni se agrupa.",
    )
    orden.add_argument("--fuentes", default="fuentes.toml", metavar="RUTA",
                       help="lista de medios (por omisión: %(default)s)")
    orden.add_argument("--medio", metavar="NOMBRE", help="solo ese medio")
    orden.add_argument("--estado", default="historico.json", metavar="RUTA",
                       help="por dónde va (por omisión: %(default)s)")
    orden.add_argument("--limite", type=_natural, metavar="N",
                       help="máximo de notas en esta pasada")
    orden.add_argument("--segundos", type=_natural, metavar="S",
                       help="máximo de tiempo en esta pasada")
    orden.add_argument("--min-libre", type=_natural, metavar="GB",
                       default=MINIMO_LIBRE // 1024**3,
                       help="disco que no se toca (por omisión: %(default)s GB)")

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
    orden = comandos.add_parser(
        "verificar", parents=[comun],
        help="buscar cambios o borrados en lo ya sellado",
        description="Recalcula lo sellado de cada nota: dirección, medio, título,"
        " texto, fecha declarada y cuándo se vio. El autor no se sella: si"
        " cambia, aquí no se nota. Sale con error si algo cambió o si no hay"
        " nada sellado.",
    )
    orden.add_argument("--hash", type=_hash, metavar="HASH",
                       help="confirmar que es el de un lote de la cadena, por"
                       " ejemplo uno que se publicó fuera")
    orden = comandos.add_parser("prueba", parents=[comun],
                                help="prueba de una nota sellada, en JSON")
    orden.add_argument("id", type=_id, metavar="ID", help="el de la nota")
    orden = comandos.add_parser("comprobar",
                                help="comprobar una prueba, sin la base")
    orden.add_argument("archivo", metavar="ARCHIVO", help="lo que dio `prueba`")

    orden = comandos.add_parser("web", parents=[comun],
                                help="consultar el archivo desde el navegador")
    orden.add_argument("--host", default="127.0.0.1", metavar="H",
                       help="dirección en la que escucha (por omisión: %(default)s,"
                       " solo esta máquina)")
    orden.add_argument("--puerto", type=_puerto, default=8000, metavar="P",
                       help="por omisión: %(default)s")

    orden = comandos.add_parser(
        "excluir", parents=[comun],
        help="no volver a capturar unas direcciones",
        description="Las rondas dejan de pedir y guardar esas direcciones, también"
        " las revisitas. De cada una se guarda un hash, no la dirección. No borra lo"
        " ya archivado: ver docs/correcciones.md.",
    )
    orden.add_argument("urls", nargs="*", type=_url, metavar="URL")
    modo = orden.add_mutually_exclusive_group()
    modo.add_argument("--quitar", action="store_true",
                      help="que se puedan volver a capturar")
    modo.add_argument("--lista", action="store_true",
                      help="hash de las direcciones excluidas y desde cuándo")

    # Sin abreviaturas: la confirmación se escribe entera.
    orden = comandos.add_parser(
        "anclar", parents=[comun], allow_abbrev=False,
        help="PUBLICAR fuera un hash de los lotes; no se puede deshacer",
        description=AVISO_ANCLAR,
    )
    orden.add_argument("--calendario", action="append", default=[], metavar="URL",
                       help="servidor OpenTimestamps; se puede repetir. No hay"
                       " ninguno por omisión: ver docs/anclaje.md")
    orden.add_argument("--confirmo-publicar", action="store_true",
                       help="sin esto no se publica nada")
    orden = comandos.add_parser(
        "anclajes", parents=[comun], allow_abbrev=False,
        help="comprobar los recibos de lo anclado",
        description="Comprueba los recibos sin usar la red, salvo con --completar.",
    )
    orden.add_argument("--completar", action="store_true",
                       help="antes, pedir a los calendarios lo que falta de los"
                       " recibos; usa la red, pero no publica nada nuevo")
    orden.add_argument("--calendario", action="append", default=[], metavar="URL",
                       help="con --completar, preguntar también a este, si es el"
                       " del recibo")
    orden.add_argument("--cabecera", action="append", default=[], metavar="HEX",
                       type=_cabecera,
                       help="cabecera de un bloque de Bitcoin, para contrastar")
    orden.add_argument("--exportar", metavar="CARPETA",
                       help="escribir ahí cada lote y su recibo .ots")
    registrar(comandos, comun)

    from cotejo.analisis import comandos as analisis  # usa funciones de este módulo

    analisis.agregar(comandos, comun)
    return parser


def _legible(texto: str) -> str:
    """Una sola línea y sin caracteres de control: el texto viene de la web."""
    return "".join(c for c in " ".join(texto.split()) if c.isprintable())


def _fecha(cuando: datetime | None) -> str:
    if cuando is None:
        return "fecha ilegible"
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
    asignada = max((n.asignada_en for n in grupo.notas if n.asignada_en), default=None)
    lineas = [
        f"Historia #{grupo.id}: {_medios(grupo)}. Agrupación automática al"
        f" {_fecha(asignada)}; puede equivocarse."
    ]
    for nota in grupo.notas:
        puntaje = "" if nota.puntaje is None else f" | [coseno {nota.puntaje:.2f}]"
        lineas.append(_linea(nota) + puntaje)
    return "\n".join(lineas)


def _resumen(resumen: Resumen) -> str:
    lineas = [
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
    ]
    if resumen.cadena_rota:
        lineas.append("No se selló nada, los lotes están alterados."
                      " Mira `cotejo verificar`.")
    return "\n".join(lineas)


def _sellado(almacen: Almacen) -> str:
    sellado = sellar(almacen)
    lineas = [f"Nota #{id}: no se puede leer, sigue sin sellar"
              for id in sellado.ilegibles]
    lineas.append(f"Selladas: {sellado.lote.hojas if sellado.lote else 0}")
    lote = sellado.lote or next(reversed(almacen.lotes()), None)
    if lote:
        lineas += [
            "Ante terceros, la prueba de una nota solo cuenta si se publicó fuera de"
            " este archivo el hash de su propio lote, no el de otro.",
            f"Hash del lote {lote.lote}: {lote.hash}",
        ]
    return "\n".join(lineas)


def _revision(revision: Verificacion) -> str:
    lineas = [f"Nota #{id}: alterada después de sellarla" for id in revision.alteradas]
    lineas += [f"Nota #{id}: borrada después de sellarla" for id in revision.borradas]
    lineas += [f"Lote {numero}: {fallo}" for numero, fallo in revision.fallos]
    if revision.integro and revision.lotes:
        lineas.append("Sin cambios a la vista en lo sellado.")
    lineas += [
        f"Lotes: {revision.lotes}",
        f"Selladas: {revision.notas}",
        f"Sin sellar: {revision.sin_sellar}",
    ]
    if revision.lotes:
        lineas += [
            f"Hash del último lote: {_legible(str(revision.ultimo))}",
            "Lo que aquí no se ve: que falten los últimos lotes, o que alguien"
            " cambiara notas y rehiciera los lotes desde cualquiera de ellos, aunque"
            " sea solo el último. Para descartarlo, busca un hash publicado fuera:"
            " cotejo verificar --hash HASH",
        ]
    else:
        lineas.append(
            "Nada sellado: no hay nada que verificar. Ojo: si ya habías sellado,"
            " borraron los lotes o esta no es la base."
        )
    return "\n".join(lineas)


def _buscado(revision: Verificacion, hash: str) -> str:
    """Qué dice la cadena de un hash publicado fuera."""
    lote = revision.lote_con(hash)
    if lote is not None:
        return (
            f"El hash buscado es el del lote {lote}: ese lote y los anteriores son"
            " los que había cuando se publicó. De los posteriores no dice nada."
        )
    if revision.fallos:
        return "El hash buscado no se puede confirmar: hay lotes alterados."
    return (
        "El hash buscado no es el de ningún lote: si salió de este archivo,"
        " rehicieron o borraron lotes, o esta no es la base."
    )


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


def _anclar(almacen: Almacen, args: argparse.Namespace) -> None:
    from cotejo import anclaje

    if not args.confirmo_publicar:
        print(AVISO_ANCLAR)
        print(f"Lotes sin anclar: {len(anclaje.pendientes(almacen))}")
        _fallar("No se publicó nada. Para publicar: cotejo anclar --calendario URL"
                " --confirmo-publicar")
    hecho = anclaje.anclar(almacen, args.calendario, confirmado=True)
    if not hecho.lotes:
        print("No hay lotes sin anclar. No se publicó nada.")
        return
    for url, fallo in hecho.fallos:
        print(f"{_legible(url)}: {_legible(fallo)}", file=sys.stderr)
    if not hecho.aceptaron:
        _fallar("No se pudo anclar: ningún calendario dio un recibo. Ojo: alguno pudo"
                " recibir el hash aunque fallara su respuesta.")
    print(f"Lotes anclados: {len(hecho.lotes)}")
    print(f"Publicado en: {', '.join(map(_legible, hecho.aceptaron))}")
    print("Los recibos están en la base, pendientes de Bitcoin. Dentro de un día:"
          " cotejo anclajes --completar")


def _revisado(revisado) -> str:
    """Líneas de un recibo, diciendo solo lo que se comprobó."""
    nombre = f"Lote {revisado.lote}"
    lineas = [f"{nombre}: {_legible(revisado.problema)}"] if revisado.problema else []
    for bloque in revisado.bloques:
        if bloque.hora is None:
            lineas.append(
                f"{nombre}: su recibo lleva al bloque {bloque.altura} de Bitcoin, sin"
                " contrastar. Debe tener esta raíz de Merkle:"
                f" {bloque.raiz}"
            )
        else:
            lineas.append(
                f"{nombre}: ya existía el {_fecha(bloque.hora)} (hora del bloque, con"
                f" horas de margen) si el bloque {bloque.altura} de Bitcoin es"
                f" {bloque.hash}"
            )
    if revisado.pendientes and not revisado.bloques:
        lineas.append(
            f"{nombre}: pendiente en {', '.join(map(_legible, revisado.pendientes))};"
            " todavía no prueba nada ante terceros"
        )
    return "\n".join(lineas)


def _anclajes(almacen: Almacen, args: argparse.Namespace) -> None:
    from cotejo import anclaje

    if args.completar:
        hecho = anclaje.completar(almacen, args.calendario)
        for donde, fallo in hecho.fallos:
            print(f"{_legible(donde)}: {_legible(fallo)}", file=sys.stderr)
        print(f"Recibos completados: {hecho.completados}")
    revision = anclaje.revisar(almacen, args.cabecera)
    for revisado in revision.recibos:
        print(_revisado(revisado))
    if revision.sin_recibo:
        print(f"Lotes sin anclar: {len(revision.sin_recibo)}")
    if not revision.recibos:
        print("Nada anclado. Ojo: si ya habías anclado, borraron los recibos o esta"
              " no es la base.")
    for hash in revision.ajenas:
        print(f"La cabecera del bloque {hash} no es de ningún recibo.")
    if args.exportar:
        for archivo in anclaje.exportar(almacen, args.exportar):
            print(f"Escrito: {archivo}")
    if (
        not revision.recibos
        or revision.ajenas
        or any(revisado.problema for revisado in revision.recibos)
    ):
        raise SystemExit(1)


def _excluir(almacen: Almacen, args: argparse.Namespace) -> str:
    if args.lista:
        return "\n".join(f"{hash} | {_fecha(cuando)}"
                         for hash, cuando in almacen.exclusiones()) or "Sin resultados."
    if args.quitar:
        return f"Quitadas: {sum([almacen.readmitir(url) for url in args.urls])}"
    ahora = datetime.now(timezone.utc)
    quedan = sorted({id for url in args.urls for id in almacen.excluir(url, ahora)})
    lineas = [f"Excluidas: {len(args.urls)}. No se volverán a capturar."]
    if quedan:
        lineas.append(
            f"Siguen archivadas y a la vista: {', '.join(f'#{id}' for id in quedan)}."
            " Para retirarlas, sigue docs/correcciones.md.")
    return "\n".join(lineas)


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

    if args.comando in ("ronda", "historico"):
        # Antes de abrir la base: una ruta mal escrita no debe crearla.
        try:
            fuentes = leer_fuentes(args.fuentes)
        except (OSError, ValueError, KeyError, TypeError) as error:
            parser.error(f"no se pudo leer {args.fuentes}: {error}")

    if args.comando == "excluir" and args.lista == bool(args.urls):
        parser.error("excluir: da una o más URL, o solo --lista")

    if args.comando in ("anclar", "anclajes"):
        # Antes de abrir la base, y solo aquí: es un extra.
        try:
            from cotejo import anclaje
        except ModuleNotFoundError as error:
            if error.name.partition(".")[0] != "opentimestamps":
                raise
            parser.error("para anclar instala el extra: cotejo[anclaje]")
        if args.comando == "anclar" and args.confirmo_publicar and not args.calendario:
            parser.error("falta --calendario: no hay ninguno por omisión")

    from cotejo.analisis import comandos as analisis

    ia = analisis.preparar(args)

    destino = args.db or os.environ.get("COTEJO_DB") or "cotejo.db"
    if args.comando == "web":
        from cotejo.web.ajustes import Ajustes

        try:
            ajustes = Ajustes.leer(os.environ)
        except ValueError as error:
            parser.error(str(error))
        try:
            # Aquí dentro: los demás comandos no necesitan el extra.
            from cotejo.web.app import servir

            servir(destino, args.host, args.puerto, ajustes)
        except ModuleNotFoundError as error:
            modulo = (error.name or "").partition(".")[0]
            extra = {"psycopg": "postgres", "fastapi": "web", "starlette": "web",
                     "jinja2": "web", "uvicorn": "web"}.get(modulo)
            if extra is None:
                raise
            parser.error(f"falta un extra: instala cotejo[{extra}]")
        return
    if (
        args.comando in ("verificar", "exportar", "anclar", "anclajes", "excluir")
        and not destino.startswith(("postgresql://", "postgres://"))
        and not Path(destino).exists()
    ):
        # Abrirla la crearía vacía.
        accion = "abrir" if args.comando == "anclajes" else args.comando
        _fallar(f"No se pudo {accion}: no existe la base {destino}")
    try:
        almacen = abrir(destino)
    except ModuleNotFoundError as error:
        if error.name != "psycopg":
            raise
        parser.error("para usar Postgres instala el extra: cotejo[postgres]")
    try:
        if args.comando == "ronda":
            descargadores = {"obscura": obscura, "navegador": navegador}
            print(_resumen(ronda(
                fuentes, almacen, descargadores, embeber,
                limite=args.limite, umbral=args.umbral,
            )))
            return
        if args.comando == "historico":
            if args.medio:
                fuentes = [f for f in fuentes if f.nombre == args.medio]
            if not any(f.archivo for f in fuentes):
                _fallar("Ningún medio de esos tiene `archivo` en la lista.")
            hecho = historico(
                fuentes, almacen, {"obscura": obscura, "navegador": navegador},
                args.estado, limite=args.limite, segundos=args.segundos,
                min_libre=args.min_libre * 1024**3,
            )
            print(f"Del archivo: {hecho.nuevas} notas ({hecho.copias} copias),"
                  f" {hecho.descartadas} sin texto, {hecho.errores} errores.")
            if hecho.sin_disco:
                _fallar("Queda poco disco: no se captura más.")
            return
        if args.comando == "agrupar":
            faltan = completar_vectores(almacen, embeber)
            try:
                asignadas = agrupar(almacen, args.umbral, rehacer=args.rehacer)
            except SinVectores as error:
                _fallar("No se rehizo nada, lo agrupado sigue como estaba: ninguna"
                        f" nota tiene vector del modelo {_legible(str(error))}."
                        " Revisa Ollama y COTEJO_MODELO.")
            print(f"Agrupadas: {asignadas}")
            print(f"Sin vector: {faltan}")
            if faltan:
                print("Para calcular los que faltan, revisa que Ollama responda y"
                      " repite `cotejo agrupar`.")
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
            try:
                print(_sellado(almacen))
            except CadenaRota as error:
                _fallar(f"No se selló nada, los lotes están alterados: {error}."
                        " Mira `cotejo verificar`.")
            return
        if args.comando in ("anclar", "anclajes"):
            try:
                (_anclar if args.comando == "anclar" else _anclajes)(almacen, args)
            except CadenaRota as error:
                _fallar(f"Los lotes están alterados: {error}. Mira `cotejo verificar`.")
            except (OSError, ValueError) as error:  # calendario, cabecera o carpeta
                _fallar(f"No se pudo: {error}.")
            return
        if args.comando == "verificar":
            revision = verificar(almacen)
            print(_revision(revision))
            if args.hash:
                print(_buscado(revision, args.hash))
            if (
                not revision.integro
                or not revision.lotes
                or (args.hash and revision.lote_con(args.hash) is None)
            ):
                raise SystemExit(1)
            return
        if args.comando == "excluir":
            print(_excluir(almacen, args))
            return
        if args.comando == "exportar":
            try:
                print(exportar(almacen, args, destino))
            except NoExportado as error:
                _fallar(f"No se exportó: {_legible(str(error))}.")
            return
        if args.comando == "prueba":
            try:
                print(_json(prueba(almacen, args.id)))
            except SinPrueba as error:
                _fallar(f"Sin prueba: {error}.")
            return
        if args.comando in analisis.NOMBRES:
            analisis.ejecutar(args, almacen, ia)
            return
        consulta = almacen.historia if args.comando == "historia" else almacen.buscar
        filas = consulta(args.texto)
        for fila in filas:
            print(_linea(fila))
        if not filas:
            print("Sin resultados.")
    finally:
        almacen.cerrar()

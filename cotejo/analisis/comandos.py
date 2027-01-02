"""Comandos del análisis: `origen`, `medios`, `cambios`, `extraer` y `disputas`."""

import argparse
from datetime import timedelta

from cotejo.almacen.base import Almacen
from cotejo.analisis import deepseek
from cotejo.analisis.afirmaciones import InformeDisputas, ResumenIA, disputas, extraer
from cotejo.analisis.deepseek import DeepSeek, clave_del_entorno
from cotejo.analisis.historial import (
    HistorialMedio, Origen, historial_de_medios, origen,
)
from cotejo.analisis.tipos import Ausencia, Edicion
# `cli` importa este módulo ya dentro de sus funciones: no hay ciclo.
from cotejo.cli import _cuantos, _fallar, _fecha, _id, _legible

NOMBRES = ("origen", "medios", "cambios", "extraer", "disputas")
VACIO = "Sin resultados."


def _llamadas(texto: str) -> int:
    numero = int(texto)
    if not 1 <= numero <= deepseek.TOPE_LLAMADAS:
        raise argparse.ArgumentTypeError(f"va de 1 a {deepseek.TOPE_LLAMADAS}")
    return numero


def agregar(comandos, comun: argparse.ArgumentParser) -> None:
    """Añade los subcomandos."""
    orden = comandos.add_parser("origen", parents=[comun],
                                help="qué medio vimos primero en una historia")
    orden.add_argument("id", type=_id, metavar="ID", help="el que da `temas`")
    comandos.add_parser("medios", parents=[comun],
                        help="ediciones y desapariciones de cada medio")
    orden = comandos.add_parser("cambios", parents=[comun],
                                help="qué notas editó o quitó un medio")
    orden.add_argument("medio", metavar="MEDIO", help="como sale en `medios`")
    orden = comandos.add_parser(
        "extraer", parents=[comun],
        help="buscar disputas con DeepSeek (cuesta dinero)",
        description="Manda a DeepSeek el texto de las notas de historias con varios"
        " medios independientes y guarda en qué no concuerdan. Necesita la variable"
        f" {deepseek.VARIABLE_CLAVE}; sin ella no hace nada.",
    )
    orden.add_argument("--historia", type=_id, metavar="ID",
                       help="solo esta historia")
    orden.add_argument("--maximo", type=_llamadas, default=deepseek.LLAMADAS,
                       metavar="N",
                       help="llamadas a la API, de 1 a"
                       f" {deepseek.TOPE_LLAMADAS} (por omisión: %(default)s)")
    orden = comandos.add_parser("disputas", parents=[comun],
                                help="en qué no concuerdan las notas de una historia")
    orden.add_argument("id", type=_id, metavar="ID", help="el que da `temas`")


def _espera(tiempo: timedelta) -> str:
    minutos = int(tiempo.total_seconds()) // 60
    return f"+{minutos // 60} h {minutos % 60} min"


def _origen(resultado: Origen) -> str:
    medios = _cuantos(resultado.medios, "medio independiente", "medios independientes")
    lineas = [f"Historia #{resultado.historia}: {medios}, en el orden en que los vimos."]
    for i, x in enumerate(resultado.apariciones):
        partes = [
            _fecha(x.nota.visto_en) if i == 0 else _espera(x.despues),
            _legible(x.fuente), _cuantos(x.notas, "nota", "notas"),
            f"#{x.nota.id}", _legible(x.nota.titulo), _legible(x.nota.url),
        ]
        if not x.independiente:
            partes.append("[no independiente: copia o parecida a otra]")
        lineas.append(" | ".join(partes))
    lineas.append(
        "Es el orden en que lo vio este archivo, no quién lo publicó primero: una"
        " ronda recorre los medios uno tras otro."
    )
    return "\n".join(lineas)


def _medio(m: HistorialMedio) -> str:
    return " | ".join((
        _legible(m.fuente),
        _cuantos(m.notas, "nota", "notas"),
        f"{_cuantos(m.editadas, 'editada', 'editadas')}"
        f" ({_cuantos(m.ediciones, 'cambio', 'cambios')})",
        _cuantos(m.ausentes, "desaparecida", "desaparecidas"),
        _cuantos(m.volvieron, "volvió", "volvieron"),
    ))


def _medios(historial: list[HistorialMedio]) -> str:
    if not historial:
        return VACIO
    return "\n".join([
        *map(_medio, historial),
        "Cada nota solo se revisa durante sus primeras 48 horas en el archivo: lo"
        " que cambie o se quite después no se ve. Un cambio puede ser una"
        " corrección, una actualización o un resto del sitio; no es una falta.",
    ])


def _edicion(e: Edicion) -> str:
    partes = [_fecha(e.visto_en), f"#{e.id} cambió respecto a #{e.anterior_id}"]
    if e.cambio_titulo:
        partes.append(f"«{_legible(e.titulo_anterior)}» → «{_legible(e.titulo)}»")
    else:
        partes.append(_legible(e.titulo))
    return " | ".join((*partes, _legible(e.url)))


def _ausencia(a: Ausencia) -> str:
    fin = (f"volvió: {_fecha(a.vuelta)}" if a.vuelta
           else f"última visita: {_fecha(a.ultima)}")
    return " | ".join((
        _fecha(a.primera), f"#{a.id} respondió {a.estado}",
        _cuantos(a.veces, "visita", "visitas"), fin, _legible(a.titulo),
        _legible(a.url),
    ))


def _cambios(almacen: Almacen, medio: str) -> str:
    lineas = [(e.visto_en, _edicion(e)) for e in almacen.ediciones(medio)]
    lineas += [(a.primera, _ausencia(a)) for a in almacen.ausencias(medio)]
    return "\n".join(linea for _, linea in sorted(lineas)) or VACIO


def _extraccion(r: ResumenIA, maximo: int) -> str:
    return "\n".join((
        f"Notas leídas: {r.notas}",
        f"Afirmaciones: {r.afirmaciones}",
        f"Historias comparadas: {r.historias}",
        f"Disputas: {r.disputas}",
        f"Fallos: {r.fallos}",
        f"Llamadas: {r.llamadas} de {maximo}",
        f"Tokens: {r.uso.entrada} de entrada ({r.uso.cache} en caché),"
        f" {r.uso.salida} de salida",
    ))


def _disputas(informe: InformeDisputas) -> str:
    if informe.cuando is None:
        return ("Todavía no se ha comparado esta historia: hace falta"
                f" `cotejo extraer --historia {informe.historia}`.")
    lineas = [
        f"Historia #{informe.historia}: {len(informe.disputas)} en disputa, según"
        f" {_legible(informe.modelo)} al {_fecha(informe.cuando)}, entre"
        f" {_cuantos(informe.notas, 'nota', 'notas')}."
    ]
    if informe.sin_leer:
        lineas.append(f"Quedaron fuera {_cuantos(informe.sin_leer, 'nota', 'notas')}"
                      " que el modelo no supo procesar.")
    if not informe.al_dia:
        lineas.append("La historia ha cambiado desde entonces; esto puede estar atrasado.")
    for numero, disputa in enumerate(informe.disputas, 1):
        asunto = _legible(disputa.asunto) or "(sin asunto)"
        lineas.append(f"\n{numero}. {asunto} [asunto redactado por el modelo]")
        for letra, postura in zip("ABCDEF", disputa.posturas):
            medios = _cuantos(postura.medios, "medio independiente",
                              "medios independientes")
            lineas.append(f"  Estas dicen {letra} ({medios}):")
            for voz in postura.voces:
                notas = "" if voz.vigente else " [el medio cambió la nota después]"
                if voz.copias:
                    copias = ", ".join(map(_legible, voz.copias))
                    notas += f" [mismo texto en: {copias}]"
                lineas.append(f"    #{voz.nota.id} {_legible(voz.nota.fuente)}:"
                              f" «{_legible(voz.cita)}»{notas}")
    lineas.append(
        "\nLas citas son literales; qué se contradice lo señaló un modelo de lenguaje"
        " y puede equivocarse o callar algo. Cotejo no dice quién tiene razón."
    )
    return "\n".join(lineas)


def preparar(args: argparse.Namespace) -> DeepSeek | None:
    """Antes de abrir la base: sin clave, `extraer` no toca nada."""
    if args.comando != "extraer":
        return None
    clave = clave_del_entorno()
    if clave is None:
        _fallar(f"DeepSeek está apagado: falta la variable {deepseek.VARIABLE_CLAVE}."
                " Cada uso cuesta dinero; el resto de Cotejo funciona sin él.")
    try:
        return DeepSeek(clave, args.maximo)
    except ValueError as error:
        _fallar(f"{error}.")


def ejecutar(args: argparse.Namespace, almacen: Almacen, ia: DeepSeek | None) -> None:
    if args.comando == "origen":
        resultado = origen(almacen, args.id)
        print(_origen(resultado) if resultado else VACIO)
    elif args.comando == "medios":
        print(_medios(historial_de_medios(almacen)))
    elif args.comando == "cambios":
        print(_cambios(almacen, args.medio))
    elif args.comando == "disputas":
        informe = disputas(almacen, args.id)
        print(_disputas(informe) if informe else VACIO)
    elif args.comando == "extraer":
        resumen = extraer(almacen, ia, args.historia)
        print(_extraccion(resumen, args.maximo))
        if resumen.por_tope:
            print(f"Quedan cosas por hacer: {resumen.detenido}."
                  " Repite el comando para seguir.")
        elif resumen.detenido:
            _fallar(f"Se detuvo antes de terminar: {resumen.detenido}.")

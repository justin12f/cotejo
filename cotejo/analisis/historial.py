"""Análisis sin IA: qué vio el archivo de cada historia y de cada medio.

Cuenta hechos y no califica a nadie: no hay puntajes ni orden de mejor a peor.
"""

import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta

from cotejo.agrupar import Tema, _raices, tema
from cotejo.almacen.base import Almacen, Miembro


@dataclass
class Aparicion:
    """Un medio dentro de una historia."""

    nota: Miembro  # la primera suya que vimos
    despues: timedelta  # de la primera de la historia
    notas: int  # direcciones distintas
    independiente: bool  # False si todo lo suyo es copia o parecido a lo de otro

    @property
    def fuente(self) -> str:
        return self.nota.fuente


@dataclass
class Origen:
    """Quién vimos primero en una historia; no es quién publicó primero."""

    historia: int
    medios: int  # independientes
    apariciones: list[Aparicion]  # en el orden en que vimos a cada medio

    @property
    def primera(self) -> Aparicion:
        return self.apariciones[0]


@dataclass
class HistorialMedio:
    """Lo que vimos hacer a un medio con las notas archivadas."""

    fuente: str
    notas: int  # direcciones distintas
    editadas: int  # de ellas, las que cambiaron de texto
    ediciones: int  # cambios de texto en total
    ausentes: int  # respondían 404 o 410 la última vez que se miró
    volvieron: int  # estuvieron ausentes y hoy no


def origen_de(grupo: Tema) -> Origen:
    """En qué orden vimos a los medios de una historia."""
    raices = set(_raices(grupo.notas).values())
    por_medio: dict[str, list[Miembro]] = {}
    for nota in grupo.notas:  # ya vienen por `visto_en`
        por_medio.setdefault(nota.fuente, []).append(nota)
    inicio = grupo.notas[0].visto_en
    return Origen(grupo.id, grupo.medios, [
        Aparicion(
            nota=notas[0],
            despues=notas[0].visto_en - inicio,
            notas=len({n.url for n in notas}),
            independiente=any(n.id in raices for n in notas),
        )
        for notas in por_medio.values()
    ])


def origen(almacen: Almacen, historia: int) -> Origen | None:
    """`origen_de` una historia por su id; None si no existe."""
    grupo = tema(almacen, historia)
    return grupo and origen_de(grupo)


def _alfabetico(nombre: str) -> tuple[str, str]:
    """Sin acentos ni mayúsculas: «Éxito» va con la e."""
    letras = unicodedata.normalize("NFKD", nombre.casefold())
    return "".join(c for c in letras if not unicodedata.combining(c)), nombre


def historial_de_medios(almacen: Almacen) -> list[HistorialMedio]:
    """Ediciones y desapariciones de cada medio, por orden alfabético."""
    ediciones = almacen.ediciones()
    cambios = Counter(e.fuente for e in ediciones)
    editadas = Counter(fuente for fuente, _ in {(e.fuente, e.url) for e in ediciones})
    ausencias = almacen.ausencias()
    fuera = {(a.fuente, a.url) for a in ausencias if a.vuelta is None}
    ausentes = Counter(fuente for fuente, _ in fuera)
    volvieron = Counter(
        fuente for fuente, _ in {(a.fuente, a.url) for a in ausencias} - fuera
    )
    notas = almacen.notas_por_medio()
    return [
        HistorialMedio(fuente, notas[fuente], editadas[fuente], cambios[fuente],
                       ausentes[fuente], volvieron[fuente])
        for fuente in sorted(notas, key=_alfabetico)
    ]

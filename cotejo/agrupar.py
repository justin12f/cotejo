"""Capa 2: agrupa en historias las notas que tratan de lo mismo.

Una historia se nombra con el id de la nota que la abrió. El agrupamiento es
automático: una afirmación fechada y con puntaje, no una verdad.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from cotejo.almacen.base import Almacen, Miembro, NotaTema
from cotejo.deduplicar import coseno
from cotejo.embeddings import FALLOS_OLLAMA, Embeber

# Calibrado con 30 pares de notas reales de un solo día, etiquetados por un agente
# de IA: 0.70 separó mejor que 0.65 y 0.75. Aun así mezcla temas; ver el README.
UMBRAL_TEMA = 0.70
DIAS_TEMA = 7


@dataclass
class Tema:
    """Una historia: sus notas, de la más antigua a la más nueva."""

    id: int
    notas: list[Miembro]
    medios: int  # medios independientes


@dataclass
class _Historia:
    """Lo que hace falta saber de una historia para compararle notas."""

    suma: list[float] | None  # de sus vectores: mismo coseno que su media
    primera: datetime
    ultima: datetime

    norma: float | None = None  # de `suma`; None si hay que calcularla

    def agregar(self, nota: NotaTema) -> None:
        self.primera = min(self.primera, nota.visto_en)
        self.ultima = max(self.ultima, nota.visto_en)
        if nota.vector is None:
            return
        if self.suma is None:
            self.suma = list(nota.vector)
        else:
            self.suma = [a + b for a, b in zip(self.suma, nota.vector)]
        self.norma = None

    def parecido(self, vector: list[float], norma: float) -> float:
        """Coseno con el centroide."""
        if self.norma is None:
            self.norma = math.hypot(*self.suma)
        return coseno(vector, self.suma, norma, self.norma)


def _raices(notas: Sequence[NotaTema | Miembro]) -> dict[int, int]:
    """De cada nota, la nota de la que viene; una sin origen es su propia raíz.

    Una versión viene de la primera versión de su URL; una copia o parecida,
    de su original. Las que comparten raíz forman una familia.

    El origen siempre es anterior (de id menor): un enlace a sí misma o a una
    posterior no se sigue, así que no hay ciclos.
    """
    origen = {}
    for n in notas:
        if n.primera_id != n.id:
            origen[n.id] = n.primera_id
        elif n.original_id is not None and n.original_id < n.id:
            origen[n.id] = n.original_id
        else:
            origen[n.id] = None

    def raiz(id: int) -> int:
        while origen[id] in origen:
            id = origen[id]
        return id

    return {id: raiz(id) for id in origen}


def _cargar_vectores(
    almacen: Almacen,
    notas: list[NotaTema],
    raices: dict[int, int],
    de_familia: dict[int, int],
    historias: dict[int, _Historia],
    ventana: timedelta,
) -> None:
    """Pone en `notas` solo los vectores que pueden influir en esta pasada.

    Son los de las pendientes y los de las historias a su alcance: las que
    tocan su ventana y las que van a recibir a una seguidora.
    """
    pendientes = [n for n in notas if n.historia is None]
    # Las que hay que comparar: con vector y sin familia ya colocada.
    fechas = [
        n.visto_en
        for n in pendientes
        if n.tiene_vector and raices[n.id] not in de_familia
    ]
    if not fechas:
        return
    desde, hasta = min(fechas) - ventana, max(fechas) + ventana
    alcance = {de_familia.get(raices[n.id]) for n in pendientes}
    alcance |= {
        id for id, h in historias.items() if h.ultima >= desde and h.primera <= hasta
    }
    leer = [
        n for n in notas
        if n.tiene_vector and (n.historia is None or n.historia in alcance)
    ]
    vectores = almacen.vectores_de([n.id for n in leer])
    for n in leer:
        n.vector = vectores[n.id]
        if n.historia is not None:  # ya anotada: falta sumarla al centroide
            historias[n.historia].agregar(n)


def _asignar(
    almacen: Almacen,
    notas: list[NotaTema],
    umbral: float,
    ventana: timedelta,
) -> int:
    ahora = datetime.now(timezone.utc)
    raices = _raices(notas)
    historias: dict[int, _Historia] = {}
    de_familia: dict[int, int] = {}  # raíz -> historia
    asignadas = 0

    def anotar(nota: NotaTema, historia: int) -> None:
        historias.setdefault(
            historia, _Historia(None, nota.visto_en, nota.visto_en)
        ).agregar(nota)
        # La historia de la raíz manda sobre la de sus seguidoras.
        if nota.id == raices[nota.id]:
            de_familia[raices[nota.id]] = historia
        else:
            de_familia.setdefault(raices[nota.id], historia)

    def asignar(nota: NotaTema, historia: int, puntaje: float | None) -> None:
        nonlocal asignadas
        almacen.asignar_tema(nota.id, historia, puntaje, ahora)
        anotar(nota, historia)
        asignadas += 1

    for nota in notas:
        if nota.historia is not None:
            anotar(nota, nota.historia)
    pendientes = [n for n in notas if n.historia is None]
    if not any(n.tiene_vector or raices[n.id] in de_familia for n in pendientes):
        return 0
    _cargar_vectores(almacen, notas, raices, de_familia, historias, ventana)

    for nota in pendientes:  # en orden de captura
        historia = de_familia.get(raices[nota.id])
        if historia is not None:
            if nota.vector is not None:
                asignar(nota, historia, None)
            continue
        if nota.vector is None:
            continue
        norma = math.hypot(*nota.vector)
        puntaje, historia = max(
            (
                (h.parecido(nota.vector, norma), id)
                for id, h in historias.items()
                if h.suma is not None
                and h.primera - ventana <= nota.visto_en <= h.ultima + ventana
            ),
            key=lambda par: par[0],
            default=(0.0, None),
        )
        if historia is None or puntaje < umbral:
            asignar(nota, nota.id, None)
        else:
            asignar(nota, historia, puntaje)

    # Al final, las de su familia que no tienen vector: no cambian centroides.
    for nota in pendientes:
        historia = de_familia.get(raices[nota.id])
        if nota.vector is None and historia is not None:
            asignar(nota, historia, None)

    return asignadas


def completar_vectores(almacen: Almacen, embeber: Embeber) -> int:
    """Calcula los vectores que faltan del modelo actual; devuelve cuántos quedan.

    Se detiene tras `FALLOS_OLLAMA` fallos seguidos. Empieza por las notas más
    nuevas: si algunas fallan siempre, no tapan a las que lleguen después. No
    busca a qué notas se parecen: eso solo se hace al capturar.
    """
    pendientes = almacen.sin_vector()
    quedan = len(pendientes)
    fallos = 0
    for id in pendientes:
        vector = embeber(almacen.texto_de(id))
        if vector is not None:
            almacen.guardar_vector(id, vector)
            quedan -= 1
            fallos = 0
            continue
        fallos += 1
        if fallos == FALLOS_OLLAMA:
            break
    return quedan


def agrupar(
    almacen: Almacen,
    umbral: float = UMBRAL_TEMA,
    dias: int = DIAS_TEMA,
    rehacer: bool = False,
) -> int:
    """Asigna historia a las notas que no la tienen; devuelve cuántas asignó.

    Cada nota con vector va, en orden de captura, a la historia de centroide más
    cercano (coseno de `umbral` o más) con notas a `dias` días o menos; si no
    hay ninguna, abre una. Versiones, copias y parecidas siguen a su original.
    Con `rehacer` olvida lo asignado y lo calcula todo de nuevo; si ninguna nota
    tiene vector del modelo actual lanza `SinVectores` y no toca nada.
    """
    with almacen.agrupando(rehacer) as notas:
        return _asignar(almacen, notas, umbral, timedelta(days=dias))


def medios_independientes(notas: list[Miembro]) -> list[str]:
    """Medios independientes de una historia, en el orden en que se vieron.

    Una familia cuenta por el medio de su raíz: copiar no suma medios.
    """
    raices = set(_raices(notas).values())
    return list(dict.fromkeys(n.fuente for n in notas if n.id in raices))


def _tema(id: int, notas: list[Miembro]) -> Tema:
    return Tema(id, notas, len(medios_independientes(notas)))


def temas(almacen: Almacen, min_medios: int = 2) -> list[Tema]:
    """Historias con `min_medios` medios independientes o más, por antigüedad."""
    grupos: dict[int, list[Miembro]] = {}
    for miembro in almacen.miembros():
        grupos.setdefault(miembro.historia, []).append(miembro)
    todos = (_tema(id, notas) for id, notas in grupos.items())
    return [t for t in todos if t.medios >= min_medios]


def tema(almacen: Almacen, id: int) -> Tema | None:
    """Una historia con su cronología; None si no existe."""
    return next(iter(temas_de(almacen, [id])), None)


def temas_de(almacen: Almacen, ids: list[int]) -> list[Tema]:
    """Esas historias, en ese orden; las que no existen se omiten."""
    grupos: dict[int, list[Miembro]] = {id: [] for id in ids}
    for miembro in almacen.miembros_de(ids):
        grupos[miembro.historia].append(miembro)
    return [_tema(id, notas) for id, notas in grupos.items() if notas]

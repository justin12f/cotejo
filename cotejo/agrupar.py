"""Capa 2: agrupa en historias las notas que tratan de lo mismo.

Una historia se nombra con el id de la nota que la abrió. El agrupamiento es
automático: una afirmación fechada y con puntaje, no una verdad.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from cotejo.almacen.base import Almacen, Miembro, NotaTema
from cotejo.deduplicar import coseno

UMBRAL_TEMA = 0.70  # provisional: falta calibrarlo con notas reales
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

    def agregar(self, nota: NotaTema) -> None:
        self.primera = min(self.primera, nota.visto_en)
        self.ultima = max(self.ultima, nota.visto_en)
        if nota.vector is None:
            return
        if self.suma is None:
            self.suma = list(nota.vector)
        else:
            self.suma = [a + b for a, b in zip(self.suma, nota.vector)]


def _raices(notas: Sequence[NotaTema | Miembro]) -> dict[int, int]:
    """De cada nota, la nota de la que viene; una sin origen es su propia raíz.

    Una versión viene de la primera versión de su URL; una copia o parecida,
    de su original. Las que comparten raíz forman una familia.
    """
    origen = {
        n.id: n.primera_id if n.primera_id != n.id else n.original_id for n in notas
    }

    def raiz(id: int) -> int:
        while origen[id] in origen:
            id = origen[id]
        return id

    return {id: raiz(id) for id in origen}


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

    for nota in pendientes:  # en orden de captura
        historia = de_familia.get(raices[nota.id])
        if historia is not None:
            if nota.vector is not None:
                asignar(nota, historia, None)
            continue
        if nota.vector is None:
            continue
        puntaje, historia = max(
            (
                (coseno(nota.vector, h.suma), id)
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
    Con `rehacer` olvida lo asignado y lo calcula todo de nuevo.
    """
    with almacen.agrupando(rehacer) as notas:
        return _asignar(almacen, notas, umbral, timedelta(days=dias))


def _tema(id: int, notas: list[Miembro]) -> Tema:
    porid = {n.id: n for n in notas}
    # Una familia cuenta por el medio de su raíz: copiar no suma medios.
    medios = {porid[raiz].fuente for raiz in _raices(notas).values()}
    return Tema(id, notas, len(medios))


def temas(almacen: Almacen, min_medios: int = 2) -> list[Tema]:
    """Historias con `min_medios` medios independientes o más, por antigüedad."""
    grupos: dict[int, list[Miembro]] = {}
    for miembro in almacen.miembros():
        grupos.setdefault(miembro.historia, []).append(miembro)
    todos = (_tema(id, notas) for id, notas in grupos.items())
    return [t for t in todos if t.medios >= min_medios]


def tema(almacen: Almacen, id: int) -> Tema | None:
    """Una historia con su cronología; None si no existe."""
    notas = almacen.miembros(id)
    return _tema(id, notas) if notas else None

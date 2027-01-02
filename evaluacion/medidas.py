"""Medidas de un agrupamiento ({nota: historia}) contra las etiquetas."""

from itertools import combinations

from evaluacion.etiquetas import Etiquetas


def _grupos(asignada: dict[int, int]) -> dict[int, list[int]]:
    grupos: dict[int, list[int]] = {}
    for id, historia in asignada.items():
        grupos.setdefault(historia, []).append(id)
    return grupos


def _f1(p: float, r: float) -> float:
    return 2 * p * r / (p + r) if p + r else 0.0


def bcubed(
    asignada: dict[int, int], etiquetas: Etiquetas, ids: set[int]
) -> tuple[float, float, float]:
    """Precisión, exhaustividad y F1 B-cubed, mirando solo pares dentro de `ids`.

    Precisión: de las notas con las que quedó junta cada nota, qué parte es de
    su historia. Exhaustividad: de las de su historia, con cuántas quedó. Se
    promedia por nota, sin contarla a ella misma, para que una historia grande
    no pese por su número de pares ni las notas sueltas inflen el resultado.
    """
    grupos = _grupos({id: h for id, h in asignada.items() if id in ids})
    precisiones, alcances = [], []
    for grupo in grupos.values():
        for id in grupo:
            juicios = [etiquetas.misma(id, otra) for otra in grupo if otra != id]
            juicios = [j for j in juicios if j is not None]
            if juicios:
                precisiones.append(sum(juicios) / len(juicios))
            debidas = sum(1 for o in etiquetas.historia_de(id) if o in ids) - 1
            if debidas > 0:
                alcances.append(sum(juicios) / debidas)
    p = sum(precisiones) / len(precisiones) if precisiones else 0.0
    r = sum(alcances) / len(alcances) if alcances else 0.0
    return p, r, _f1(p, r)


def pares(
    asignada: dict[int, int], etiquetas: Etiquetas, ids: set[int]
) -> tuple[int, int, int]:
    """Pares bien juntados, mal juntados y que faltó juntar, dentro de `ids`."""
    bien = mal = 0
    for grupo in _grupos({i: h for i, h in asignada.items() if i in ids}).values():
        for a, b in combinations(grupo, 2):
            juicio = etiquetas.misma(a, b)
            bien += juicio is True
            mal += juicio is False
    debidos = 0
    for historia in etiquetas.historias:
        n = sum(1 for id in historia if id in ids)
        debidos += n * (n - 1) // 2
    return bien, mal, debidos - bien


def mezcladas(
    asignada: dict[int, int], etiquetas: Etiquetas, medios: dict[int, str]
) -> tuple[int, int]:
    """De las historias de 2+ medios, cuántas juntan algún par de cosas distintas.

    `medios` da el medio independiente de cada nota: el de su original.
    """
    varias = [
        g for g in _grupos(asignada).values() if len({medios[id] for id in g}) > 1
    ]
    con_mezcla = sum(
        any(etiquetas.misma(a, b) is False for a, b in combinations(g, 2))
        for g in varias
    )
    return con_mezcla, len(varias)

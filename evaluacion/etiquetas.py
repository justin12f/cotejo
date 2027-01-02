"""Etiquetas de «misma historia», solo con ids de notas.

Las puso un agente de IA, no una persona. `historias` son grupos de notas del
mismo hecho o su seguimiento directo; lo que no está en ninguna va sola. Cada
lista de `dudosos` junta notas (y la historia entera de cada una) cuya relación
es discutible: esos pares no cuentan ni a favor ni en contra.
"""

import json
import random
from collections.abc import Iterable
from pathlib import Path

RUTA = Path(__file__).with_name("etiquetas.json")


class Etiquetas:
    def __init__(self, historias: list[list[int]], dudosos: list[list[int]]):
        self.historias = historias
        self._de = {id: n for n, h in enumerate(historias) for id in h}
        if len(self._de) != sum(map(len, historias)):
            raise ValueError("una nota está en dos historias")
        self._dudas: dict[int, set[int]] = {}
        for lista in dudosos:
            todas = {otra for id in lista for otra in self.historia_de(id)}
            for id in todas:
                self._dudas.setdefault(id, set()).update(todas)

    def historia_de(self, id: int) -> list[int]:
        return self.historias[self._de[id]] if id in self._de else [id]

    def misma(self, a: int, b: int) -> bool | None:
        """Si dos notas son de la misma historia; None si es dudoso."""
        if a in self._de and self._de[a] == self._de.get(b):
            return True
        return None if b in self._dudas.get(a, ()) else False


def leer(ruta: Path = RUTA) -> tuple[Etiquetas, str]:
    """Las etiquetas y la huella de la base a la que se refieren sus ids."""
    datos = json.loads(ruta.read_text("utf-8"))
    return Etiquetas(datos["historias"], datos["dudosos"]), datos["base"]


def repartir(
    etiquetas: Etiquetas, ids: Iterable[int], semilla: int
) -> tuple[set[int], set[int]]:
    """Dos mitades, ajuste y prueba, sin partir historias.

    Las historias se sortean de dos en dos por tamaño, para que las más grandes
    no caigan juntas; las notas sueltas completan hasta igualar.
    """
    azar = random.Random(semilla)
    ids = set(ids)
    historias = [[id for id in h if id in ids] for h in etiquetas.historias]
    azar.shuffle(historias)
    historias.sort(key=len, reverse=True)
    mitades: list[set[int]] = [set(), set()]
    for i in range(0, len(historias), 2):
        lado = azar.randrange(2)
        for j, historia in enumerate(historias[i:i + 2]):
            mitades[(lado + j) % 2].update(historia)
    sueltas = sorted(ids - mitades[0] - mitades[1])
    azar.shuffle(sueltas)
    for id in sueltas:
        min(mitades, key=len).add(id)
    return mitades[0], mitades[1]

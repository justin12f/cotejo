"""La herramienta de evaluación de `evaluacion/`. Ninguna prueba usa Ollama."""

import json
import math
import random
from datetime import datetime, timedelta, timezone

import pytest

from cotejo.agrupar import agrupar, temas
from cotejo.almacen import abrir
from cotejo.modelos import Nota
from evaluacion import rendimiento
from evaluacion.agrupadores import (
    Opcion, centrar, entidades, gram, gram_entidades, mezclar, agrupar_con,
)
from evaluacion.datos import OtraBase, huella, leer_notas
from evaluacion.etiquetas import Etiquetas, leer, repartir
from evaluacion.medidas import bcubed, mezcladas, pares

AHORA = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
E = Etiquetas([[1, 2, 3], [4, 5]], [[1, 6, 7], [4, 8]])


# --- etiquetas


def test_relacion_entre_dos_notas():
    assert E.misma(1, 3) is True
    assert E.misma(1, 4) is False
    assert E.misma(9, 10) is False


def test_una_dudosa_lo_es_con_toda_la_historia_y_con_las_otras_dudosas():
    assert E.misma(6, 1) is None
    assert E.misma(3, 6) is None
    assert E.misma(6, 7) is None
    assert E.misma(8, 5) is None
    assert E.misma(6, 4) is False


def test_dentro_de_una_historia_no_hay_duda():
    assert Etiquetas([[1, 2]], [[1, 2, 3]]).misma(1, 2) is True


def test_una_nota_no_puede_estar_en_dos_historias():
    with pytest.raises(ValueError):
        Etiquetas([[1, 2], [2, 3]], [])


def test_el_archivo_de_etiquetas_solo_lleva_ids():
    datos = json.loads(leer.__globals__["RUTA"].read_text("utf-8"))
    assert set(datos) == {"base", "historias", "dudosos"}
    for grupo in datos["historias"] + datos["dudosos"]:
        assert all(type(id) is int for id in grupo)
    etiquetas, base = leer()
    assert len(base) == 64
    assert etiquetas.misma(36, 87) is True


def test_reparto_no_parte_historias_y_es_repetible():
    ids = range(1, 41)
    ajuste, prueba = repartir(E, ids, 3)
    assert ajuste | prueba == set(ids) and not ajuste & prueba
    for historia in ([1, 2, 3], [4, 5]):
        assert set(historia) <= ajuste or set(historia) <= prueba
    assert abs(len(ajuste) - len(prueba)) <= 3
    assert repartir(E, ids, 3) == (ajuste, prueba)
    assert any(repartir(E, ids, s) != (ajuste, prueba) for s in range(5))


def test_las_dos_historias_mas_grandes_quedan_en_mitades_distintas():
    for semilla in range(10):
        ajuste, _ = repartir(E, range(1, 11), semilla)
        assert (1 in ajuste) != (4 in ajuste)


# --- medidas


def test_bcubed_perfecto():
    asignada = {1: 1, 2: 1, 3: 1, 4: 4, 5: 4, 9: 9}
    assert bcubed(asignada, E, asignada) == (1.0, 1.0, 1.0)


def test_bcubed_a_mano():
    # 1 y 2 juntas con 4; 3 y 5 solas.
    p, r, f = bcubed({1: 1, 2: 1, 4: 1, 3: 3, 5: 5}, E, {1, 2, 3, 4, 5})
    assert p == pytest.approx((1 / 2 + 1 / 2 + 0) / 3)
    assert r == pytest.approx((1 / 2 + 1 / 2 + 0 + 0 + 0) / 5)
    assert f == pytest.approx(2 * p * r / (p + r))


def test_bcubed_no_cuenta_dudosas_ni_notas_de_fuera():
    asignada = {1: 1, 2: 1, 3: 1, 6: 1, 4: 1, 5: 5}
    assert bcubed(asignada, E, {1, 2, 3, 6}) == (1.0, 1.0, 1.0)


def test_bcubed_sin_juntar_nada():
    assert bcubed({1: 1, 2: 2}, E, {1, 2}) == (0.0, 0.0, 0.0)


def test_pares():
    # Juntos: 1-2 (sí), 1-4 y 2-4 (no). Falta 1-3, 2-3, 4-5.
    assert pares({1: 1, 2: 1, 4: 1, 3: 3, 5: 5}, E, {1, 2, 3, 4, 5}) == (1, 2, 3)


def test_mezcladas_solo_mira_historias_de_varios_medios():
    notas = {1: "A", 2: "B", 4: "A", 5: "A", 9: "A", 6: "C", 7: "D"}
    asignada = {1: 1, 2: 1, 9: 1, 4: 4, 5: 4, 6: 6, 7: 6}
    assert mezcladas(asignada, E, notas) == (1, 2)


# --- agrupadores


def angulo(grados):
    return [math.cos(math.radians(grados)), math.sin(math.radians(grados))]


def test_gram_centrar_y_mezclar():
    g = gram([[3.0, 0.0], [0.0, 2.0]])
    assert g == [[1.0, 0.0], [0.0, 1.0]]
    c = centrar(gram([angulo(0), angulo(10), angulo(20)]))
    assert c[0][0] == pytest.approx(1)
    assert c[0][2] == pytest.approx(-1, abs=0.01)
    assert mezclar([(0.75, [[1, 0], [0, 1]]), (0.25, [[1, 1], [1, 1]])]) == [
        [1, 0.25], [0.25, 1]
    ]


def test_entidades():
    texto = "Ayer habló Claudia Sheinbaum en La Habana. El INE respondió. Luego Trump."
    assert entidades(texto) == {"claudia", "sheinbaum", "habana", "ine", "trump"}


def test_gram_de_entidades_pesa_mas_las_raras():
    g = gram_entidades([{"méxico", "rollo"}, {"méxico", "rollo"}, {"méxico", "ine"},
                        {"méxico"}, set()])
    assert g[0][1] == pytest.approx(1)
    assert 0 <= g[0][2] < 0.2
    assert g[4][4] == 1 and g[4][0] == 0


def notas_de(n, dias=None, raiz=None):
    from evaluacion.datos import NotaEval
    return [
        NotaEval(i, (raiz or {}).get(i, i), f"M{i}",
                 AHORA + timedelta(days=dias[i]) if dias else None, "", "")
        for i in range(n)
    ]


def test_reglas_de_enlace():
    # 0 y 40 se juntan; 75 dista 35 de la última, 55 del centroide, 75 de la primera.
    g = gram([angulo(0), angulo(40), angulo(75)])
    notas = notas_de(3)
    con = lambda regla: agrupar_con(notas, g, Opcion(regla, 0.56))
    assert con("centroide") == {0: 0, 1: 0, 2: 0}
    assert con("media") == {0: 0, 1: 0, 2: 2}
    assert con("completo") == {0: 0, 1: 0, 2: 2}


def test_ventana_por_fecha_declarada():
    g = gram([angulo(0)] * 3)
    notas = notas_de(3, dias=[0, 2, 9])
    assert agrupar_con(notas, g, Opcion("centroide", 0.7, 3)) == {0: 0, 1: 0, 2: 2}
    # Sin fecha declarada no se descarta.
    notas[2].declarada = None
    assert agrupar_con(notas, g, Opcion("centroide", 0.7, 3)) == {0: 0, 1: 0, 2: 0}


def test_filtro_de_entidades():
    g = gram([angulo(0)] * 2)
    nada = [[1.0, 0.0], [0.0, 1.0]]
    opcion = Opcion("centroide", 0.7, None, 0.1)
    assert agrupar_con(notas_de(2), g, opcion, nada) == {0: 0, 1: 1}
    assert agrupar_con(notas_de(2), g, opcion, g) == {0: 0, 1: 0}


def test_las_copias_siguen_a_su_original():
    g = gram([angulo(0), angulo(90)])
    assert agrupar_con(notas_de(2, raiz={1: 0}), g, Opcion("centroide", 0.7)) == {
        0: 0, 1: 0
    }


def _base(ruta, n=60):
    azar = random.Random(5)
    almacen = abrir(str(ruta))
    for i in range(n):
        id = almacen.guardar(Nota(
            url=f"https://ejemplo.mx/{i}", fuente=f"Medio {i % 5}", titulo=f"Título {i}",
            texto=f"Texto {i}", autor=None, fecha_declarada=None,
            visto_en=AHORA + timedelta(minutes=i), hash=f"h{i}",
        ))
        # De norma 1, como los de Ollama.
        vector = [azar.gauss(0.4, 1) for _ in range(6)]
        norma = math.hypot(*vector)
        almacen.guardar_vector(id, [x / norma for x in vector])
        if i % 11 == 10:
            almacen.enlazar(id, id - 4, "parecida", 0.95)
    return almacen


def test_el_centroide_da_lo_mismo_que_cotejo_agrupar(tmp_path):
    almacen = _base(tmp_path / "a.db")
    agrupar(almacen, 0.70)
    real = {n.id: t.id for t in temas(almacen, 1) for n in t.notas}
    almacen.cerrar()
    notas, vectores = leer_notas(tmp_path / "a.db")
    assert agrupar_con(notas, gram(vectores), Opcion("centroide", 0.70)) == real
    assert len(set(real.values())) not in (1, len(real))


# --- datos


def test_leer_notas_no_escribe_y_comprueba_la_base(tmp_path):
    _base(tmp_path / "a.db", 12).cerrar()
    antes = (tmp_path / "a.db").read_bytes()
    notas, _ = leer_notas(tmp_path / "a.db", huella(tmp_path / "a.db"))
    assert len(notas) == 12 and notas[10].raiz == 7
    with pytest.raises(OtraBase):
        leer_notas(tmp_path / "a.db", "0" * 64)
    assert (tmp_path / "a.db").read_bytes() == antes


# --- rendimiento


def test_rendimiento_sintetico(tmp_path):
    filas = rendimiento.medir([30], tmp_path, por_dia=10, nuevas=5, dimension=8)
    (fila,) = filas
    assert fila["notas"] == 30
    assert {"agrupar_todo", "agrupar_nuevas", "sellar_todo", "sellar_nuevas",
            "verificar"} <= set(fila)
    assert all(v >= 0 for v in fila.values())
    assert list(tmp_path.iterdir()) == []


# --- comparar


def test_la_cache_de_vectores_no_guarda_texto_ni_repite(tmp_path):
    from evaluacion.datos import vectores_con_cache
    pedidos = []

    def embeber(texto):
        pedidos.append(texto)
        return [float(len(texto))]

    cache = tmp_path / "c.json"
    assert vectores_con_cache(["hola", "adiós"], embeber, cache) == [[4.0], [5.0]]
    assert vectores_con_cache(["adiós"], embeber, cache) == [[5.0]]
    assert pedidos == ["hola", "adiós"]
    assert "hola" not in cache.read_text("utf-8")
    with pytest.raises(RuntimeError):
        vectores_con_cache(["otro"], lambda t: None, cache)


def _resultado(umbral, ajuste, prueba, precision=0.8, mezcla=(3, 10)):
    from evaluacion.comparar import Resultado
    return Resultado(
        "cuerpo", Opcion("centroide", umbral), ajuste, prueba,
        (precision, 0.5, prueba[0]), mezcla, 0,
    )


def test_elegir_solo_mira_el_ajuste():
    from evaluacion.comparar import elegir
    a = _resultado(0.7, [0.6, 0.9], [0.9, 0.1])
    b = _resultado(0.8, [0.7, 0.2], [0.1, 0.9])
    assert elegir([a, b], 0) is b
    assert elegir([a, b], 1) is a
    assert elegir([a, _resultado(0.9, [0.6, 0], [1, 1])], 0) is a  # empate


def test_criterio_de_cambio():
    from evaluacion.comparar import conviene
    actual = _resultado(0.7, [0.5], [0.60])
    mejor = _resultado(0.8, [0.9], [0.70], mezcla=(2, 10))
    siempre, a_veces = [0.1] * 20, [0.1] * 18 + [-0.1] * 2
    assert conviene(actual, mejor, siempre)
    assert not conviene(actual, mejor, a_veces)
    assert not conviene(actual, _resultado(0.8, [0.9], [0.64], mezcla=(2, 10)), siempre)
    assert not conviene(
        actual, _resultado(0.8, [0.9], [0.70], 0.7, mezcla=(2, 10)), siempre)
    assert not conviene(actual, _resultado(0.8, [0.9], [0.70]), siempre)


def test_comparar_de_principio_a_fin(tmp_path, capsys):
    from evaluacion import comparar
    _base(tmp_path / "a.db").cerrar()
    etiquetas = Etiquetas([[1, 2, 3], [4, 5], [6, 7]], [[8, 9]])
    notas, vectores = leer_notas(tmp_path / "a.db")
    matrices = {"cuerpo": gram(vectores), "entidades": gram(vectores)}
    actual, resultados = comparar.evaluar(notas, matrices, etiquetas, 3, procesos=1)
    assert actual.opcion == Opcion("centroide", 0.70)
    assert len(actual.ajuste) == len(actual.prueba) == 3
    comparar.informe(actual, resultados)
    assert "Criterio" in capsys.readouterr().out


def test_sensibilidad_quita_grandes_y_cuenta_dudosas():
    from evaluacion.comparar import sensibilidad
    etiquetas = Etiquetas([[1, 2, 3], [4, 5]], [[4, 9]])
    asignada = {1: 1, 2: 2, 3: 3, 4: 4, 5: 4, 9: 4}
    todo, sin_grandes, dudas_no = sensibilidad(asignada, etiquetas, grandes=1)
    assert todo == bcubed(asignada, etiquetas, set(asignada))
    assert sin_grandes == (1.0, 1.0, 1.0)
    assert dudas_no[0] == pytest.approx((1 / 2 + 1 / 2 + 0) / 3)

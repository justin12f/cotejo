import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest

from cotejo.agrupar import UMBRAL_TEMA, agrupar, completar_vectores, tema, temas
from cotejo.almacen import abrir
from cotejo.almacen.base import SinVectores
from cotejo.modelos import Nota

AHORA = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def angulo(grados):
    """Vector unitario: el coseno entre dos es el de la diferencia de ángulos."""
    return [math.cos(math.radians(grados)), math.sin(math.radians(grados))]


def guardar(almacen, ruta, vector=None, *, fuente=None, dias=0, original=None,
            tipo="copia", version=""):
    """Guarda una nota de mentira; `version` cambia el hash de la misma URL."""
    id = almacen.guardar(Nota(
        url=f"https://ejemplo.mx/{ruta}",
        fuente=fuente or f"Medio {ruta}",
        titulo=f"Título {ruta}{version}",
        texto=f"Texto {ruta}{version}",
        autor=None,
        fecha_declarada=None,
        visto_en=AHORA + timedelta(days=dias),
        hash=f"{ruta}{version}",
    ))
    if vector is not None:
        almacen.guardar_vector(id, vector)
    if original is not None:
        almacen.enlazar(id, original, tipo, 1.0)
    return id


def historias(almacen):
    """{historia: {ids}} de todo lo agrupado."""
    return {t.id: {n.id for n in t.notas} for t in temas(almacen, min_medios=1)}


def test_el_umbral_por_omision():
    assert UMBRAL_TEMA == 0.70


def test_misma_historia_e_historia_nueva(almacen):
    a = guardar(almacen, "a", angulo(0))
    b = guardar(almacen, "b", angulo(20))
    c = guardar(almacen, "c", angulo(90))

    assert agrupar(almacen, 0.70) == 3
    assert historias(almacen) == {a: {a, b}, c: {c}}


def test_el_umbral_cuenta_como_dentro(almacen):
    a = guardar(almacen, "a", [1.0, 0.0])
    b = guardar(almacen, "b", [1.0, 0.0])

    agrupar(almacen, 1.0)

    assert historias(almacen) == {a: {a, b}}


def test_va_a_la_historia_mas_cercana(almacen):
    a = guardar(almacen, "a", angulo(0))
    b = guardar(almacen, "b", angulo(60))
    c = guardar(almacen, "c", angulo(40))

    agrupar(almacen, 0.70)

    assert historias(almacen) == {a: {a}, b: {b, c}}


@pytest.mark.parametrize("en_dos_veces", [False, True])
def test_compara_con_el_centroide(almacen, en_dos_veces):
    a = guardar(almacen, "a", angulo(0))
    b = guardar(almacen, "b", angulo(44))
    if en_dos_veces:
        agrupar(almacen, 0.70)
    # A 60° de la primera (0.50) y a 38° del centroide (0.79).
    c = guardar(almacen, "c", angulo(60))

    agrupar(almacen, 0.70)

    assert historias(almacen) == {a: {a, b, c}}
    puntajes = {n.id: n.puntaje for n in tema(almacen, a).notas}
    assert puntajes[a] is None  # abrió la historia: no se comparó con nada
    assert puntajes[c] == pytest.approx(math.cos(math.radians(38)), abs=1e-6)


def test_ventana_vencida(almacen):
    a = guardar(almacen, "a", angulo(0))
    b = guardar(almacen, "b", angulo(0), dias=7)  # justo en el límite
    c = guardar(almacen, "c", angulo(0), dias=13)  # 6 días después de b
    d = guardar(almacen, "d", angulo(0), dias=21)  # 8 después de c

    agrupar(almacen, 0.70)

    assert historias(almacen) == {a: {a, b, c}, d: {d}}


def test_la_ventana_se_puede_cambiar(almacen):
    a = guardar(almacen, "a", angulo(0))
    b = guardar(almacen, "b", angulo(0), dias=2)

    agrupar(almacen, 0.70, dias=1)

    assert historias(almacen) == {a: {a}, b: {b}}


def test_una_nota_con_vector_tardio_no_entra_en_una_historia_lejana(almacen):
    a = guardar(almacen, "a")  # sin vector todavía
    b = guardar(almacen, "b", angulo(0), dias=30)
    agrupar(almacen, 0.70)
    almacen.guardar_vector(a, angulo(0))

    agrupar(almacen, 0.70)

    assert historias(almacen) == {a: {a}, b: {b}}


def test_version_y_copia_siguen_a_su_original(almacen):
    a = guardar(almacen, "a", angulo(0))
    otra = guardar(almacen, "otra", angulo(90))
    version = guardar(almacen, "a", angulo(90), version="2")
    copia = guardar(almacen, "b", angulo(90), original=a)
    parecida = guardar(almacen, "c", angulo(90), original=copia, tipo="parecida")

    agrupar(almacen, 0.70)

    assert historias(almacen) == {a: {a, version, copia, parecida}, otra: {otra}}


def test_version_y_copia_posteriores_siguen_a_lo_ya_agrupado(almacen):
    a = guardar(almacen, "a", angulo(0))
    agrupar(almacen, 0.70)
    version = guardar(almacen, "a", angulo(90), version="2", dias=20)
    copia = guardar(almacen, "b", original=version, dias=20)  # sin vector

    assert agrupar(almacen, 0.70) == 2
    assert historias(almacen) == {a: {a, version, copia}}


def test_sin_vector_espera_a_tenerlo(almacen):
    a = guardar(almacen, "a")

    assert agrupar(almacen, 0.70) == 0
    assert temas(almacen, min_medios=1) == []
    assert tema(almacen, a) is None

    almacen.guardar_vector(a, angulo(0))
    assert agrupar(almacen, 0.70) == 1
    assert historias(almacen) == {a: {a}}


def test_si_el_original_no_tiene_vector_la_familia_va_junta(almacen):
    a = guardar(almacen, "a")
    copia = guardar(almacen, "b", angulo(0), original=a)
    version = guardar(almacen, "a", angulo(90), version="2")

    assert agrupar(almacen, 0.70) == 3
    assert historias(almacen) == {copia: {a, copia, version}}


def test_ignora_los_vectores_de_otro_modelo(destino):
    ajeno = abrir(destino, modelo="otro")
    guardar(ajeno, "a", angulo(0))
    ajeno.cerrar()
    almacen = abrir(destino, modelo="bge-m3")
    b = guardar(almacen, "b", angulo(0))

    assert agrupar(almacen, 0.70) == 1
    assert historias(almacen) == {b: {b}}
    almacen.cerrar()


def test_idempotente(almacen):
    guardar(almacen, "a", angulo(0))
    guardar(almacen, "b", angulo(10))
    agrupar(almacen, 0.70)
    antes = temas(almacen, min_medios=1)

    assert agrupar(almacen, 0.70) == 0
    assert temas(almacen, min_medios=1) == antes  # ni la fecha cambia


def test_rehacer(almacen):
    a = guardar(almacen, "a", angulo(0))
    b = guardar(almacen, "b", angulo(20))
    agrupar(almacen, 0.70)
    assert agrupar(almacen, 0.99) == 0  # lo asignado no se mueve solo

    assert agrupar(almacen, 0.99, rehacer=True) == 2
    assert historias(almacen) == {a: {a}, b: {b}}


def test_rehacer_sin_vectores_del_modelo_no_borra_nada(destino):
    almacen = abrir(destino, modelo="bge-m3")
    a = guardar(almacen, "a", angulo(0))
    b = guardar(almacen, "b", angulo(20))
    agrupar(almacen, 0.70)
    antes = temas(almacen, min_medios=1)
    almacen.cerrar()

    otro = abrir(destino, modelo="otro")
    with pytest.raises(SinVectores):
        agrupar(otro, 0.70, rehacer=True)
    assert temas(otro, min_medios=1) == antes

    # Con uno basta para rehacer; el almacén sigue sirviendo tras el error.
    otro.guardar_vector(b, angulo(0))
    assert agrupar(otro, 0.70, rehacer=True) == 1
    assert historias(otro) == {b: {b}}
    assert tema(otro, a) is None
    otro.cerrar()


def test_completar_calcula_solo_los_vectores_que_faltan(almacen):
    a = guardar(almacen, "a", angulo(0))
    b = guardar(almacen, "b")
    c = guardar(almacen, "c")
    textos = []

    def embeber(texto):
        textos.append(texto)
        return angulo(10)

    assert completar_vectores(almacen, embeber) == 0
    assert textos == ["Texto c", "Texto b"]  # las más nuevas, primero
    assert agrupar(almacen, 0.70) == 3
    assert historias(almacen) == {a: {a, b, c}}


def test_completar_recalcula_los_de_otro_modelo(destino):
    ajeno = abrir(destino, modelo="otro")
    a = guardar(ajeno, "a", angulo(0))
    ajeno.cerrar()
    almacen = abrir(destino, modelo="bge-m3")

    assert almacen.sin_vector() == [a]
    assert completar_vectores(almacen, lambda texto: angulo(0)) == 0
    assert almacen.sin_vector() == []
    almacen.cerrar()


def test_completar_se_detiene_tras_tres_fallos_seguidos(almacen):
    ids = [guardar(almacen, f"n{i}") for i in range(7)]
    respuestas = [None, None, angulo(0), None, None, None]

    assert completar_vectores(almacen, lambda texto: respuestas.pop(0)) == 6
    assert respuestas == []
    assert almacen.sin_vector() == [i for i in reversed(ids) if i != ids[4]]


def test_queda_la_fecha_de_asignacion(almacen):
    a = guardar(almacen, "a", angulo(0))
    antes = datetime.now(timezone.utc)

    agrupar(almacen, 0.70)

    [miembro] = tema(almacen, a).notas
    assert antes <= miembro.asignada_en <= datetime.now(timezone.utc)
    assert miembro.asignada_en.utcoffset() == timedelta(0)


def test_medios_independientes(almacen):
    a = guardar(almacen, "a", angulo(0), fuente="Uno")
    guardar(almacen, "b", angulo(0), fuente="Dos", original=a)
    guardar(almacen, "c", angulo(0), fuente="Tres", original=a, tipo="parecida")
    guardar(almacen, "d", angulo(0), fuente="Uno")  # el mismo medio, otra nota
    guardar(almacen, "a", angulo(0), fuente="Uno", version="2")
    agrupar(almacen, 0.70)

    assert tema(almacen, a).medios == 1
    assert temas(almacen) == []  # por omisión, dos o más

    guardar(almacen, "e", angulo(0), fuente="Dos")  # ahora Dos publica lo suyo
    agrupar(almacen, 0.70)

    assert tema(almacen, a).medios == 2
    assert [t.id for t in temas(almacen)] == [a]
    assert temas(almacen, min_medios=3) == []


def test_cronologia_y_orden_de_los_temas(almacen):
    tarde = guardar(almacen, "z", angulo(90), dias=2)
    b = guardar(almacen, "b", angulo(0), dias=1)
    a = guardar(almacen, "a", angulo(0))
    agrupar(almacen, 0.70)

    assert [t.id for t in temas(almacen, min_medios=1)] == [a, tarde]
    assert [n.id for n in tema(almacen, a).notas] == [a, b]


def test_una_base_de_la_capa_1_sigue_abriendo(destino):
    almacen = abrir(destino)
    a = guardar(almacen, "a", angulo(0))
    almacen._db.execute("DROP TABLE temas")
    almacen._db.commit()
    almacen.cerrar()

    almacen = abrir(destino)
    assert agrupar(almacen, 0.70) == 1
    assert historias(almacen) == {a: {a}}
    almacen.cerrar()


def test_dos_a_la_vez_no_se_pisan(destino):
    almacen = abrir(destino)
    ids = {guardar(almacen, str(i), angulo(0)) for i in range(20)}
    hilos = 4
    salida = Barrier(hilos, timeout=30)

    def correr(_):
        otro = abrir(destino)
        try:
            salida.wait()
            return agrupar(otro, 0.70)
        finally:
            otro.cerrar()

    with ThreadPoolExecutor(hilos) as grupo:
        cuentas = list(grupo.map(correr, range(hilos)))

    assert sum(cuentas) == 20
    assert historias(almacen) == {min(ids): ids}
    almacen.cerrar()


def test_si_falla_a_medias_no_queda_nada_a_medias(almacen, monkeypatch):
    a = guardar(almacen, "a", angulo(0))
    b = guardar(almacen, "b", angulo(90))
    agrupar(almacen, 0.70)

    def fallar(*args):
        raise RuntimeError("fallo")

    monkeypatch.setattr(almacen, "asignar_tema", fallar)
    with pytest.raises(RuntimeError):
        agrupar(almacen, 0.70, rehacer=True)

    assert historias(almacen) == {a: {a}, b: {b}}


@pytest.mark.parametrize("ciclo", ["consigo_misma", "entre_dos"])
def test_un_enlace_circular_no_cuelga(almacen, ciclo):
    a = guardar(almacen, "a", angulo(0))
    b = guardar(almacen, "b", angulo(0))
    if ciclo == "consigo_misma":
        almacen.enlazar(a, a, "parecida", 1.0)
    else:
        almacen.enlazar(a, b, "copia", 1.0)
        almacen.enlazar(b, a, "copia", 1.0)

    assert agrupar(almacen, 0.70) == 2
    assert historias(almacen) == {a: {a, b}}


def espiar_vectores(almacen, monkeypatch):
    """Anota de qué notas se pide el vector."""
    pedidos = []
    leer = almacen.vectores_de

    def espia(ids):
        pedidos.append(set(ids))
        return leer(ids)

    monkeypatch.setattr(almacen, "vectores_de", espia)
    return pedidos


def test_sin_nada_pendiente_no_lee_vectores(almacen, monkeypatch):
    a = guardar(almacen, "a", angulo(0))
    guardar(almacen, "sin-vector")
    agrupar(almacen, 0.70)
    pedidos = espiar_vectores(almacen, monkeypatch)

    assert agrupar(almacen, 0.70) == 0
    assert pedidos == []

    # Una seguidora entra por su enlace: no hay nada que comparar.
    guardar(almacen, "copia", angulo(0), original=a)
    assert agrupar(almacen, 0.70) == 1
    assert pedidos == []


def test_solo_lee_los_vectores_a_su_alcance(almacen, monkeypatch):
    guardar(almacen, "vieja", angulo(0))
    cercana = guardar(almacen, "cercana", angulo(90), dias=25)
    agrupar(almacen, 0.70)
    pedidos = espiar_vectores(almacen, monkeypatch)
    nueva = guardar(almacen, "nueva", angulo(90), dias=30)

    assert agrupar(almacen, 0.70) == 1
    assert pedidos == [{cercana, nueva}]
    assert {n.id for n in tema(almacen, cercana).notas} == {cercana, nueva}


def test_una_historia_vieja_revivida_por_una_version_se_compara(almacen):
    a = guardar(almacen, "a", angulo(0))
    agrupar(almacen, 0.70)
    version = guardar(almacen, "a", angulo(0), version="2", dias=30)
    nueva = guardar(almacen, "b", angulo(10), dias=31)

    assert agrupar(almacen, 0.70) == 2
    assert historias(almacen) == {a: {a, version, nueva}}

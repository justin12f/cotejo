from datetime import datetime, timedelta, timezone

from cotejo.deduplicar import clasificar
from cotejo.modelos import Nota

# vectores_recientes mide desde el reloj real.
AHORA = datetime.now(timezone.utc)
A = "https://ejemplo.mx/a"
B = "https://otro.mx/b"


def nota(url=A, hash="h1", texto="Texto", **cambios):
    datos = dict(
        url=url,
        fuente="Medio de prueba",
        titulo="Título",
        texto=texto,
        autor=None,
        fecha_declarada=None,
        visto_en=AHORA,
        hash=hash,
    )
    datos.update(cambios)
    return Nota(**datos)


def vector(v):
    return lambda texto: v


def no_debe_llamarse(texto):
    raise AssertionError("no hacía falta el vector")


def guardar(almacen, n, v=(1.0, 0.0)):
    id = almacen.guardar(n)
    almacen.guardar_vector(id, list(v))
    return id


def test_nueva(almacen):
    guardar(almacen, nota())

    resultado = clasificar(nota(B, "h2"), almacen, vector([0.0, 1.0]))

    assert resultado == ("nueva", None, 0.0)


def test_igual_a_la_ultima_version(almacen):
    guardar(almacen, nota())
    ultima = guardar(almacen, nota(hash="h2"))

    assert clasificar(nota(hash="h2"), almacen, no_debe_llamarse) == ("igual", ultima, 1.0)


def test_version_de_la_misma_url(almacen):
    guardar(almacen, nota())
    ultima = guardar(almacen, nota(hash="h2"))

    resultado = clasificar(nota(hash="h3"), almacen, vector([1.0, 0.0]))

    assert resultado == ("version", ultima, 0.0)
    assert len(almacen.versiones(A)) == 2  # clasificar no guarda


def test_volver_a_un_texto_anterior_es_version(almacen):
    guardar(almacen, nota())
    ultima = guardar(almacen, nota(hash="h2"))
    guardar(almacen, nota(B))  # otra URL con el hash viejo no la vuelve copia

    assert clasificar(nota(), almacen, vector([1.0, 0.0])) == ("version", ultima, 0.0)


def test_copia_apunta_a_la_primera_vista(almacen):
    primera = guardar(almacen, nota(visto_en=AHORA - timedelta(days=30)))
    guardar(almacen, nota(B))

    resultado = clasificar(nota("https://tercero.mx/c"), almacen, no_debe_llamarse)

    assert resultado == ("copia", primera, 1.0)


def test_parecida_elige_la_mejor(almacen):
    guardar(almacen, nota(), (0.95, 0.312))
    mejor = guardar(almacen, nota("https://ejemplo.mx/c", "h3"), (0.99, 0.141))

    etiqueta, id, puntaje = clasificar(nota(B, "h2"), almacen, vector([1.0, 0.0]))

    assert (etiqueta, id) == ("parecida", mejor)
    assert 0.98 < puntaje < 1.0


def test_por_debajo_del_umbral_es_nueva(almacen):
    guardar(almacen, nota(), (0.91, 0.4146))

    assert clasificar(nota(B, "h2"), almacen, vector([1.0, 0.0])) == ("nueva", None, 0.0)


def test_solo_compara_con_los_ultimos_7_dias(almacen):
    guardar(almacen, nota(visto_en=AHORA - timedelta(days=8)))

    assert clasificar(nota(B, "h2"), almacen, vector([1.0, 0.0])) == ("nueva", None, 0.0)


def test_ignora_vectores_de_otro_tamano_o_nulos(almacen):
    guardar(almacen, nota(), (1.0, 0.0, 0.0))
    guardar(almacen, nota("https://ejemplo.mx/c", "h3"), (0.0, 0.0))

    assert clasificar(nota(B, "h2"), almacen, vector([1.0, 0.0])) == ("nueva", None, 0.0)


def test_sin_ollama_es_nueva_y_queda_pendiente(almacen):
    guardar(almacen, nota())
    entrante = nota(B, "h2")

    assert clasificar(entrante, almacen, vector(None)) == ("nueva", None, 0.0)

    id = almacen.guardar(entrante)
    assert id not in [i for i, _ in almacen.vectores_recientes(7)]

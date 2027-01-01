import io
import json
from urllib.error import URLError

import pytest

from cotejo import embeddings


def responder(monkeypatch, cuerpo):
    """Sustituye la llamada HTTP; devuelve las peticiones hechas."""
    peticiones = []

    def abrir(peticion, timeout):
        peticiones.append(peticion)
        if isinstance(cuerpo, Exception):
            raise cuerpo
        return io.BytesIO(cuerpo)

    monkeypatch.setattr(embeddings, "_abrir", abrir)
    return peticiones


def test_pide_el_vector_a_ollama_local(monkeypatch):
    monkeypatch.delenv("COTEJO_MODELO", raising=False)
    peticiones = responder(monkeypatch, b'{"embeddings": [[0.5, -1]]}')

    assert embeddings.embeber("hola") == [0.5, -1.0]
    assert peticiones[0].full_url == "http://127.0.0.1:11434/api/embed"
    assert json.loads(peticiones[0].data) == {"model": "bge-m3", "input": "hola"}


def test_modelo_configurable_y_texto_truncado(monkeypatch):
    monkeypatch.setenv("COTEJO_MODELO", "otro")
    peticiones = responder(monkeypatch, b'{"embeddings": [[1.0]]}')

    embeddings.embeber("a" * 9000)

    assert json.loads(peticiones[0].data) == {"model": "otro", "input": "a" * 8000}


@pytest.mark.parametrize(
    "cuerpo",
    [
        URLError("apagado"),
        TimeoutError(),
        b"no es json",
        b"[]",
        b'{"error": "model not found"}',
        b'{"embeddings": []}',
        b'{"embeddings": [[]]}',
        b'{"embeddings": [["x"]]}',
        b'{"embeddings": [[NaN]]}',
    ],
)
def test_cualquier_fallo_devuelve_none(monkeypatch, cuerpo):
    responder(monkeypatch, cuerpo)

    assert embeddings.embeber("hola") is None


def test_recordar_no_calcula_dos_veces_el_mismo_texto():
    llamadas = []

    def falso(texto):
        llamadas.append(texto)
        return [float(len(texto))]

    memo = embeddings.recordar(falso)

    assert [memo("ab"), memo("ab"), memo("abc")] == [[2.0], [2.0], [3.0]]
    assert llamadas == ["ab", "abc"]

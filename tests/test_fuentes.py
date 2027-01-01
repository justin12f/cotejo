from datetime import datetime, timezone
from pathlib import Path

from cotejo.fuentes import leer_fuentes
from cotejo.modelos import Fuente, Nota

RAIZ = Path(__file__).resolve().parent.parent


def test_fuentes_toml_tiene_15_fuentes_https():
    fuentes = leer_fuentes(RAIZ / "fuentes.toml")

    assert len(fuentes) == 15
    assert all(isinstance(f, Fuente) for f in fuentes)
    assert all(f.rss.startswith("https://") for f in fuentes)
    assert len({f.nombre for f in fuentes}) == 15


def test_descargador_por_omision_y_explicito(tmp_path):
    ruta = tmp_path / "fuentes.toml"
    ruta.write_text(
        '[[fuente]]\nnombre = "A"\nrss = "https://a.example/feed"\n'
        '[[fuente]]\nnombre = "B"\nrss = "https://b.example/feed"\n'
        'descargador = "otro"\n',
        encoding="utf-8",
    )

    assert leer_fuentes(ruta) == [
        Fuente("A", "https://a.example/feed", "obscura"),
        Fuente("B", "https://b.example/feed", "otro"),
    ]


def test_nota_acepta_autor_y_fecha_vacios():
    nota = Nota(
        url="https://a.example/nota",
        fuente="A",
        titulo="Título",
        texto="Texto",
        autor=None,
        fecha_declarada=None,
        visto_en=datetime.now(timezone.utc),
        hash="abc",
    )

    assert nota.autor is None
    assert nota.fecha_declarada is None

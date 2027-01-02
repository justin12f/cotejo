"""Lo que la web deja ver de un texto."""

import time

import pytest

from cotejo.web.textos import cambios, extracto, legible

LARGO = " ".join(f"palabra{i}" for i in range(400))


def visible(c, lado):
    """Todo lo que se enseña de la versión de antes o de la de ahora."""
    return "".join(f.previo + getattr(f, lado) + f.luego for f in c.fragmentos)


def test_legible_quita_lo_invisible():
    assert legible("a\x1b[31m\n\n  b\u202e\x00 \udc80c") == "a[31m b c"


def test_extracto_corta_en_palabra_y_no_pasa_de_300():
    corto = extracto(LARGO)

    assert len(corto) <= 300
    assert corto.endswith("…")
    assert LARGO.startswith(corto[:-1]) and LARGO[len(corto) - 1] == " "


@pytest.mark.parametrize("texto", [
    "", "a", "dos palabras", "x" * 50, "x" * 5000, LARGO[:250],
    "Poco texto." + "\n" * 5000,
])
def test_extracto_nunca_es_el_texto_completo(texto):
    corto = extracto(texto)

    assert len(corto) <= 300
    assert len(corto.rstrip("…")) <= len(legible(texto)) / 2


@pytest.mark.parametrize("texto", [
    "a\n" * 5000, " " * 50_000 + LARGO, "\u202e" * 50_000 + LARGO, LARGO, "x" * 1001,
    "ñ " * 299, "ab" * 300, "ab" * 299,
])
def test_extracto_no_depende_de_cuanto_se_lee(texto):
    from cotejo.extracto import _recortar

    entero = legible(texto)
    assert extracto(texto) == _recortar(entero, min(300, len(entero) // 2))


def test_cambios_muestra_lo_cambiado_con_contexto():
    c = cambios(f"{LARGO} desvió 3 millones de pesos {LARGO}",
                f"{LARGO} desvió 5 millones de pesos {LARGO}")

    (f,) = c.fragmentos
    assert (f.quitado, f.agregado) == ("3", "5")
    assert f.previo.endswith("desvió") and f.luego.startswith("millones de pesos")
    assert (c.quitadas, c.agregadas, c.omitidos) == (1, 1, 0)


def test_cambios_cercanos_van_juntos():
    c = cambios(f"{LARGO} uno de dos {LARGO}", f"{LARGO} tres de cuatro {LARGO}")

    (f,) = c.fragmentos
    assert (f.quitado, f.agregado) == ("uno de dos", "tres de cuatro")


def test_cambios_lejanos_van_aparte_y_en_orden():
    c = cambios(f"uno {LARGO} dos", f"{LARGO} tres")

    assert [(f.quitado, f.agregado) for f in c.fragmentos] == [("uno", ""), ("dos", "tres")]


def test_sin_cambios_de_palabras():
    c = cambios("a  b\nc", "a b c")

    assert (c.fragmentos, c.quitadas, c.agregadas, c.omitidos) == ([], 0, 0, 0)


@pytest.mark.parametrize("antes, ahora", [
    (LARGO, LARGO.replace("palabra", "otra")),  # reescrita entera
    (LARGO, LARGO[:len(LARGO) // 2]),
    (LARGO[:200], LARGO.upper()[:200]),
    (" ".join(f"a{i} x y z" for i in range(300)), " ".join(f"b{i} x y z" for i in range(300))),
    ("x" * 9000, "y" * 9000),
    ("a", "b"),
    ("", LARGO),
])
def test_cambios_nunca_ensena_mas_de_una_parte(antes, ahora):
    c = cambios(antes, ahora)

    assert len(visible(c, "quitado")) <= min(600, len(antes) / 5)
    assert len(visible(c, "agregado")) <= min(600, len(ahora) / 5)
    assert all(len(f.quitado) <= 160 and len(f.agregado) <= 160 for f in c.fragmentos)
    assert c.fragmentos or c.omitidos  # se dice que algo cambió


def test_textos_enormes_no_cuelgan():
    antes = " ".join(f"de la{i % 700}" for i in range(20_000))
    ahora = " ".join(f"la{i % 690} de" for i in range(20_000))
    inicio = time.perf_counter()

    cambios(antes, ahora)
    cambios(" ".join(antes.split()[:5000]), " ".join(ahora.split()[:5000]))

    assert time.perf_counter() - inicio < 5

"""Pruebas de la limpieza de HTML."""

import hashlib
import subprocess
import sys
import time
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from cotejo import limpiar as modulo
from cotejo.limpiar import limpiar

DATOS = Path(__file__).parent / "datos"
URL = "https://diario.example/local/mercado"
VISTO = datetime(2026, 3, 5, 12, 0, tzinfo=timezone.utc)
PARRAFO = "El ayuntamiento de Villa Ficticia informó sobre las obras del mercado municipal. "


def _leer(nombre):
    return (DATOS / nombre).read_text(encoding="utf-8")


def _limpiar(html):
    return limpiar(html, URL, "Diario Ejemplo", VISTO)


def _pagina(cabecera="", cuerpo=PARRAFO * 5):
    return (
        f"<html><head>{cabecera}</head><body><article>"
        f"<p>{cuerpo}</p></article></body></html>"
    )


def test_nota_completa():
    nota = _limpiar(_leer("nota_ejemplo.html"))

    assert nota.url == URL
    assert nota.fuente == "Diario Ejemplo"
    assert nota.visto_en == VISTO
    assert nota.titulo == "Reabre el mercado de Villa Ficticia"
    assert nota.autor == "Ana Inventada"
    # Fecha de publicación (no la de modificación), convertida a UTC.
    assert nota.fecha_declarada == datetime(2026, 3, 5, 0, 30, tzinfo=timezone.utc)
    assert nota.fecha_declarada.utcoffset().total_seconds() == 0
    assert "volvió a abrir sus puertas" in nota.texto
    assert "consulta pública" in nota.texto


def test_sin_menu_ni_publicidad():
    texto = _limpiar(_leer("nota_ejemplo.html")).texto

    for basura in ("menú principal", "PUBLICIDAD", "colchones", "patrocinado", "privacidad"):
        assert basura not in texto


def test_pagina_de_error_da_none():
    assert _limpiar(_leer("pagina_error.html")) is None


@pytest.mark.parametrize("largo, hay_nota", [(199, False), (200, True)])
def test_minimo_de_200_caracteres(largo, hay_nota):
    cuerpo = ("palabra " * 40)[: largo - 1] + "z"

    assert (_limpiar(_pagina(cuerpo=cuerpo)) is not None) is hay_nota


@pytest.mark.parametrize("html", ["", "   ", "esto no es html", "<html><body></body></html>"])
def test_entrada_inservible_da_none(html):
    assert _limpiar(html) is None


def test_fallo_del_extractor_se_propaga(monkeypatch):
    def reventar(*args, **kwargs):
        raise RuntimeError("fallo interno")

    monkeypatch.setattr(modulo.trafilatura, "bare_extraction", reventar)

    with pytest.raises(RuntimeError, match="fallo interno"):
        _limpiar(_leer("nota_ejemplo.html"))


def test_sin_titulo_autor_ni_fecha():
    nota = _limpiar(_pagina())

    assert nota.titulo == ""
    assert nota.autor is None
    assert nota.fecha_declarada is None


PUBLICADA = '<meta property="article:published_time" content="{}">'
MODIFICADA = '<meta property="article:modified_time" content="2026-03-09T08:00:00-06:00">'


@pytest.mark.parametrize(
    "declarada, esperada",
    [
        # Con zona: se respeta.
        ("2026-03-04T18:30:00-05:00", datetime(2026, 3, 4, 23, 30, tzinfo=timezone.utc)),
        ("2026-03-04T18:30:00Z", datetime(2026, 3, 4, 18, 30, tzinfo=timezone.utc)),
        ("2026-03-04T00:00:00-06:00", datetime(2026, 3, 4, 6, 0, tzinfo=timezone.utc)),
        # Sin zona: hora del centro de México (UTC-6).
        ("2026-03-04T18:30:00", datetime(2026, 3, 5, 0, 30, tzinfo=timezone.utc)),
        ("2026-03-04 18:30:00", datetime(2026, 3, 5, 0, 30, tzinfo=timezone.utc)),
        # En julio de 2021 aún había horario de verano (UTC-5).
        ("2021-07-04T18:30:00", datetime(2021, 7, 4, 23, 30, tzinfo=timezone.utc)),
        # Sin hora: solo el día, sin inventarle una.
        ("2026-03-04", date(2026, 3, 4)),
        ("2026-03-04T00:00:00", date(2026, 3, 4)),
    ],
)
def test_fecha_declarada(declarada, esperada):
    fecha = _limpiar(_pagina(PUBLICADA.format(declarada))).fecha_declarada

    assert fecha == esperada
    assert type(fecha) is type(esperada)


@pytest.mark.parametrize(
    "cabecera",
    [
        MODIFICADA,
        '<meta name="last-modified" content="2026-03-09">',
        '<meta property="og:updated_time" content="2026-03-09T08:00:00-06:00">',
        '<meta itemprop="dateModified" content="2026-03-09T08:00:00-06:00">',
        '<meta http-equiv="last-modified" content="2026-03-09">',
        '<meta itemprop="copyrightYear" content="2026">',
        '<script type="application/ld+json">'
        '{"@type": "NewsArticle", "dateModified": "2026-03-09T08:00:00-06:00"}</script>',
        '<script>var pagina = {"generada": "2026-03-09T08:00:00-06:00"}</script>',
        "<!-- en caché desde 2026-03-09T08:00:00-06:00 -->",
    ],
)
def test_la_fecha_de_modificacion_no_pasa_por_declarada(cabecera):
    assert _limpiar(_pagina(cabecera)).fecha_declarada is None


@pytest.mark.parametrize(
    "marca",
    [
        '<time itemprop="dateModified" datetime="2026-03-09T08:00:00-06:00">9 mar</time>',
        '<time class="updated" datetime="2026-03-09T08:00:00-06:00">9 mar</time>',
    ],
)
def test_una_marca_de_actualizacion_en_el_cuerpo_tampoco(marca):
    assert _limpiar(_pagina(cuerpo=marca + PARRAFO * 5)).fecha_declarada is None


def test_una_marca_en_la_raiz_no_hace_fallar():
    html = _pagina(PUBLICADA.format("2026-03-04")).replace(
        "<html>", '<html itemscope itemprop="dateModified">'
    )

    assert _limpiar(html).fecha_declarada == date(2026, 3, 4)


def test_marca_de_wordpress_publicada_y_sin_cambios():
    marca = (
        '<time class="entry-date published updated"'
        ' datetime="2026-03-04T18:30:00-06:00">4 mar</time>'
    )

    nota = _limpiar(_pagina(cuerpo=marca + PARRAFO * 5))

    assert nota.fecha_declarada == datetime(2026, 3, 5, 0, 30, tzinfo=timezone.utc)


def test_json_ld_con_las_dos_fechas():
    cabecera = (
        '<script type="application/ld+json">{"dateModified": "2026-03-09T08:00:00-06:00",'
        ' "datePublished": "2026-03-04T18:30:00-06:00"}</script>'
    )

    nota = _limpiar(_pagina(cabecera))

    assert nota.fecha_declarada == datetime(2026, 3, 5, 0, 30, tzinfo=timezone.utc)


def test_la_fecha_de_la_url_no_le_quita_la_hora_a_la_declarada():
    url = "https://diario.example/2026/03/04/mercado"
    con_hora = limpiar(
        _pagina(PUBLICADA.format("2026-03-04T18:30:00-06:00")), url, "Diario", VISTO
    )
    sin_marca = limpiar(_pagina(MODIFICADA), url, "Diario", VISTO)

    assert con_hora.fecha_declarada == datetime(2026, 3, 5, 0, 30, tzinfo=timezone.utc)
    assert sin_marca.fecha_declarada == date(2026, 3, 4)


def test_fechas_del_cuerpo_no_cuentan_como_declaradas():
    cuerpo = "La obra comenzó el 12 de enero de 2019 según el acta. " + PARRAFO * 5

    assert _limpiar(_pagina(cuerpo=cuerpo)).fecha_declarada is None


def test_nota_publicada_hoy_conserva_su_hora():
    hoy = datetime.now().date()
    cabecera = f'<meta property="article:published_time" content="{hoy}T10:30:00+00:00">'

    nota = _limpiar(_pagina(cabecera))

    assert nota.fecha_declarada == datetime(hoy.year, hoy.month, hoy.day, 10, 30, tzinfo=timezone.utc)


def test_hash_es_sha256_del_texto_normalizado():
    nota = _limpiar(_leer("nota_ejemplo.html"))
    normalizado = " ".join(unicodedata.normalize("NFC", nota.texto).split())

    assert nota.hash == hashlib.sha256(normalizado.encode("utf-8")).hexdigest()


def test_espacios_y_forma_unicode_dan_el_mismo_hash():
    html = _leer("nota_ejemplo.html")
    # Solo se altera el contenido de los párrafos, no las etiquetas.
    variante = html
    for parrafo in html.split("<p>")[1:]:
        cuerpo = parrafo.split("</p>")[0]
        otro = unicodedata.normalize("NFD", cuerpo).replace(" ", "  \n\t ")
        variante = variante.replace(cuerpo, otro)

    assert variante != html
    assert _limpiar(variante).hash == _limpiar(html).hash


def test_importar_no_emite_avisos():
    proceso = subprocess.run(
        [sys.executable, "-W", "always", "-c", "import cotejo.limpiar"],
        capture_output=True,
        text=True,
        check=True,
    )

    assert proceso.stderr == ""


def test_aparte_da_lo_mismo():
    html = _leer("nota_ejemplo.html")

    assert modulo.limpiar_aparte(html, URL, "Diario Ejemplo", VISTO) == _limpiar(html)


def test_una_pagina_demasiado_grande_no_se_limpia():
    with pytest.raises(ValueError, match="pasa de"):
        modulo.limpiar_aparte("x" * (modulo.MAXIMO_HTML + 1), URL, "Diario", VISTO)


def test_una_pagina_que_atasca_la_limpieza_se_abandona(monkeypatch):
    monkeypatch.setattr(modulo, "PLAZO_SEGUNDOS", 1)
    html = _pagina(cuerpo=PARRAFO * 5 + "<time>2026-01-</time>" * 80_000)

    inicio = time.monotonic()
    with pytest.raises(TimeoutError):
        modulo.limpiar_aparte(html, URL, "Diario", VISTO)
    assert time.monotonic() - inicio < 10

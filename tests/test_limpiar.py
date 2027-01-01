"""Pruebas de la limpieza de HTML."""

import hashlib
import subprocess
import sys
import unicodedata
from datetime import datetime, timezone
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


def test_fallo_del_extractor_da_none(monkeypatch):
    def reventar(*args, **kwargs):
        raise RuntimeError("fallo interno")

    monkeypatch.setattr(modulo.trafilatura, "bare_extraction", reventar)

    assert _limpiar(_leer("nota_ejemplo.html")) is None


def test_sin_titulo_autor_ni_fecha():
    nota = _limpiar(_pagina())

    assert nota.titulo == ""
    assert nota.autor is None
    assert nota.fecha_declarada is None


def test_fecha_sin_hora_es_medianoche_utc():
    cabecera = '<meta property="article:published_time" content="2026-03-04">'

    nota = _limpiar(_pagina(cabecera))

    assert nota.fecha_declarada == datetime(2026, 3, 4, tzinfo=timezone.utc)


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

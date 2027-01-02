"""Fuentes Atom de historias recientes y de ediciones detectadas, sin textos."""

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from datetime import datetime, timezone
from urllib.parse import urlsplit

from cotejo.agrupar import Tema

ESPACIO = "http://www.w3.org/2005/Atom"
# XML 1.0 no admite estos caracteres ni escapados.
PROHIBIDOS = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _limpio(texto: object) -> str:
    """En una línea y sin nada que rompa el XML."""
    return PROHIBIDOS.sub("", " ".join(str(texto).split()))


def _enlace(url: str) -> str | None:
    """La dirección, solo si es web: un lector no debe abrir otra cosa."""
    url = _limpio(url)
    try:
        partes = urlsplit(url)
    except ValueError:
        return None
    return url if partes.scheme in ("http", "https") and partes.netloc else None


def _hijo(padre: ET.Element, nombre: str, texto: str | None = None, **atributos):
    elemento = ET.SubElement(padre, nombre, atributos)
    elemento.text = texto
    return elemento


def _feed(id: str, titulo: str, entradas: list[dict]) -> str:
    raiz = ET.Element("feed", xmlns=ESPACIO)
    _hijo(raiz, "id", id)
    _hijo(raiz, "title", titulo)
    ultima = max((e["cuando"] for e in entradas), default=None)
    _hijo(raiz, "updated",
          ultima or datetime.now(timezone.utc).isoformat(timespec="microseconds"))
    _hijo(_hijo(raiz, "author"), "name", "Cotejo")
    for e in entradas:
        entrada = _hijo(raiz, "entry")
        _hijo(entrada, "id", e["id"])
        _hijo(entrada, "title", _limpio(e["titulo"]))
        _hijo(entrada, "updated", e["cuando"])
        enlace = _enlace(e["url"])
        if enlace:
            _hijo(entrada, "link", rel="alternate", href=enlace)
        _hijo(entrada, "content", "\n".join(map(_limpio, e["lineas"])), type="text")
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            + ET.tostring(raiz, encoding="unicode") + "\n")


def _instante(fecha: datetime) -> str:
    return fecha.astimezone(timezone.utc).isoformat(timespec="microseconds")


def historias(grupos: Iterable[Tema], limite: int) -> str:
    """Las historias con la nota más reciente, primero."""
    recientes = sorted(
        grupos, key=lambda g: (g.notas[-1].visto_en, g.id), reverse=True
    )[:limite]
    entradas = []
    for grupo in recientes:
        primera = grupo.notas[0]
        entradas.append({
            "id": f"tag:cotejo,2027:historia/{grupo.id}",
            "titulo": primera.titulo,
            "cuando": _instante(grupo.notas[-1].visto_en),
            "url": primera.url,
            "lineas": [
                f"{grupo.medios} medios independientes; {len(grupo.notas)} notas."
                " Agrupación automática; puede equivocarse.",
                *(f"{_instante(n.visto_en)} | {n.fuente} | {n.titulo} |"
                  f" {_enlace(n.url) or 'sin enlace'}" for n in grupo.notas),
            ],
        })
    return _feed("urn:cotejo:historias", "Cotejo: historias recientes", entradas)


def ediciones(registros: Iterable[dict], limite: int) -> str:
    """Versiones nuevas de una nota ya archivada, la más reciente primero."""
    versiones = {(r["primera_id"], r["version"]): r for r in registros}
    nuevas = sorted(
        (r for r in versiones.values() if r["version"] > 1),
        key=lambda r: (r["visto_en"], r["id"]), reverse=True,
    )[:limite]
    entradas = []
    for ahora in nuevas:
        antes = versiones[ahora["primera_id"], ahora["version"] - 1]
        cambios = [
            nombre for nombre, campo in
            (("el título", "titulo"), ("el texto", "texto_sha256"))
            if antes[campo] != ahora[campo]
        ]
        entradas.append({
            "id": f"tag:cotejo,2027:version/{ahora['id']}/"
                  f"{(ahora['texto_sha256'] or '')[:16]}",
            "titulo": f"{ahora['fuente']}: {ahora['titulo']}",
            "cuando": ahora["visto_en"],
            "url": ahora["url"],
            "lineas": [
                f"Versión {ahora['version']}. Cambió"
                f" {' y '.join(cambios) or 'otro dato'}.",
                f"Título antes: {antes['titulo']}",
                f"Título ahora: {ahora['titulo']}",
                f"Visto antes: {antes['visto_en']}",
                f"SHA-256 del texto antes: {antes['texto_sha256'] or 'ilegible'}",
                f"SHA-256 del texto ahora: {ahora['texto_sha256'] or 'ilegible'}",
            ],
        })
    return _feed("urn:cotejo:ediciones", "Cotejo: ediciones detectadas", entradas)

"""Lo que enseñan la web y la API, igual para las dos.

Es el único sitio que pasa datos del archivo hacia fuera: del texto de una nota
solo salen el extracto y los fragmentos de `textos.py`, y el autor no sale.
"""

import hashlib
import unicodedata
from dataclasses import asdict
from datetime import datetime

from cotejo import sello
from cotejo.agrupar import Tema, medios_independientes, temas_de
from cotejo.almacen.base import Almacen, Fila, Miembro
from cotejo.modelos import Nota
from cotejo.web.textos import cambios, extracto, legible

POR_PAGINA = 20
NOTAS_POR_PAGINA = 50  # dentro de una historia
MAX_PAGINA = 1000
# Las demás versiones también salen, pero sin decir qué cambió.
MAX_COMPARADAS = 20
MAX_DERIVADAS = 50
# Historias que se leen de una vez para ver cuáles tienen medios independientes.
TANDA = 100

Corte = tuple[int, datetime]  # última historia enseñada y cuándo se actualizó


class Ilegible(Exception):
    """Alguna fecha guardada de la nota no lo es: la base se cambió a mano."""


def _fila(fila: Fila) -> dict:
    return {
        "id": fila.id,
        "url": legible(fila.url),
        "medio": legible(fila.fuente),
        "titulo": legible(fila.titulo),
        "visto_en": fila.visto_en,
        "version": fila.version,
        "versiones": fila.versiones,
        "relacion": None if fila.original_id is None
        else {"tipo": legible(fila.tipo), "id": fila.original_id},
    }


# --- Historias


def _historia(grupo: Tema) -> dict:
    # En orden; las que no se pueden leer van al final.
    vistas = [n.visto_en for n in grupo.notas if n.visto_en]
    return {
        "id": grupo.id,
        "titulo": legible(grupo.notas[0].titulo),
        "medios_independientes": [
            legible(medio) for medio in medios_independientes(grupo.notas)
        ],
        "total_notas": len(grupo.notas),
        "primera_vez": vistas[0] if vistas else None,
        "ultima_vez": vistas[-1] if vistas else None,
        "agrupada_en": max((n.asignada_en for n in grupo.notas if n.asignada_en), default=None),
    }


def historias(
    almacen: Almacen, min_medios: int, corte: Corte | None
) -> tuple[list[dict], Corte | None]:
    """Las historias más recientes después del corte, y el corte siguiente."""
    halladas: list[tuple[Tema, Corte]] = []
    while len(halladas) <= POR_PAGINA:
        # La base cuenta medios; si son independientes se ve con las notas.
        tanda = almacen.historias_recientes(min_medios, corte, TANDA)
        grupos = temas_de(almacen, [id for id, _ in tanda])
        halladas += [
            (grupo, actualizada)
            for grupo, actualizada in zip(grupos, tanda, strict=True)
            if grupo.medios >= min_medios
        ]
        if len(tanda) < TANDA:
            break
        corte = tanda[-1]
    pagina = halladas[:POR_PAGINA]
    siguiente = pagina[-1][1] if len(halladas) > POR_PAGINA else None
    return [_historia(grupo) for grupo, _ in pagina], siguiente


def _miembro(nota: Miembro) -> dict:
    return {**_fila(nota), "parecido": nota.puntaje}


def historia(almacen: Almacen, id: int, pagina: int) -> dict | None:
    grupo = next(iter(temas_de(almacen, [id])), None)
    if grupo is None:
        return None
    desde = (pagina - 1) * NOTAS_POR_PAGINA
    return {
        **_historia(grupo),
        "primer_medio": legible(grupo.notas[0].fuente),
        "notas": [_miembro(n) for n in grupo.notas[desde : desde + NOTAS_POR_PAGINA]],
        "hay_mas": len(grupo.notas) > desde + NOTAS_POR_PAGINA,
    }


# --- Notas


def buscar(
    almacen: Almacen, texto: str, medio: str | None, antiguas: bool, pagina: int
) -> dict:
    desde = (pagina - 1) * POR_PAGINA
    filas, total = almacen.pagina(
        texto, fuente=medio, antiguas=antiguas, limite=POR_PAGINA, desde=desde
    )
    archivadas = almacen.del_archivo([fila.id for fila in filas])
    return {
        "total": total,
        "notas": [
            {
                **_fila(fila),
                "del_archivo": fila.id in archivadas,
                "extracto": extracto(fila.texto),
                "coincide_en": None if not texto
                else "titulo" if fila.en_titulo else "extracto",
            }
            for fila in filas
        ],
        "hay_mas": total > desde + POR_PAGINA,
    }


def _cambios(antes: Nota, ahora: Nota) -> dict:
    titulo_antes = legible(antes.titulo)
    return {
        "titulo_antes": titulo_antes if titulo_antes != legible(ahora.titulo) else None,
        **asdict(cambios(antes.texto, ahora.texto)),
    }


def _version(numero: int, id: int, nota: Nota | None, anterior: Nota | None) -> dict:
    if nota is None:
        return {"id": id, "version": numero, "legible": False}
    return {
        "id": id,
        "version": numero,
        "legible": True,
        "visto_en": nota.visto_en,
        "titulo": legible(nota.titulo),
        "palabras": len(nota.texto.split()),
        "texto_sha256": _sha256(nota.texto),
        "cambios": None if anterior is None else _cambios(anterior, nota),
    }


def _sha256(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8", "surrogateescape")).hexdigest()


def _sello(almacen: Almacen, id: int, nota: Nota) -> dict | None:
    hoja = almacen.hoja_de(id)
    if hoja is None:
        return None
    lote = next((x for x in almacen.lotes() if x.lote == hoja.lote), None)
    try:
        coincide = sello.hoja(nota).hex() == hoja.hoja
    except sello.ILEGIBLE:
        coincide = False
    return {
        "lote": hoja.lote,
        "hash": lote and legible(str(lote.hash)),
        "sellado_en": lote and legible(str(lote.sellado_en)),
        # Solo mira esta nota; el lote entero lo revisa `cotejo verificar`.
        "coincide": coincide and lote is not None,
    }


def nota(almacen: Almacen, id: int) -> dict | None:
    """Una nota y todas sus versiones. Lanza `Ilegible`."""
    versiones = almacen.versiones_de(id)
    if not versiones:
        return None
    actual = dict(versiones)[id]
    if actual is None:
        raise Ilegible
    comparar_desde = len(versiones) - MAX_COMPARADAS
    guardadas = [
        _version(
            n + 1, otro, version,
            versiones[n - 1][1]
            if n and (n >= comparar_desde or otro == id) else None,
        )
        for n, (otro, version) in enumerate(versiones)
    ]
    return {
        **_fila(almacen.fila(id)),
        "del_archivo": bool(almacen.del_archivo([id])),
        "fecha_declarada": actual.fecha_declarada,
        "extracto": extracto(actual.texto),
        "palabras": len(actual.texto.split()),
        "texto_sha256": _sha256(actual.texto),
        "versiones_guardadas": guardadas,
        "copias_y_parecidas": [_fila(f) for f in almacen.derivadas(id, MAX_DERIVADAS)],
        "historia": almacen.historia_de(id),
        "sello": _sello(almacen, id, actual),
    }


# --- Medios


def _alfabetico(nombre: str) -> tuple[str, str]:
    """Sin que los acentos manden los nombres al final."""
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFD", nombre) if not unicodedata.combining(c)
    )
    return sin_acentos.casefold(), nombre


def medios(almacen: Almacen) -> list[dict]:
    return [
        {
            "nombre": legible(medio.nombre),
            "notas": medio.notas,
            "versiones": medio.versiones,
            "primera_vez": medio.primera,
            "ultima_vez": medio.ultima,
        }
        for medio in sorted(almacen.medios(), key=lambda m: _alfabetico(m.nombre))
    ]


# --- Comprobador


def comprobacion(texto: str) -> dict:
    """Si una prueba es coherente, sin mirar el archivo."""
    try:
        datos = sello.interpretar_prueba(texto)
    except ValueError:
        return {"coherente": False, "motivo": "No se pudo leer: no es el JSON de una prueba."}
    if not sello.comprobar(datos):
        return {"coherente": False, "motivo": "Está mal formada o la cambiaron."}
    return {
        "coherente": True,
        "alcance": datos["alcance"],
        "nota": {
            clave: valor and legible(valor) for clave, valor in datos["nota"].items()
        },
        "lote": datos["lote"],
    }


def tiene_lote(almacen: Almacen, hash: str) -> bool:
    return any(lote.hash == hash for lote in almacen.lotes())

"""JSONL y CSV. Todo lo que viene de las notas es texto de la web: no es de fiar."""

import csv
import io
import json
from collections.abc import Iterable

from cotejo.exportar.datos import CAMPOS

# Con esto empieza una fórmula en Excel, LibreOffice o Google Sheets.
FORMULA = ("=", "+", "-", "@", "＝", "＋", "－", "＠")


def _json(datos: object) -> str:
    """Una línea, con todo lo no imprimible escapado (también U+2028)."""
    return "".join(
        c if c.isprintable() else json.dumps(c)[1:-1]
        for c in json.dumps(datos, ensure_ascii=False)
    )


def jsonl(registros: Iterable[dict]) -> str:
    return "".join(_json(registro) + "\n" for registro in registros)


def cadena_json(datos: dict) -> str:
    return _json(datos) + "\n"


def neutralizar(valor: object) -> object:
    """Una celda que ninguna hoja de cálculo toma por fórmula."""
    if valor is None:
        return ""
    if not isinstance(valor, str):
        return valor  # los números son nuestros
    texto = "".join(
        c for c in valor.encode("utf-8", "replace").decode("utf-8")
        if c in "\t\r\n" or not (c < " " or "\x7f" <= c <= "\x9f")
    )
    if texto[:1] in ("\t", "\r", "\n") or texto.lstrip().startswith(FORMULA):
        return "'" + texto
    return texto


def csv_texto(registros: Iterable[dict]) -> str:
    salida = io.StringIO(newline="")
    # Todo entre comillas: un programa que separe por ";" no parte tan fácil.
    escritor = csv.writer(salida, quoting=csv.QUOTE_ALL)
    escritor.writerow(CAMPOS)
    for registro in registros:
        escritor.writerow([neutralizar(registro[campo]) for campo in CAMPOS])
    return salida.getvalue()

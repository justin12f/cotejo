#!/opt/cotejo/bin/python
"""`cotejo` para prueba-local.sh, que además puede llegar al medio inventado.

Cotejo solo pide direcciones públicas y no tiene opción para cambiarlo. Este
archivo se monta encima de la orden solo en compose.prueba.yaml: no está en la
imagen, y solo deja pasar la dirección y el puerto de `medio`.
"""

import socket
import sys

from cotejo import descargar, red
from cotejo.cli import main

if __name__ == "__main__":
    try:
        destinos = socket.getaddrinfo("medio", 8080)
    except socket.gaierror:
        destinos = []  # al restaurar en limpio ya no está: sin excepción
    red._EXCEPCIONES_DE_PRUEBA = frozenset(destino[:2] for *_, destino in destinos)
    descargar._OPCIONES_DE_PRUEBA = ("--allow-private-network",)
    sys.exit(main())

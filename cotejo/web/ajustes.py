"""Lo que se ajusta de la web con variables de entorno. Guía: docs/web.md"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from ipaddress import IPv4Network, IPv6Network, ip_network
from urllib.parse import urlsplit

Red = IPv4Network | IPv6Network
CORREO = re.compile(r"[A-Za-z0-9._+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
DIRECCION = re.compile(r"https?://[^\s<>\"'\\^`{|}]+", re.ASCII)


@dataclass(frozen=True)
class Ajustes:
    contacto: str | None = None  # correo o dirección web, público
    limite: int = 120  # peticiones por minuto y visitante; 0 es sin límite
    proxies: tuple[Red, ...] = ()  # a quién se le cree X-Forwarded-For

    @classmethod
    def leer(cls, entorno: Mapping[str, str]) -> "Ajustes":
        """Los del entorno; `ValueError`, con el nombre de la variable, si no valen."""
        contacto = entorno.get("COTEJO_CONTACTO", "").strip()
        limite = entorno.get("COTEJO_WEB_LIMITE", "").strip()
        proxies = entorno.get("COTEJO_PROXY", "").replace(",", " ").split()
        return cls(
            contacto=_contacto(contacto) if contacto else None,
            limite=_limite(limite) if limite else cls.limite,
            proxies=tuple(map(_red, proxies)),
        )


def _contacto(texto: str) -> str:
    if CORREO.fullmatch(texto):
        return texto
    try:
        if DIRECCION.fullmatch(texto) and urlsplit(texto).hostname:
            return texto
    except ValueError:
        pass
    raise ValueError("COTEJO_CONTACTO debe ser un correo o una dirección http(s)")


def _limite(texto: str) -> int:
    if not re.fullmatch("[0-9]{1,6}", texto):
        raise ValueError("COTEJO_WEB_LIMITE debe ser un número entero, 0 o más")
    return int(texto)


def _red(texto: str) -> Red:
    try:
        red = ip_network(texto)
    except ValueError:
        raise ValueError(
            f"COTEJO_PROXY: {texto!r} no es una IP ni una red como 172.30.0.0/24"
        ) from None
    if red.prefixlen == 0:
        raise ValueError("COTEJO_PROXY no puede ser cualquier dirección")
    return red

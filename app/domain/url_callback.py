"""Reglas de la URL del callback (HU-NOT-16; HU-NOT-17 la revalida antes de cada entrega).

Debe ser https, sin usuario ni contraseña, y apuntar solo a direcciones públicas: así un equipo
no puede hacer que Notificaciones llame a localhost ni a la red interna del servidor.
"""

import ipaddress
from urllib.parse import urlsplit

from app.domain.errores import UrlCallbackInvalida
from app.domain.puertos import ResolutorDns

LARGO_MAXIMO = 2048


def _es_publica(direccion: str) -> bool:
    try:
        ip = ipaddress.ip_address(direccion.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped  # ::ffff:127.0.0.1 es el 127.0.0.1 de siempre
    return ip.is_global and not ip.is_multicast  # multicast cuenta como global para Python


def _direcciones(host: str, resolutor: ResolutorDns) -> list[str]:
    try:
        return [str(ipaddress.ip_address(host))]
    except ValueError:
        pass
    try:
        return resolutor.resolver(host)
    except (OSError, ValueError) as error:
        raise UrlCallbackInvalida("el nombre no resuelve a ninguna dirección") from error


def validar_url_callback(url: str, resolutor: ResolutorDns) -> None:
    """Lanza UrlCallbackInvalida con el motivo si la URL no sirve como callback."""
    if len(url) > LARGO_MAXIMO:
        raise UrlCallbackInvalida(f"supera {LARGO_MAXIMO} caracteres")
    if not url or any(c.isspace() or ord(c) < 32 for c in url):
        raise UrlCallbackInvalida("no puede estar vacía ni tener espacios o caracteres de control")
    try:
        partes = urlsplit(url)
        host = partes.hostname
        _ = partes.port  # valida que el puerto sea un número válido
    except ValueError as error:
        raise UrlCallbackInvalida("no tiene un formato de URL válido") from error
    if partes.scheme != "https":
        raise UrlCallbackInvalida("debe usar https")
    if not host:
        raise UrlCallbackInvalida("no indica el nombre del servidor")
    if partes.username is not None or partes.password is not None:
        raise UrlCallbackInvalida("no puede llevar usuario ni contraseña")

    host = host.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        raise UrlCallbackInvalida("apunta a localhost")
    direcciones = _direcciones(host, resolutor)
    if not direcciones or not all(_es_publica(d) for d in direcciones):
        raise UrlCallbackInvalida("no apunta a una dirección pública")

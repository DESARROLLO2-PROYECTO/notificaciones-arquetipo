"""Resolución de nombres con el sistema operativo."""

import socket


class ResolutorDnsSistema:
    def resolver(self, nombre: str) -> list[str]:
        try:
            informacion = socket.getaddrinfo(nombre, None, type=socket.SOCK_STREAM)
        except UnicodeError as error:  # nombre con etiquetas inválidas
            raise OSError(f"nombre inválido: {nombre!r}") from error
        return list(dict.fromkeys(str(i[4][0]) for i in informacion))

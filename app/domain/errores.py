"""Excepciones de dominio que la capa API traduce a respuestas HTTP."""


class ErrorDominio(Exception):
    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


class NoEncontrado(ErrorDominio):
    """404"""


class NombreDuplicado(ErrorDominio):
    """409"""


class ColaNoDisponible(ErrorDominio):
    """El broker no confirmó el mensaje: la notificación queda pendiente de publicación."""


class NoAutorizado(ErrorDominio):
    """403"""

    def __init__(self, motivo: str) -> None:
        super().__init__("Acceso denegado")
        self.motivo = motivo


class NoAutenticado(ErrorDominio):
    """401"""

    def __init__(self, motivo: str, rol: str | None = None) -> None:
        super().__init__("Acceso denegado")
        self.motivo = motivo
        self.rol = rol


class ClaveDuplicada(ErrorDominio):
    """409"""


class TipoNotificacionInvalido(ErrorDominio):
    """409"""


class TipoDestinatarioInvalido(ErrorDominio):
    """Un tipo solicitado para el destinatario no existe en el catálogo."""


class DestinatarioDuplicado(ErrorDominio):
    def __init__(self, destinatario_id: int) -> None:
        super().__init__("El destinatario ya está registrado")
        self.destinatario_id = destinatario_id


class ClaveAlertaFaltante(ErrorDominio):
    """400"""


class ErrorConcurrenciaAlerta(Exception):
    """Lanzada por el repositorio/UoW cuando choca el índice único parcial en Postgres."""

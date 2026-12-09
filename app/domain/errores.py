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


class ErrorEntrega(ErrorDominio):
    """El destino no respondió: tiempo agotado o conexión imposible (sin cuerpo de respuesta)."""


class ErrorEnvioCorreo(ErrorDominio):
    """El proveedor de correo no confirmó el envío."""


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


class CorreoDestinatarioActivo(ErrorDominio):
    def __init__(self) -> None:
        super().__init__("Ya existe un destinatario activo con ese correo")


class UrlCallbackInvalida(ErrorDominio):
    """422: la URL del callback no es una dirección https pública."""

    def __init__(self, motivo: str) -> None:
        super().__init__("La URL del callback no es válida: debe ser una dirección https pública")
        self.motivo = motivo


class RolCallbackInvalido(ErrorDominio):
    """422: la administración debe indicar el rol, inventario o fabricacion, del callback."""


class CallbackNoRegistrado(NoEncontrado):
    """404"""

    def __init__(self) -> None:
        super().__init__("El equipo no tiene un callback registrado")


class NotificacionNoEncontrada(NoEncontrado):
    """404: no existe, o su destino no corresponde al rol de la API Key (se tratan igual)."""

    def __init__(self) -> None:
        super().__init__("Notificación no encontrada")


class ClaveAlertaFaltante(ErrorDominio):
    """400"""


class ErrorConcurrenciaAlerta(Exception):
    """Lanzada por el repositorio/UoW cuando choca el índice único parcial en Postgres."""

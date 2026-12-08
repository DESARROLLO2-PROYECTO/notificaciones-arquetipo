"""Inyección de dependencias: sesión → repo → servicio (raíz de composición)."""

from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import BackgroundTasks, Depends
from sqlalchemy.orm import Session

from app.config import get_settings
from app.domain.autenticacion_service import AutenticacionService
from app.domain.callback_service import ServicioCallbacks
from app.domain.correo_service import ServicioCorreo
from app.domain.destinatario_service import ServicioDestinatarios
from app.domain.equipo_service import EquipoService
from app.domain.notificacion_service import ServicioNotificaciones
from app.domain.puertos import MensajeNotificacion, ResolutorDns
from app.infrastructure.brevo import EnviadorBrevo
from app.infrastructure.broker import obtener_publicador
from app.infrastructure.db import get_engine, transaccion
from app.infrastructure.dns import ResolutorDnsSistema
from app.infrastructure.entregas import reintentar_entregas
from app.infrastructure.repositories import (
    ApiKeyRepo,
    CallbackRepo,
    DestinatarioRepo,
    EquipoRepo,
    SqlAlchemyUnitOfWork,
    TipoNotificacionRepo,
)


def get_session() -> Iterator[Session]:
    with transaccion() as session:
        yield session


# scope="function": el commit ocurre antes de enviar la respuesta, no después.
SessionDep = Annotated[Session, Depends(get_session, scope="function")]


def get_equipos(session: SessionDep) -> EquipoService:
    return EquipoService(EquipoRepo(session))


ServicioDep = Annotated[EquipoService, Depends(get_equipos)]


def get_autenticacion(session: SessionDep) -> AutenticacionService:
    return AutenticacionService(ApiKeyRepo(session))


AutenticacionDep = Annotated[AutenticacionService, Depends(get_autenticacion)]


def get_destinatarios(session: SessionDep) -> ServicioDestinatarios:
    return ServicioDestinatarios(DestinatarioRepo(session), TipoNotificacionRepo(session))


ServicioDestinatariosDep = Annotated[ServicioDestinatarios, Depends(get_destinatarios)]


def get_resolutor() -> ResolutorDns:
    return ResolutorDnsSistema()


def get_callbacks(
    session: SessionDep, resolutor: Annotated[ResolutorDns, Depends(get_resolutor)]
) -> ServicioCallbacks:
    return ServicioCallbacks(CallbackRepo(session), EquipoRepo(session), resolutor)


ServicioCallbacksDep = Annotated[ServicioCallbacks, Depends(get_callbacks)]


class _PublicadorPerezoso:
    """Resuelve el publicador al publicar: sin AMQP_URL la API arranca y queda pendiente."""

    def publicar(self, mensaje: MensajeNotificacion) -> None:
        obtener_publicador().publicar(mensaje)


def _uow() -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(lambda: Session(get_engine()))


def get_servicio_correo() -> ServicioCorreo:
    return ServicioCorreo(_uow, EnviadorBrevo(get_settings()))


def construir_servicio_notificaciones(
    diferir: Callable[[Callable[[], None]], None] | None = None,
) -> ServicioNotificaciones:
    return ServicioNotificaciones(
        _uow, _PublicadorPerezoso(), reintentar_entregas, get_servicio_correo(), diferir
    )


def get_servicio_notificaciones(tareas: BackgroundTasks) -> ServicioNotificaciones:
    """En la API, el correo de una notificación nueva se envía después de responder (HU-NOT-04)."""
    return construir_servicio_notificaciones(tareas.add_task)


ServicioNotificacionesDep = Annotated[ServicioNotificaciones, Depends(get_servicio_notificaciones)]

"""HU-NOT-17: entrega de notificaciones desde el worker y desde el ciclo."""

import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.domain.entrega_service import ResultadoEntrega, ServicioEntregas
from app.infrastructure.db import get_engine
from app.infrastructure.dns import ResolutorDnsSistema
from app.infrastructure.repositories import CallbackRepo, EquipoRepo, NotificacionRepo
from app.infrastructure.webhook import ClienteWebhookHttpx

logger = logging.getLogger("notificaciones")

_LOTE_ENTREGA = 20  # hasta 10 s cada una: con 20 el ciclo no pasa de sus 5 min


def _servicio(session: Session) -> ServicioEntregas:
    return ServicioEntregas(
        NotificacionRepo(session),
        EquipoRepo(session),
        CallbackRepo(session),
        ResolutorDnsSistema(),
        ClienteWebhookHttpx(),
    )


def entregar(notificacion_id: UUID) -> ResultadoEntrega:
    with Session(get_engine()) as session, session.begin():
        return _servicio(session).entregar(notificacion_id)


def reintentar_entregas(limite: int = _LOTE_ENTREGA) -> int:
    """Entrega las pendientes vencidas, una transacción por cada una; devuelve las entregadas."""
    entregadas = 0
    vistas: set[UUID] = set()
    while len(vistas) < limite:
        with Session(get_engine()) as session, session.begin():
            id = NotificacionRepo(session).tomar_pendiente_entrega(datetime.now(UTC), vistas)
            if id is None:
                break
            vistas.add(id)
            try:
                with session.begin_nested():  # una fila con error no frena al resto
                    resultado = _servicio(session).entregar(id)
            except Exception:
                logger.exception("Error inesperado al entregar la notificación %s", id)
                continue
            if resultado == ResultadoEntrega.ENTREGADA:
                entregadas += 1
    return entregadas

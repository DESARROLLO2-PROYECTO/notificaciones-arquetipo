from datetime import UTC, datetime
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.domain.errores import NoEncontrado
from app.domain.notificacion_service import ServicioNotificaciones
from tests.unit.test_listar_notificaciones import hacer_notificacion

EQUIPO_DUEÑO = 2
OTRO_EQUIPO = 3


@pytest.fixture
def escenario():
    notificacion = hacer_notificacion(equipo_destino_id=EQUIPO_DUEÑO)
    uow = MagicMock()
    uow.__enter__.return_value = uow
    uow.notificaciones.obtener.return_value = notificacion
    servicio = ServicioNotificaciones(lambda: uow, publicador=MagicMock())
    return servicio, uow, notificacion


@pytest.mark.parametrize("equipo", [EQUIPO_DUEÑO, None], ids=["dueno", "administracion"])
def test_marca_como_leida_y_confirma(escenario, equipo):
    servicio, uow, notificacion = escenario
    antes = datetime.now(UTC)

    servicio.marcar_leida(notificacion.id, equipo)

    uow.notificaciones.obtener.assert_called_once_with(notificacion.id)
    uow.notificaciones.marcar_leida.assert_called_once()
    id_guardado, fecha = uow.notificaciones.marcar_leida.call_args.args
    assert id_guardado == notificacion.id
    assert fecha.tzinfo is UTC
    assert antes <= fecha <= datetime.now(UTC)
    uow.commit.assert_called_once_with()


def test_id_inexistente_no_modifica(escenario):
    servicio, uow, _ = escenario
    uow.notificaciones.obtener.return_value = None

    with pytest.raises(NoEncontrado, match="^Notificación no encontrada$"):
        servicio.marcar_leida(uuid4(), EQUIPO_DUEÑO)

    uow.notificaciones.marcar_leida.assert_not_called()
    uow.commit.assert_not_called()


def test_otro_equipo_no_modifica(escenario):
    servicio, uow, notificacion = escenario

    with pytest.raises(NoEncontrado, match="^Notificación no encontrada$"):
        servicio.marcar_leida(notificacion.id, OTRO_EQUIPO)

    uow.notificaciones.marcar_leida.assert_not_called()
    uow.commit.assert_not_called()


def test_fallo_al_guardar_se_propaga_sin_confirmar(escenario):
    servicio, uow, notificacion = escenario
    uow.notificaciones.marcar_leida.side_effect = RuntimeError("Error de base de datos")

    with pytest.raises(RuntimeError, match="^Error de base de datos$"):
        servicio.marcar_leida(notificacion.id, EQUIPO_DUEÑO)

    uow.commit.assert_not_called()

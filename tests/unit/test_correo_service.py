import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, create_autospec

import pytest

from app.domain import puertos
from app.domain.correo_service import ServicioCorreo
from app.domain.errores import ErrorEnvioCorreo

AHORA = datetime(2026, 12, 4, 3, 5, tzinfo=UTC)
PRODUCTO = {"productoId": "INS-001", "nombre": "Acero", "stockActual": 0, "stockMinimo": 10}
DESTINATARIO = puertos.DestinatarioCorreo(1, "Ana", "ana@example.com")


@pytest.fixture
def servicio():
    uow = MagicMock(spec=puertos.UnitOfWork)
    uow.__enter__.return_value = uow
    uow.notificaciones = create_autospec(puertos.NotificacionRepository)
    uow.destinatarios = create_autospec(puertos.DestinatarioRepository)
    uow.envios_correo = create_autospec(puertos.EnvioCorreoRepository)
    uow.destinatarios.activos_por_tipo.return_value = [DESTINATARIO]
    enviador = create_autospec(puertos.EnviadorCorreo)
    return ServicioCorreo(lambda: uow, enviador, lambda: AHORA), uow, enviador


def notificacion(tipo="STOCK_BAJO_INSUMO", payload=PRODUCTO):
    return puertos.Notificacion(tipo, 1, 1, creada_at=AHORA, payload=payload)


def test_agenda_solo_las_suscripciones_activas_del_tipo(servicio):
    correo, uow, _ = servicio
    registro = notificacion()

    assert correo.programar(uow, registro) == 1
    uow.destinatarios.activos_por_tipo.assert_called_once_with(registro.tipo)
    uow.envios_correo.programar.assert_called_once_with(registro.id, [DESTINATARIO], AHORA)


def test_sin_destinatarios_deja_log_y_omite_el_envio(servicio, caplog):
    correo, uow, enviador = servicio
    registro = notificacion()
    uow.destinatarios.activos_por_tipo.return_value = []
    caplog.set_level(logging.INFO, logger="notificaciones")

    correo.enviar_nueva(registro, correo.programar(uow, registro))

    assert (
        f"Sin destinatarios registrados para el tipo {registro.tipo}, "
        f"no se envió la notificación {registro.id}"
    ) in caplog.messages
    enviador.enviar.assert_not_called()


@pytest.mark.parametrize(
    ("tipo", "payload", "asunto", "detalles"),
    [
        (
            "STOCK_BAJO_INSUMO",
            PRODUCTO,
            "Alerta de stock bajo - INS-001",
            (
                "Código del artículo: INS-001",
                "Nombre del artículo: Acero",
                "Existencia actual: 0",
                "Mínimo: 10",
            ),
        ),
        (
            "STOCK_BAJO_PRODUCTO",
            {**PRODUCTO, "productoId": "X" * 120},
            ("Alerta de stock bajo - " + "X" * 120)[:100],
            (
                "Código del artículo: " + "X" * 120,
                "Nombre del artículo: Acero",
                "Existencia actual: 0",
                "Mínimo: 10",
            ),
        ),
        (
            "STOCK_BAJO_INSUMO",
            {**PRODUCTO, "stockActual": 4.1235, "stockMinimo": 10.5},
            "Alerta de stock bajo - INS-001",
            (
                "Código del artículo: INS-001",
                "Nombre del artículo: Acero",
                "Existencia actual: 4.1235",
                "Mínimo: 10.5",
            ),
        ),
        (
            "CONDICION_URGENTE",
            {"codigoCondicion": "PARADA", "descripcion": "Motor detenido"},
            "Condición urgente - PARADA",
            ("Código de la condición: PARADA", "Descripción: Motor detenido"),
        ),
        (
            "ACUMULACION_PEDIDOS",
            {"cantidadPedidos": 42, "umbral": 30},
            "Acumulación de pedidos",
            ("Cantidad de pedidos: 42", "Umbral: 30"),
        ),
    ],
)
def test_cuerpo_asunto_y_confirmacion_por_tipo(servicio, caplog, tipo, payload, asunto, detalles):
    correo, uow, enviador = servicio
    registro = notificacion(tipo, payload)
    pendiente = puertos.EnvioCorreo(registro.id, DESTINATARIO, 0)
    uow.notificaciones.obtener.return_value = registro
    uow.envios_correo.tomar_pendiente.side_effect = [pendiente, None]
    caplog.set_level(logging.INFO, logger="notificaciones")

    assert correo.reintentar() == 1

    mensaje = enviador.enviar.call_args.args[0]
    assert mensaje.destinatario == DESTINATARIO.correo
    assert mensaje.asunto == asunto and len(mensaje.asunto) <= 100
    assert mensaje.cuerpo.splitlines() == [
        "Destinatario: Ana",
        f"Tipo de notificación: {tipo}",
        *detalles,
        "Fecha y hora (Colombia): 03/12/2026 22:05",
        f"Identificador de la notificación: {registro.id}",
    ]
    assert len(str(registro.id)) == 36
    uow.envios_correo.guardar_resultado.assert_called_once_with(
        pendiente, intentos=1, enviado_at=AHORA
    )
    uow.commit.assert_called_once_with()
    assert f"Correo de la notificación {registro.id} enviado correctamente" in caplog.messages


@pytest.mark.parametrize(
    ("registro", "destinatario"),
    [
        (None, DESTINATARIO),
        (notificacion(payload=None), DESTINATARIO),
        (notificacion(payload={"productoId": "A"}), DESTINATARIO),
        (notificacion(payload={**PRODUCTO, "stockMinimo": True}), DESTINATARIO),
        (notificacion(payload={**PRODUCTO, "stockActual": float("nan")}), DESTINATARIO),
        (replace(notificacion(), creada_at=AHORA.replace(tzinfo=None)), DESTINATARIO),
        (replace(notificacion(), id="id inválido"), DESTINATARIO),
        (notificacion(tipo="OTRO"), DESTINATARIO),
        (notificacion(), replace(DESTINATARIO, nombre="  ")),
        (notificacion(), replace(DESTINATARIO, correo="a" * 250 + "@example.com")),
        (notificacion(), replace(DESTINATARIO, correo="sin-arroba")),
    ],
)
def test_datos_invalidos_se_descartan_sin_enviar(servicio, caplog, registro, destinatario):
    correo, uow, enviador = servicio
    referencia = notificacion()
    pendiente = puertos.EnvioCorreo(referencia.id, destinatario, 0)
    uow.notificaciones.obtener.return_value = registro
    uow.envios_correo.tomar_pendiente.return_value = pendiente

    correo.enviar_nueva(referencia, 1)

    uow.envios_correo.tomar_pendiente.assert_called_once_with(AHORA, referencia.id)
    uow.envios_correo.guardar_resultado.assert_called_once_with(pendiente, intentos=0)
    enviador.enviar.assert_not_called()
    assert f"Datos incompletos, no se envió la notificación {referencia.id}" in caplog.messages


def test_fallos_se_agendan_y_el_tercero_es_definitivo(servicio, caplog):
    correo, uow, enviador = servicio
    registro = notificacion()
    uow.notificaciones.obtener.return_value = registro
    enviador.enviar.side_effect = ErrorEnvioCorreo("rechazado")
    pendientes = [puertos.EnvioCorreo(registro.id, DESTINATARIO, n) for n in range(3)]

    for pendiente in pendientes:
        uow.envios_correo.tomar_pendiente.return_value = pendiente
        correo.enviar_nueva(registro, 1)

    guardados = uow.envios_correo.guardar_resultado.call_args_list
    for indice in range(2):
        assert guardados[indice].args == (pendientes[indice],)
        assert guardados[indice].kwargs == {
            "intentos": indice + 1,
            "proximo_intento_at": AHORA + timedelta(minutes=5),
        }
    assert guardados[2].args == (pendientes[2],)
    assert guardados[2].kwargs == {"intentos": 3, "fallido": True}
    assert (
        len({llamada.args[0].clave_idempotencia for llamada in enviador.enviar.call_args_list}) == 1
    )
    mensaje = f"No fue posible enviar el correo de la notificación {registro.id}, se reintentará"
    assert caplog.messages.count(mensaje) == 2
    assert f"Correo de la notificación {registro.id} no enviado tras 3 intentos" in caplog.messages


def test_planificador_puede_detenerse_entre_envios(servicio):
    correo, uow, _ = servicio

    assert correo.reintentar(lambda: True) == 0
    uow.envios_correo.tomar_pendiente.assert_not_called()
    uow.envios_correo.tomar_pendiente.return_value = None
    assert correo.reintentar(lambda: False) == 0

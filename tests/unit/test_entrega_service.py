import hashlib
import hmac
import json
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.domain.entrega_service import (
    ResultadoEntrega,
    ServicioEntregas,
    firmar,
    formatear_fecha,
)
from app.domain.errores import ErrorDominio, ErrorEntrega, NoEncontrado
from app.domain.puertos import (
    Callback,
    CallbackRepository,
    ClienteWebhook,
    Equipo,
    EquipoRepository,
    Notificacion,
    NotificacionRepository,
)

AHORA = datetime(2026, 12, 2, 15, 0, 5, 123456, tzinfo=UTC)
CREADA = datetime(2026, 12, 2, 14, 30, 0, tzinfo=UTC)
URL = "https://inventario.example.com/hook"
SECRETO = "secreto-de-prueba-con-mas-de-32-caracteres"
DATOS = {"productoId": "INS-001", "nombre": "Acero 304", "stockActual": 4, "stockMinimo": 10}
EQUIPOS = {
    1: Equipo(id=1, nombre="inventario", es_admin=False),
    2: Equipo(id=2, nombre="fabricacion", es_admin=False),
}


class Resolutor:
    def __init__(self, direcciones=("93.184.216.34",)):
        self.direcciones = list(direcciones)

    def resolver(self, nombre):
        return self.direcciones


def notificacion(**cambios):
    base = Notificacion(
        tipo="STOCK_BAJO_INSUMO",
        creada_at=CREADA,
        equipo_emisor_id=1,
        equipo_destino_id=1,
        payload=DATOS,
        publicada_at=CREADA,
    )
    return replace(base, **cambios)


def callback(**cambios):
    base = Callback(id=1, equipo_id=1, url=URL, secreto=SECRETO, activo=True, actualizado_at=CREADA)
    return replace(base, **cambios)


@pytest.fixture
def piezas():
    notificaciones = Mock(spec=NotificacionRepository)
    notificaciones.obtener_para_entrega.return_value = notificacion()
    notificaciones.registrar_fallo_entrega.side_effect = lambda id, error, proximo: 1
    equipos = Mock(spec=EquipoRepository)
    equipos.obtener.side_effect = EQUIPOS.get
    callbacks = Mock(spec=CallbackRepository)
    callbacks.obtener_por_equipo.return_value = callback()
    cliente = Mock(spec=ClienteWebhook)
    cliente.enviar.return_value = 200
    servicio = ServicioEntregas(
        notificaciones, equipos, callbacks, Resolutor(), cliente, ahora=lambda: AHORA
    )
    return servicio, notificaciones, callbacks, cliente


def entregar(servicio, n=None):
    return servicio.entregar((n or notificacion()).id)


def test_una_respuesta_2xx_marca_la_notificacion_entregada(piezas, caplog):
    servicio, notificaciones, _, cliente = piezas
    n = notificacion()
    notificaciones.obtener_para_entrega.return_value = n
    caplog.set_level(logging.INFO, logger="notificaciones")

    for codigo in (200, 201, 204, 299):
        cliente.enviar.return_value = codigo
        assert servicio.entregar(n.id) == ResultadoEntrega.ENTREGADA

    notificaciones.marcar_entregada.assert_called_with(n.id, AHORA)
    notificaciones.registrar_fallo_entrega.assert_not_called()
    assert f"Notificación {n.id} entregada correctamente" in caplog.messages


def test_el_post_lleva_el_cuerpo_los_headers_y_una_firma_que_el_destino_puede_verificar(piezas):
    servicio, notificaciones, _, cliente = piezas
    n = notificacion()
    notificaciones.obtener_para_entrega.return_value = n

    servicio.entregar(n.id)

    url, cuerpo, cabeceras, timeout = cliente.enviar.call_args.args
    assert url == URL and timeout == 10.0
    assert json.loads(cuerpo) == {
        "id": str(n.id),
        "tipo": "STOCK_BAJO_INSUMO",
        "equipoEmisor": "inventario",
        "equipoDestino": "inventario",
        "fechaRegistro": "2026-12-02T14:30:00Z",
        "mensaje": "[STOCK_BAJO_INSUMO] Acero 304 (INS-001): stock actual 4, mínimo 10",
        "datos": DATOS,
    }
    assert cabeceras["Content-Type"] == "application/json"
    assert cabeceras["X-Notification-Id"] == str(n.id)
    assert cabeceras["X-Timestamp"] == "2026-12-02T15:00:05Z"
    # verificación independiente, tal como la documenta docs/api/README.md
    esperada = hmac.new(
        SECRETO.encode(), cabeceras["X-Timestamp"].encode() + b"." + cuerpo, hashlib.sha256
    )
    assert hmac.compare_digest(esperada.hexdigest(), cabeceras["X-Signature"])


def test_el_cuerpo_conserva_los_caracteres_no_ascii(piezas):
    servicio, notificaciones, _, cliente = piezas
    datos = {**DATOS, "nombre": "Acero ñandú"}
    n = notificacion(payload=datos)
    notificaciones.obtener_para_entrega.return_value = n

    servicio.entregar(n.id)

    cuerpo = cliente.enviar.call_args.args[1]
    assert "ñandú".encode() in cuerpo


def test_una_condicion_urgente_va_a_su_equipo_destino(piezas):
    servicio, notificaciones, callbacks, cliente = piezas
    datos = {"codigoCondicion": "C-1", "descripcion": "Línea detenida"}
    n = notificacion(
        tipo="CONDICION_URGENTE", equipo_emisor_id=2, equipo_destino_id=2, payload=datos
    )
    notificaciones.obtener_para_entrega.return_value = n

    servicio.entregar(n.id)

    callbacks.obtener_por_equipo.assert_called_once_with(2)
    cuerpo = json.loads(cliente.enviar.call_args.args[1])
    assert cuerpo["equipoDestino"] == "fabricacion"
    assert cuerpo["mensaje"] == "[CONDICION_URGENTE] C-1: Línea detenida"


def test_firmar_cambia_si_cambia_el_secreto_el_timestamp_o_el_cuerpo():
    base = firmar("a" * 32, "2026-12-02T15:00:05Z", b"{}")

    assert len(base) == 64 and int(base, 16) >= 0
    assert firmar("b" * 32, "2026-12-02T15:00:05Z", b"{}") != base
    assert firmar("a" * 32, "2026-12-02T15:00:06Z", b"{}") != base
    assert firmar("a" * 32, "2026-12-02T15:00:05Z", b"{ }") != base


def test_formatear_fecha_convierte_a_utc_y_quita_las_fracciones():
    local = datetime(2026, 12, 2, 10, 0, 5, 999, tzinfo=timezone_menos_cinco())

    assert formatear_fecha(local) == "2026-12-02T15:00:05Z"


def timezone_menos_cinco():
    from datetime import timezone

    return timezone(timedelta(hours=-5))


@pytest.mark.parametrize("codigo", [301, 302, 400, 401, 404, 409, 422, 500, 503])
def test_un_codigo_distinto_de_2xx_suma_un_intento_y_agenda_a_5_minutos(piezas, caplog, codigo):
    servicio, notificaciones, _, cliente = piezas
    n = notificacion(intentos_entrega=0)
    notificaciones.obtener_para_entrega.return_value = n
    cliente.enviar.return_value = codigo
    caplog.set_level(logging.INFO, logger="notificaciones")

    assert servicio.entregar(n.id) == ResultadoEntrega.REINTENTARA

    notificaciones.registrar_fallo_entrega.assert_called_once_with(
        n.id, f"el destino respondió {codigo}", AHORA + timedelta(minutes=5)
    )
    notificaciones.marcar_entregada.assert_not_called()
    assert (
        f"No fue posible entregar la notificación {n.id} (el destino respondió {codigo}), "
        "se reintentará" in caplog.messages
    )


@pytest.mark.parametrize(
    "motivo", ["el destino no respondió a tiempo", "no fue posible conectarse"]
)
def test_un_error_de_conexion_o_de_tiempo_se_trata_como_fallo(piezas, motivo):
    servicio, notificaciones, _, cliente = piezas
    n = notificacion()
    notificaciones.obtener_para_entrega.return_value = n
    cliente.enviar.side_effect = ErrorEntrega(motivo)

    assert servicio.entregar(n.id) == ResultadoEntrega.REINTENTARA

    assert notificaciones.registrar_fallo_entrega.call_args.args[1] == motivo


def test_una_url_que_ya_no_es_publica_no_se_llama_y_cuenta_como_fallo(piezas):
    servicio, notificaciones, callbacks, cliente = piezas
    n = notificacion()
    notificaciones.obtener_para_entrega.return_value = n
    callbacks.obtener_por_equipo.return_value = callback(url="https://127.0.0.1/hook")

    assert servicio.entregar(n.id) == ResultadoEntrega.REINTENTARA

    cliente.enviar.assert_not_called()
    assert (
        notificaciones.registrar_fallo_entrega.call_args.args[1]
        == "la URL del callback ya no es válida"
    )


def test_un_nombre_que_ahora_resuelve_a_una_direccion_privada_no_se_llama(piezas):
    _, notificaciones, callbacks, cliente = piezas
    servicio = ServicioEntregas(
        notificaciones, Mock(spec=EquipoRepository, obtener=EQUIPOS.get), callbacks,
        Resolutor(["10.0.0.9"]), cliente, ahora=lambda: AHORA,
    )  # fmt: skip
    n = notificacion()
    notificaciones.obtener_para_entrega.return_value = n

    assert servicio.entregar(n.id) == ResultadoEntrega.REINTENTARA

    cliente.enviar.assert_not_called()


def test_el_tercer_intento_fallido_deja_la_notificacion_en_entrega_fallida(piezas, caplog):
    servicio, notificaciones, _, cliente = piezas
    n = notificacion(intentos_entrega=2)
    notificaciones.obtener_para_entrega.return_value = n
    notificaciones.registrar_fallo_entrega.side_effect = lambda id, error, proximo: 3
    cliente.enviar.return_value = 500
    caplog.set_level(logging.INFO, logger="notificaciones")

    assert servicio.entregar(n.id) == ResultadoEntrega.ENTREGA_FALLIDA

    notificaciones.registrar_fallo_entrega.assert_called_once_with(
        n.id, "el destino respondió 500", None
    )
    assert f"Notificación {n.id} no entregada tras 3 intentos" in caplog.messages
    assert not any("se reintentará" in m for m in caplog.messages)


def test_el_segundo_intento_fallido_todavia_agenda_otro(piezas):
    servicio, notificaciones, _, cliente = piezas
    n = notificacion(intentos_entrega=1)
    notificaciones.obtener_para_entrega.return_value = n
    cliente.enviar.return_value = 500

    assert servicio.entregar(n.id) == ResultadoEntrega.REINTENTARA

    assert notificaciones.registrar_fallo_entrega.call_args.args[2] == AHORA + timedelta(minutes=5)


def test_una_notificacion_con_los_intentos_agotados_no_se_vuelve_a_enviar(piezas):
    servicio, notificaciones, _, cliente = piezas
    n = notificacion(intentos_entrega=3)
    notificaciones.obtener_para_entrega.return_value = n

    assert servicio.entregar(n.id) == ResultadoEntrega.ENTREGA_FALLIDA

    cliente.enviar.assert_not_called()
    notificaciones.registrar_fallo_entrega.assert_not_called()


@pytest.mark.parametrize("estado", ["sin_callback", "desactivado"])
def test_sin_callback_o_desactivado_queda_pendiente_sin_contar_intentos(piezas, caplog, estado):
    servicio, notificaciones, callbacks, cliente = piezas
    n = notificacion(intentos_entrega=1)
    notificaciones.obtener_para_entrega.return_value = n
    callbacks.obtener_por_equipo.return_value = (
        None if estado == "sin_callback" else callback(activo=False)
    )
    caplog.set_level(logging.INFO, logger="notificaciones")

    assert servicio.entregar(n.id) == ResultadoEntrega.SIN_CALLBACK

    cliente.enviar.assert_not_called()
    notificaciones.registrar_fallo_entrega.assert_not_called()
    notificaciones.marcar_entregada.assert_not_called()
    assert (
        f"Destino inventario sin callback, la notificación {n.id} queda pendiente"
        in caplog.messages
    )


def test_una_notificacion_ya_entregada_no_se_reenvia(piezas):
    servicio, notificaciones, _, cliente = piezas
    notificaciones.obtener_para_entrega.return_value = notificacion(entregada_at=AHORA)

    assert entregar(servicio) == ResultadoEntrega.YA_ENTREGADA

    cliente.enviar.assert_not_called()
    notificaciones.marcar_entregada.assert_not_called()


def test_una_notificacion_inexistente_se_ignora(piezas):
    servicio, notificaciones, _, cliente = piezas
    notificaciones.obtener_para_entrega.return_value = None

    assert servicio.entregar(uuid4()) == ResultadoEntrega.NO_ENCONTRADA

    cliente.enviar.assert_not_called()


def test_el_secreto_y_el_cuerpo_de_la_respuesta_nunca_se_escriben_en_el_log(piezas, caplog):
    servicio, notificaciones, _, cliente = piezas
    n = notificacion()
    notificaciones.obtener_para_entrega.return_value = n
    caplog.set_level(logging.DEBUG)

    for codigo in (500, 200):
        cliente.enviar.return_value = codigo
        servicio.entregar(n.id)

    assert SECRETO not in caplog.text


def test_una_notificacion_sin_equipos_es_un_error(piezas):
    servicio, notificaciones, _, _ = piezas
    notificaciones.obtener_para_entrega.return_value = notificacion(equipo_destino_id=None)

    with pytest.raises(ErrorDominio, match="sin equipos|no tiene equipos"):
        entregar(servicio)


def test_un_equipo_que_no_existe_es_un_error(piezas):
    servicio, notificaciones, _, _ = piezas
    notificaciones.obtener_para_entrega.return_value = notificacion(equipo_destino_id=99)

    with pytest.raises(NoEncontrado):
        entregar(servicio)


def test_una_notificacion_sin_datos_en_el_payload_falla_sin_enviar(piezas):
    servicio, notificaciones, _, cliente = piezas
    notificaciones.obtener_para_entrega.return_value = notificacion(payload=["a"])

    with pytest.raises(KeyError):
        entregar(servicio)

    cliente.enviar.assert_not_called()

"""HU-NOT-17: entrega de una notificación publicada al callback del equipo destino.

El worker llama a `ServicioEntregas.entregar` dentro de una transacción: la fila de la
notificación queda bloqueada hasta el commit, así dos workers nunca envían la misma a la vez.
La entrega es *al menos una vez*: si el destino confirma tarde o el proceso muere tras el POST,
se repite, y por eso el destino debe ignorar repetidas con `X-Notification-Id`.
"""

import hashlib
import hmac
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.domain.errores import ErrorDominio, ErrorEntrega, NoEncontrado, UrlCallbackInvalida
from app.domain.notificacion_service import armar_mensaje
from app.domain.puertos import (
    ESPERA_REINTENTO_ENTREGA,
    MAX_INTENTOS_ENTREGA,
    TIMEOUT_ENTREGA_S,
    CallbackRepository,
    ClienteWebhook,
    EquipoRepository,
    Notificacion,
    NotificacionRepository,
    ResolutorDns,
)
from app.domain.url_callback import validar_url_callback

logger = logging.getLogger("notificaciones")


class ResultadoEntrega(StrEnum):
    ENTREGADA = "ENTREGADA"
    REINTENTARA = "REINTENTARA"  # falló; queda agendado el siguiente intento
    ENTREGA_FALLIDA = "ENTREGA_FALLIDA"  # se agotaron los intentos
    SIN_CALLBACK = "SIN_CALLBACK"  # pendiente, sin contar intentos
    YA_ENTREGADA = "YA_ENTREGADA"  # no se reenvía
    NO_ENCONTRADA = "NO_ENCONTRADA"


def formatear_fecha(fecha: datetime) -> str:
    """UTC ISO 8601 con segundos y Z: el formato de X-Timestamp y de fechaRegistro."""
    return fecha.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def firmar(secreto: str, timestamp: str, cuerpo: bytes) -> str:
    """HMAC SHA-256 hexadecimal de `<timestamp>.<cuerpo>` con el secreto del callback."""
    mensaje = timestamp.encode() + b"." + cuerpo
    return hmac.new(secreto.encode(), mensaje, hashlib.sha256).hexdigest()


class ServicioEntregas:
    def __init__(
        self,
        notificaciones: NotificacionRepository,
        equipos: EquipoRepository,
        callbacks: CallbackRepository,
        resolutor: ResolutorDns,
        cliente: ClienteWebhook,
        ahora: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._notificaciones = notificaciones
        self._equipos = equipos
        self._callbacks = callbacks
        self._resolutor = resolutor
        self._cliente = cliente
        self._ahora = ahora

    def entregar(self, notificacion_id: UUID) -> ResultadoEntrega:
        notificacion = self._notificaciones.obtener_para_entrega(notificacion_id)
        if notificacion is None:
            return ResultadoEntrega.NO_ENCONTRADA
        if notificacion.entregada_at is not None:
            return ResultadoEntrega.YA_ENTREGADA
        if notificacion.intentos_entrega >= MAX_INTENTOS_ENTREGA:
            return ResultadoEntrega.ENTREGA_FALLIDA

        emisor_id, destino_id = notificacion.equipo_emisor_id, notificacion.equipo_destino_id
        if emisor_id is None or destino_id is None:
            raise ErrorDominio(f"La notificación {notificacion.id} no tiene equipos asociados")
        destino = self._nombre(destino_id)
        callback = self._callbacks.obtener_por_equipo(destino_id)
        if callback is None or not callback.activo:
            logger.info(
                "Destino %s sin callback, la notificación %s queda pendiente",
                destino,
                notificacion.id,
            )
            return ResultadoEntrega.SIN_CALLBACK

        ahora = self._ahora()
        timestamp = formatear_fecha(ahora)
        cuerpo = self._cuerpo(notificacion, self._nombre(emisor_id), destino)
        cabeceras = {
            "Content-Type": "application/json",
            "X-Notification-Id": str(notificacion.id),
            "X-Timestamp": timestamp,
            "X-Signature": firmar(callback.secreto, timestamp, cuerpo),
        }
        try:
            validar_url_callback(callback.url, self._resolutor)  # puede haber dejado de ser válida
            codigo = self._cliente.enviar(callback.url, cuerpo, cabeceras, TIMEOUT_ENTREGA_S)
        except UrlCallbackInvalida:
            return self._fallo(notificacion, ahora, "la URL del callback ya no es válida")
        except ErrorEntrega as error:
            return self._fallo(notificacion, ahora, error.mensaje)

        if 200 <= codigo < 300:
            self._notificaciones.marcar_entregada(notificacion.id, ahora)
            logger.info("Notificación %s entregada correctamente", notificacion.id)
            return ResultadoEntrega.ENTREGADA
        return self._fallo(notificacion, ahora, f"el destino respondió {codigo}")

    def _fallo(self, notificacion: Notificacion, ahora: datetime, motivo: str) -> ResultadoEntrega:
        agotada = notificacion.intentos_entrega + 1 >= MAX_INTENTOS_ENTREGA
        proximo = None if agotada else ahora + ESPERA_REINTENTO_ENTREGA
        intentos = self._notificaciones.registrar_fallo_entrega(notificacion.id, motivo, proximo)
        if agotada:
            logger.warning(
                "Notificación %s no entregada tras %d intentos", notificacion.id, intentos
            )
            return ResultadoEntrega.ENTREGA_FALLIDA
        logger.warning(
            "No fue posible entregar la notificación %s (%s), se reintentará",
            notificacion.id,
            motivo,
        )
        return ResultadoEntrega.REINTENTARA

    def _nombre(self, equipo_id: int) -> str:
        equipo = self._equipos.obtener(equipo_id)
        if equipo is None:
            raise NoEncontrado(f"Equipo {equipo_id} no encontrado")
        return equipo.nombre

    @staticmethod
    def _cuerpo(notificacion: Notificacion, emisor: str, destino: str) -> bytes:
        datos: dict[str, Any] = (
            notificacion.payload if isinstance(notificacion.payload, dict) else {}
        )
        cuerpo = {
            "id": str(notificacion.id),
            "tipo": notificacion.tipo,
            "equipoEmisor": emisor,
            "equipoDestino": destino,
            "fechaRegistro": formatear_fecha(notificacion.creada_at),
            "mensaje": armar_mensaje(notificacion.tipo, datos),
            "datos": datos,
        }
        return json.dumps(cuerpo, ensure_ascii=False, separators=(",", ":")).encode()

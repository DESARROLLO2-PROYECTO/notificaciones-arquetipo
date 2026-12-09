import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from math import isfinite
from uuid import UUID, uuid5

from email_validator import validate_email

from app.domain.errores import ErrorEnvioCorreo
from app.domain.puertos import (
    CorreoNotificacion,
    EnviadorCorreo,
    EnvioCorreo,
    Notificacion,
    UnitOfWork,
)

logger = logging.getLogger("notificaciones")

_HORA_COLOMBIA = timezone(timedelta(hours=-5))
_REINTENTO = timedelta(minutes=5)
_MAX_INTENTOS = 3
_LOTE_CICLO = 50

_STOCK = (
    "Alerta de stock bajo - {productoId}",
    (
        ("productoId", "Código del artículo"),
        ("nombre", "Nombre del artículo"),
        ("stockActual", "Existencia actual"),
        ("stockMinimo", "Mínimo"),
    ),
)
_FORMATOS = {
    "STOCK_BAJO_INSUMO": _STOCK,
    "STOCK_BAJO_PRODUCTO": _STOCK,
    "CONDICION_URGENTE": (
        "Condición urgente - {codigoCondicion}",
        (("codigoCondicion", "Código de la condición"), ("descripcion", "Descripción")),
    ),
    "ACUMULACION_PEDIDOS": (
        "Acumulación de pedidos",
        (("cantidadPedidos", "Cantidad de pedidos"), ("umbral", "Umbral")),
    ),
}


def _armar_correo(notificacion: Notificacion | None, envio: EnvioCorreo) -> CorreoNotificacion:
    if (
        notificacion is None
        or not isinstance(notificacion.payload, dict)
        or notificacion.creada_at.utcoffset() is None
        or not isinstance(notificacion.id, UUID)
    ):
        raise ValueError("Notificación incompleta")

    destinatario = envio.destinatario
    nombre = destinatario.nombre.strip()
    if not nombre or len(destinatario.correo) > 254:
        raise ValueError("Destinatario inválido")
    direccion = validate_email(destinatario.correo, check_deliverability=False).normalized

    asunto, campos = _FORMATOS[notificacion.tipo]
    valores: dict[str, str] = {}
    for clave, _ in campos:
        valor = notificacion.payload.get(clave)
        if isinstance(valor, str) and valor.strip():
            valores[clave] = valor.strip()
        elif type(valor) is int or (
            clave in ("stockActual", "stockMinimo") and type(valor) is float and isfinite(valor)
        ):
            valores[clave] = str(valor)
        else:
            raise ValueError(f"Campo incompleto: {clave}")

    fecha = notificacion.creada_at.astimezone(_HORA_COLOMBIA).strftime("%d/%m/%Y %H:%M")
    asunto = " ".join(asunto.format_map(valores).splitlines())[:100]
    cuerpo = "\n".join(
        [
            f"Destinatario: {nombre}",
            f"Tipo de notificación: {notificacion.tipo}",
            *(f"{etiqueta}: {valores[clave]}" for clave, etiqueta in campos),
            f"Fecha y hora (Colombia): {fecha}",
            f"Identificador de la notificación: {notificacion.id}",
        ]
    )
    return CorreoNotificacion(
        direccion, nombre, asunto, cuerpo, uuid5(notificacion.id, str(destinatario.id))
    )


class ServicioCorreo:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        enviador: EnviadorCorreo,
        reloj: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._uow_factory = uow_factory
        self._enviador = enviador
        self._reloj = reloj

    def programar(self, uow: UnitOfWork, notificacion: Notificacion) -> int:
        destinatarios = uow.destinatarios.activos_por_tipo(notificacion.tipo)
        uow.envios_correo.programar(notificacion.id, destinatarios, notificacion.creada_at)
        return len(destinatarios)

    def enviar_nueva(self, notificacion: Notificacion, destinatarios: int) -> None:
        if not destinatarios:
            logger.info(
                "Sin destinatarios registrados para el tipo %s, no se envió la notificación %s",
                notificacion.tipo,
                notificacion.id,
            )
            return
        self._procesar(destinatarios, notificacion.id)

    def reintentar(self, detener: Callable[[], bool] | None = None) -> int:
        return self._procesar(_LOTE_CICLO, detener=detener)

    def _procesar(
        self,
        limite: int,
        notificacion_id: UUID | None = None,
        *,
        detener: Callable[[], bool] | None = None,
    ) -> int:
        hasta = self._reloj()
        enviados = 0
        for _ in range(limite):
            if detener is not None and detener():
                break
            with self._uow_factory() as uow:
                envio = uow.envios_correo.tomar_pendiente(hasta, notificacion_id)
                if envio is None:
                    break
                enviado, mensaje = self._intentar(uow, envio)
                uow.commit()
            enviados += enviado
            logger.log(logging.INFO if enviado else logging.WARNING, mensaje, envio.notificacion_id)
        return enviados

    def _intentar(self, uow: UnitOfWork, envio: EnvioCorreo) -> tuple[bool, str]:
        notificacion = uow.notificaciones.obtener(envio.notificacion_id)
        try:
            correo = _armar_correo(notificacion, envio)
        except (ValueError, KeyError):
            uow.envios_correo.guardar_resultado(envio, intentos=envio.intentos)
            return False, "Datos incompletos, no se envió la notificación %s"

        intentos = envio.intentos + 1
        try:
            self._enviador.enviar(correo)
        except ErrorEnvioCorreo:
            if intentos == _MAX_INTENTOS:
                uow.envios_correo.guardar_resultado(envio, intentos=intentos, fallido=True)
                return False, "Correo de la notificación %s no enviado tras 3 intentos"
            uow.envios_correo.guardar_resultado(
                envio, intentos=intentos, proximo_intento_at=self._reloj() + _REINTENTO
            )
            return False, "No fue posible enviar el correo de la notificación %s, se reintentará"

        uow.envios_correo.guardar_resultado(envio, intentos=intentos, enviado_at=self._reloj())
        return True, "Correo de la notificación %s enviado correctamente"

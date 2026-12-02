"""HU-NOT-16: cada equipo administra la URL donde recibe sus notificaciones."""

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from app.domain.autenticacion_service import Identidad
from app.domain.errores import CallbackNoRegistrado, RolCallbackInvalido
from app.domain.puertos import Callback, CallbackRepository, EquipoRepository, ResolutorDns
from app.domain.url_callback import validar_url_callback

ROL_ADMINISTRACION = "notificaciones"
MENSAJE_ROL = "Debe indicar el rol (inventario o fabricacion) al que pertenece el callback"


@dataclass(frozen=True)
class CallbackGuardado:
    callback: Callback
    secreto: str | None  # solo al crear o al regenerar: no se vuelve a mostrar
    creado: bool


def _nuevo_secreto() -> str:
    return secrets.token_urlsafe(32)  # 43 caracteres, de 256 bits al azar


class ServicioCallbacks:
    def __init__(
        self, callbacks: CallbackRepository, equipos: EquipoRepository, resolutor: ResolutorDns
    ) -> None:
        self._callbacks = callbacks
        self._equipos = equipos
        self._resolutor = resolutor

    def guardar(
        self, identidad: Identidad, rol: str | None, url: str, regenerar_secreto: bool
    ) -> CallbackGuardado:
        equipo_id = self._equipo_del_callback(identidad, rol)
        validar_url_callback(url, self._resolutor)
        ahora = datetime.now(UTC)

        if self._callbacks.obtener_por_equipo(equipo_id, bloquear=True) is None:
            secreto = _nuevo_secreto()
            creado = self._callbacks.crear(equipo_id, url, secreto, ahora)
            if creado is not None:
                return CallbackGuardado(creado, secreto, creado=True)
            # Una solicitud simultánea lo creó primero: esta lo actualiza.

        secreto_nuevo = _nuevo_secreto() if regenerar_secreto else None
        actualizado = self._callbacks.actualizar(equipo_id, ahora, url=url, secreto=secreto_nuevo)
        return CallbackGuardado(actualizado, secreto_nuevo, creado=False)

    def consultar(self, identidad: Identidad, rol: str | None) -> Callback:
        callback = self._callbacks.obtener_por_equipo(self._equipo_del_callback(identidad, rol))
        if callback is None:
            raise CallbackNoRegistrado
        return callback

    def cambiar_estado(self, identidad: Identidad, rol: str | None, activo: bool) -> Callback:
        equipo_id = self._equipo_del_callback(identidad, rol)
        if self._callbacks.obtener_por_equipo(equipo_id, bloquear=True) is None:
            raise CallbackNoRegistrado
        return self._callbacks.actualizar(equipo_id, datetime.now(UTC), activo=activo)

    def _equipo_del_callback(self, identidad: Identidad, rol: str | None) -> int:
        """Un servicio administra el suyo; administración indica de cuál equipo es."""
        if identidad.rol != ROL_ADMINISTRACION:
            return identidad.equipo_id  # el campo rol no se acepta: manda el rol de la llave
        equipo = self._equipos.obtener_por_nombre(rol) if rol else None
        if equipo is None or equipo.id is None or equipo.es_admin:
            raise RolCallbackInvalido(MENSAJE_ROL)
        return equipo.id

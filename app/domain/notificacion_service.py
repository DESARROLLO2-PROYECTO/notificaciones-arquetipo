"""Caso de uso de Equipo. Sin FastAPI ni SQLAlchemy."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from app.domain import puertos
from app.domain.errores import (
    ColaNoDisponible,
    ErrorConcurrenciaAlerta,
    NoAutorizado,
    TipoNotificacionInvalido,
)
from app.domain.puertos import MAX_INTENTOS_PUBLICACION, MensajeNotificacion, ResolucionAlerta

logger = logging.getLogger("notificaciones")

_EVENTOS_RESOLUCION = ("REPUESTO", "RESUELTA")
CLAVE_UNICA = "-"  # clave de la alerta de los tipos sin campo clave


def armar_mensaje(tipo: str, datos: dict[str, Any]) -> str:
    """Texto legible de una notificación (máx. 200 caracteres); se calcula, no se guarda."""
    if tipo == "CONDICION_URGENTE":
        texto = f"[{tipo}] {datos['codigoCondicion']}: {datos['descripcion']}"
    else:
        texto = (
            f"[{tipo}] {datos['nombre']} ({datos['productoId']}): "
            f"stock actual {datos['stockActual']}, mínimo {datos['stockMinimo']}"
        )
    return texto[:200]


_LOTE_PUBLICACION = 50  # por ciclo; el resto espera al siguiente


@dataclass(frozen=True)
class ResultadoRegistro:
    notificacion_id: UUID | None  # None si no había alerta activa que resolver
    duplicada: bool
    tipo: str
    destino: str
    clave: str
    resultado_log: str


class ServicioNotificaciones:
    def __init__(
        self,
        uow_factory: Callable[[], puertos.UnitOfWork],
        publicador: puertos.Publicador,
        reintentar_entregas: Callable[[], int] | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._publicador = publicador
        self._reintentar_entregas = reintentar_entregas

    def registrar_notificacion(
        self,
        tipo_codigo: str,
        evento: str,
        datos: dict[str, Any],
        equipo_emisor_id: int | None = None,
    ) -> ResultadoRegistro:
        ahora = datetime.now(UTC)

        argumentos: dict[str, Any] = {
            "ahora": ahora,
            "evento": evento,
            "tipo_codigo": tipo_codigo,
            "datos": datos,
            "equipo_emisor_id": equipo_emisor_id,
        }
        try:
            return self._intentar_registro(**argumentos)
        except ErrorConcurrenciaAlerta:
            # Criterio 6: Dos requests llegaron al mismo tiempo sin alerta previa.
            # El otro request ganó el INSERT; leemos su alerta activa y respondemos 200.
            with self._uow_factory() as uow:
                tipo_notif = uow.tipos.obtener_por_codigo(tipo_codigo)
                if tipo_notif is None or not tipo_notif.activo:
                    raise TipoNotificacionInvalido(
                        f"Tipo '{tipo_codigo}' fuera del catálogo o inactivo."
                    ) from None
                destino = self._resolver_destino_desde_tipo(uow, tipo_notif)
                clave = self._clave_de_alerta(tipo_notif, datos)
                alerta = uow.alertas.obtener_activa(tipo_codigo, clave, ahora)
                if alerta is None:
                    # El ganador ya se resolvió (REPUESTO concurrente): un único reintento.
                    # Si vuelve a chocar, el error sube -> 500
                    return self._intentar_registro(**argumentos)
                res = ResultadoRegistro(
                    notificacion_id=alerta.notificacion_id,
                    duplicada=True,
                    tipo=tipo_codigo,
                    destino=destino,
                    clave=clave,
                    resultado_log="ALERTA_YA_ACTIVA",
                )
                self._log_resultado(res)
                return res

    def _intentar_registro(
        self,
        ahora: datetime,
        evento: str,
        tipo_codigo: str,
        datos: dict[str, Any],
        equipo_emisor_id: int | None,
    ) -> ResultadoRegistro:
        with self._uow_factory() as uow:
            tipo_notif = uow.tipos.obtener_por_codigo(tipo_codigo)
            # Si tipo de notificación no es válido
            if tipo_notif is None or not tipo_notif.activo:
                clave_rechazo = datos.get("productoId") or datos.get("codigoCondicion")
                self._log_rechazo(tipo_codigo, "desconocido", str(clave_rechazo))
                raise TipoNotificacionInvalido(
                    f"Tipo '{tipo_codigo}' fuera del catálogo o inactivo."
                )

            destino = self._resolver_destino_desde_tipo(uow, tipo_notif)
            clave = self._clave_de_alerta(tipo_notif, datos)
            if tipo_notif.equipo_emisor_id is not None and (
                tipo_notif.equipo_emisor_id != equipo_emisor_id
            ):
                self._log_rechazo(tipo_notif.codigo, destino, clave)
                raise NoAutorizado("emisor no permitido")

            if evento in _EVENTOS_RESOLUCION:
                return self._resolver_alerta(uow, ahora, tipo_notif.codigo, destino, clave)

            # Una alerta vencida y sin limpiar se cierra antes de insertar la nueva:
            # el índice único parcial solo admite una alerta sin motivo por tipo y clave.
            vencidas = uow.alertas.expirar_vencidas(ahora, tipo_notif.codigo, clave)

            # 1. Buscar alerta activa bloqueando fila si ya existe (FOR UPDATE)
            alerta = uow.alertas.obtener_activa(tipo_notif.codigo, clave, ahora)

            if alerta is not None:
                res = ResultadoRegistro(
                    notificacion_id=alerta.notificacion_id,
                    duplicada=True,
                    tipo=tipo_notif.codigo,
                    destino=destino,
                    clave=clave,
                    resultado_log="ALERTA_YA_ACTIVA",
                )
                self._log_resultado(res)
                return res

            # 2. Calcular mensaje (máx 200 chars), pero NO guardarlo en payload
            _mensaje_calculado = self._armar_mensaje(tipo_notif.codigo, datos)

            notificacion = uow.notificaciones.crear(
                puertos.Notificacion(
                    tipo=tipo_notif.codigo,
                    creada_at=ahora,
                    equipo_emisor_id=equipo_emisor_id,
                    equipo_destino_id=tipo_notif.equipo_destino_id,
                    payload=datos,  # Solo los datos recibidos, sin 'mensaje'
                )
            )

            expira_at = ahora + timedelta(minutes=tipo_notif.ttl_alerta_min)
            uow.alertas.crear(
                puertos.Alerta(
                    tipo=tipo_notif.codigo,
                    clave=clave,
                    notificacion_id=notificacion.id,
                    creada_at=ahora,
                    expira_at=expira_at,
                )
            )

            # Si hay colisión concurrente aquí, uow.commit()
            # traduce IntegrityError -> ErrorConcurrenciaAlerta
            uow.commit()

        for vencida in vencidas:
            self._log_resolucion(vencida, ResolucionAlerta.EXPIRACION)
        res = ResultadoRegistro(
            notificacion_id=notificacion.id,
            duplicada=False,
            tipo=tipo_notif.codigo,
            destino=destino,
            clave=clave,
            resultado_log="REGISTRADA",
        )
        self._log_resultado(res)
        self._publicar_nueva(notificacion.id, tipo_notif.codigo, destino)
        return res

    def _publicar_nueva(self, id: UUID, tipo: str, destino: str) -> None:
        """Publica la recién registrada; si falla, nunca cambia el resultado de la solicitud."""
        try:
            with self._uow_factory() as uow:
                logs: list[str] = []
                self._publicar(uow, id, tipo, destino, logs)
                uow.commit()
            for linea in logs:
                logger.info(linea)
        except Exception:
            logger.exception("No se pudo registrar la publicación de la notificación %s", id)

    def _publicar(
        self, uow: puertos.UnitOfWork, id: UUID, tipo: str, destino: str, logs: list[str]
    ) -> bool:
        """Publica y deja marcado el resultado; los logs se emiten tras el commit."""
        try:
            self._publicador.publicar(MensajeNotificacion(id, tipo, destino))
        except ColaNoDisponible as error:
            detalle = str(error) + (
                f" ({type(error.__cause__).__name__})" if error.__cause__ else ""
            )
            self._registrar_fallo(uow, id, detalle, logs)
            return False
        uow.notificaciones.marcar_publicada(id, datetime.now(UTC))
        logs.append(f"Notificación {id} publicada correctamente")
        return True

    def _registrar_fallo(
        self, uow: puertos.UnitOfWork, id: UUID, detalle: str, logs: list[str]
    ) -> None:
        intentos = uow.notificaciones.registrar_fallo_publicacion(id, detalle)
        logs.append(f"Cola no disponible, la notificación {id} queda pendiente de publicación")
        if intentos >= MAX_INTENTOS_PUBLICACION:
            logs.append(
                f"La notificación {id} no pudo publicarse tras {MAX_INTENTOS_PUBLICACION} intentos"
            )

    def _reintentar_publicaciones(self) -> int:
        logs: list[str] = []
        publicadas = 0
        with self._uow_factory() as uow:
            for n in uow.notificaciones.tomar_pendientes_publicacion(
                datetime.now(UTC), _LOTE_PUBLICACION
            ):
                try:
                    destino = self._nombre_destino(uow, n.equipo_destino_id)
                    if not self._publicar(uow, n.id, n.tipo, destino, logs):
                        break  # broker caído: el resto espera al siguiente ciclo
                    publicadas += 1
                except Exception as error:
                    # Solo esa fila falla: un rollback repetiría las ya publicadas.
                    logger.exception("Error inesperado al publicar la notificación %s", n.id)
                    self._registrar_fallo(uow, n.id, type(error).__name__, logs)
            uow.commit()
        for linea in logs:
            logger.info(linea)
        return publicadas

    def _resolver_alerta(
        self, uow: puertos.UnitOfWork, ahora: datetime, tipo: str, destino: str, clave: str
    ) -> ResultadoRegistro:
        alerta = uow.alertas.obtener_activa(tipo, clave, ahora)
        if alerta is None or alerta.id is None:
            res = ResultadoRegistro(None, False, tipo, destino, clave, "SIN_ALERTA_ACTIVA")
        else:
            uow.alertas.resolver(alerta.id, ResolucionAlerta.EMISOR, ahora)
            uow.commit()
            self._log_resolucion(alerta, ResolucionAlerta.EMISOR)
            res = ResultadoRegistro(
                alerta.notificacion_id, False, tipo, destino, clave, "ALERTA_CERRADA"
            )
        self._log_resultado(res)
        return res

    def ejecutar_ciclo(self) -> tuple[dict[str, int], list[str]]:
        """Corre las tareas del ciclo; una que falle no detiene a las demás.

        Devuelve el resumen por tarea y los nombres de las tareas que fallaron.
        """
        resumen: dict[str, int] = {}
        errores: list[str] = []
        for nombre, tarea in self._tareas_ciclo():
            try:
                resumen[nombre] = tarea()
            except Exception:
                logger.exception("Falló la tarea del ciclo: %s", nombre)
                errores.append(nombre)
        return resumen, errores

    def _tareas_ciclo(self) -> tuple[tuple[str, Callable[[], int]], ...]:
        tareas = (
            ("alertas", self._limpiar_alertas),
            ("publicaciones", self._reintentar_publicaciones),
        )
        if self._reintentar_entregas is None:
            return tareas
        return (*tareas, ("entregas", self._reintentar_entregas))

    def _limpiar_alertas(self) -> int:
        with self._uow_factory() as uow:
            cerradas = uow.alertas.expirar_vencidas(datetime.now(UTC))
            uow.commit()
        for alerta in cerradas:
            self._log_resolucion(alerta, ResolucionAlerta.EXPIRACION)
        logger.info("Limpieza de alertas completada: %d alertas expiradas", len(cerradas))
        return len(cerradas)

    def _log_resolucion(self, alerta: puertos.Alerta, motivo: ResolucionAlerta) -> None:
        logger.info(
            "Alerta %s/%s resuelta por %s notificacion_id=%s",
            alerta.tipo,
            alerta.clave,
            motivo.name,
            alerta.notificacion_id,
        )

    @staticmethod
    def _clave_de_alerta(tipo: puertos.TipoNotificacion, datos: dict[str, Any]) -> str:
        """Valor del campo clave del tipo; sin campo clave, el tipo tiene una sola alerta."""
        if tipo.campo_clave is None:
            return CLAVE_UNICA
        return str(datos[tipo.campo_clave])

    def _armar_mensaje(self, tipo: str, datos: dict[str, Any]) -> str:
        return armar_mensaje(tipo, datos)

    def _log_resultado(self, res: ResultadoRegistro) -> None:
        logger.info(
            "resultado=%s tipo=%s destino=%s clave=%s notificacion_id=%s",
            res.resultado_log,
            res.tipo,
            res.destino,
            res.clave,
            res.notificacion_id,
        )

    def _log_rechazo(self, tipo: str, destino: str, clave: str) -> None:
        logger.info(
            "resultado=RECHAZADA tipo=%s destino=%s clave=%s notificacion_id=None",
            tipo,
            destino,
            clave,
        )

    def _resolver_destino_desde_tipo(
        self, uow: puertos.UnitOfWork, tipo_notif: puertos.TipoNotificacion
    ) -> str:
        return self._nombre_destino(uow, tipo_notif.equipo_destino_id)

    def _nombre_destino(self, uow: puertos.UnitOfWork, equipo_destino_id: int | None) -> str:
        if equipo_destino_id is None:
            return "desconocido"
        equipo = uow.equipos.obtener(equipo_destino_id)
        return equipo.nombre if equipo is not None else "desconocido"

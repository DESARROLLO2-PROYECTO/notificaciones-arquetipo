"""Construye la API: rutas, manejadores de error y documentación (Swagger en /docs).

No lee la configuración ni se conecta a nada al importarse: sirve también para generar el contrato
OpenAPI sin base de datos (scripts/exportar_openapi.py)."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api import contrato
from app.api.routers import callbacks, destinatarios, equipos, health, notificaciones
from app.api.schemas import (
    MENSAJE_ERROR_CALLBACK,
    MENSAJE_URL_CALLBACK,
    MENSAJE_VALIDACION_DESTINATARIO,
    MENSAJE_VALIDACION_PEDIDOS,
)
from app.api.webhooks import registrar_webhooks
from app.domain.errores import (
    CallbackNoRegistrado,
    CorreoDestinatarioActivo,
    DestinatarioDuplicado,
    ErrorDominio,
    NoAutenticado,
    NoAutorizado,
    NoEncontrado,
    NombreDuplicado,
    RolCallbackInvalido,
    TipoDestinatarioInvalido,
    TipoNotificacionInvalido,
    UrlCallbackInvalida,
)
from app.domain.notificacion_service import CLAVE_UNICA
from app.infrastructure.broker import cerrar_publicador, precalentar_publicador

log = logging.getLogger(__name__)

_ESTADOS: dict[type[ErrorDominio], int] = {
    NoAutenticado: 401,
    NoAutorizado: 403,
    NoEncontrado: 404,
    CallbackNoRegistrado: 404,
    NombreDuplicado: 409,
    CorreoDestinatarioActivo: 409,
    TipoNotificacionInvalido: 422,
}


def _estado_de(e: ErrorDominio) -> int:
    for clase in type(e).__mro__:  # la más específica primero
        if clase in _ESTADOS:
            return _ESTADOS[clase]
    return 500


# Atrapa errores 500 de error de tipado
def _error_dominio(request: Request, e: Exception) -> JSONResponse:
    assert isinstance(e, ErrorDominio)
    status_code = _estado_de(e)
    if isinstance(e, DestinatarioDuplicado):
        return JSONResponse({"id": e.destinatario_id, "mensaje": e.mensaje}, status_code=409)
    if isinstance(e, TipoDestinatarioInvalido):
        mensaje = (
            destinatarios.MENSAJE_VALIDACION_ACTUALIZACION
            if request.method == "PATCH"
            else MENSAJE_VALIDACION_DESTINATARIO
        )
        return JSONResponse(
            {
                "mensaje": mensaje,
                "errores": [{"campo": "tipos", "error": e.mensaje}],
            },
            status_code=422,
        )
    if isinstance(e, UrlCallbackInvalida):
        return JSONResponse(
            {"mensaje": e.mensaje, "errores": [{"campo": "url", "error": e.motivo}]},
            status_code=422,
        )
    if isinstance(e, RolCallbackInvalido):
        return JSONResponse(
            {"mensaje": e.mensaje, "errores": [{"campo": "rol", "error": e.mensaje}]},
            status_code=422,
        )
    if isinstance(e, TipoNotificacionInvalido):
        return JSONResponse(
            {
                "mensaje": "Los datos enviados no cumplen las reglas establecidas",
                "errores": [{"campo": "tipo", "error": e.mensaje}],
            },
            status_code=422,
        )
    return JSONResponse({"mensaje": e.mensaje}, status_code=status_code)


def _clave_rechazada(cuerpo: dict[str, Any]) -> Any:
    """Clave de la alerta que se registra en el log de un 422 de POST /notificaciones."""
    tipo = cuerpo.get("tipo")
    if tipo == "ACUMULACION_PEDIDOS":
        return CLAVE_UNICA
    return cuerpo.get("codigoCondicion" if tipo == "CONDICION_URGENTE" else "productoId", "None")


def _error_validacion(request: Request, e: Exception) -> JSONResponse:
    assert isinstance(e, RequestValidationError)
    errores = e.errors()
    en_cuerpo = any(x["loc"][0] == "body" for x in errores)
    cuerpo = e.body if isinstance(e.body, dict) else {}
    ruta = request.scope.get("route")
    ruta_path = getattr(ruta, "path", request.url.path)
    if request.method == "POST" and ruta_path == destinatarios.RUTA_DESTINATARIOS:
        mensaje = MENSAJE_VALIDACION_DESTINATARIO
    elif ruta_path == destinatarios.RUTA_DESTINATARIOS + destinatarios.RUTA_ACTUALIZAR_DESTINATARIO:
        mensaje = destinatarios.MENSAJE_VALIDACION_ACTUALIZACION
    elif (
        request.method == "PUT"
        and ruta_path == callbacks.RUTA_CALLBACKS
        and any(x["loc"][-1] == "url" for x in errores)
    ):
        mensaje = MENSAJE_URL_CALLBACK
    elif cuerpo.get("tipo") == "CONDICION_URGENTE":
        mensaje = "Información de la condición urgente incompleta o inválida"
    elif cuerpo.get("tipo") == "ACUMULACION_PEDIDOS":
        mensaje = MENSAJE_VALIDACION_PEDIDOS
    elif en_cuerpo:
        mensaje = "Los datos enviados no cumplen las reglas establecidas"
    else:
        mensaje = "Solicitud inválida: verifique los parámetros enviados"
    campos = [{"campo": str(x["loc"][-1]), "error": x["msg"]} for x in errores]
    if request.method == "POST" and ruta_path == "/notificaciones":
        # %r: tipo y clave llegan sin validar; así no se pueden inyectar líneas en el log
        log.warning(
            "resultado=RECHAZADA tipo=%r destino=desconocido clave=%r "
            "notificacion_id=None campos=%s",
            cuerpo.get("tipo", "DESCONOCIDO"),
            _clave_rechazada(cuerpo),
            [c["campo"] for c in campos],
        )
    else:
        log.warning(
            "RECHAZADA 422 endpoint=%s %s campos=%s",
            request.method,
            ruta_path,
            [c["campo"] for c in campos],
        )
    return JSONResponse({"mensaje": mensaje, "errores": campos}, status_code=422)


def _error_inesperado(request: Request, e: Exception) -> JSONResponse:
    log.error("Error no controlado en %r", request.url.path, exc_info=e)
    ruta = request.scope.get("route")
    ruta_path = getattr(ruta, "path", None)
    if request.method == "POST" and ruta_path == destinatarios.RUTA_DESTINATARIOS:
        mensaje = destinatarios.MENSAJE_ERROR_REGISTRO
    elif request.method == "GET" and ruta_path == destinatarios.RUTA_DESTINATARIOS:
        mensaje = destinatarios.MENSAJE_ERROR_CONSULTA
    elif ruta_path == destinatarios.RUTA_DESTINATARIOS + destinatarios.RUTA_ACTUALIZAR_DESTINATARIO:
        mensaje = destinatarios.MENSAJE_ERROR_ACTUALIZACION
    elif ruta_path == callbacks.RUTA_CALLBACKS:
        mensaje = MENSAJE_ERROR_CALLBACK
    elif ruta_path == "/notificaciones":
        mensaje = "No fue posible registrar la notificación, intente de nuevo"
    elif ruta_path in ("/notificaciones/estado", "/notificaciones/estado/{id}"):
        mensaje = notificaciones.MENSAJE_ERROR_CONSULTA
    elif (
        request.method == "PATCH"
        and ruta_path == "/notificaciones" + notificaciones.RUTA_MARCAR_LEIDA
    ):
        mensaje = notificaciones.MENSAJE_ERROR_MARCAR_LEIDA
    else:
        mensaje = "Error interno, intente de nuevo"
    return JSONResponse({"mensaje": mensaje}, status_code=500)


def construir_app() -> FastAPI:
    """Crea la aplicación FastAPI con sus rutas y manejadores."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        precalentar_publicador()
        try:
            yield
        finally:
            cerrar_publicador()  # no hace nada si la cola nunca se usó

    app = FastAPI(
        title="API de Notificaciones",
        version=contrato.API_VERSION,
        description=contrato.DESCRIPCION,
        openapi_tags=contrato.ETIQUETAS,
        contact=contrato.CONTACTO,
        servers=[
            {"url": "http://localhost:8090", "description": "Desarrollo local (compose)"},
            {"url": "https://3-147-227-180.sslip.io", "description": "Producción (EC2, HTTPS)"},
        ],
        generate_unique_id_function=contrato.id_operacion,
        lifespan=lifespan,
    )
    registrar_webhooks(app)
    app.add_exception_handler(ErrorDominio, _error_dominio)
    app.add_exception_handler(NoEncontrado, _error_dominio)
    app.add_exception_handler(NombreDuplicado, _error_dominio)
    app.add_exception_handler(TipoNotificacionInvalido, _error_dominio)
    app.add_exception_handler(RequestValidationError, _error_validacion)
    app.add_exception_handler(Exception, _error_inesperado)
    app.include_router(health.router)
    app.include_router(equipos.router)
    app.include_router(notificaciones.router)
    app.include_router(destinatarios.router)
    app.include_router(callbacks.router)
    return app

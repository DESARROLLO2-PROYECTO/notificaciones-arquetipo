from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.contrato import respuestas
from app.api.deps import ServicioCallbacksDep
from app.api.schemas import (
    MENSAJE_ERROR_CALLBACK,
    MENSAJE_URL_CALLBACK,
    CallbackGuardadoResponse,
    CallbackResponse,
    CambiarEstadoCallbackRequest,
    ErrorResponse,
    ErrorValidacionResponse,
    GuardarCallbackRequest,
    MensajeResponse,
)
from app.domain.autenticacion_service import Identidad
from app.security.api_key import exigir_api_key

RUTA_CALLBACKS = "/notificaciones/callbacks"
MENSAJE_SIN_CALLBACK = "El equipo no tiene un callback registrado"

router = APIRouter(prefix=RUTA_CALLBACKS, tags=["notificaciones"])

_ROL_QUERY = Query(
    max_length=50,
    description=(
        "Solo con la llave de administración: equipo dueño del callback "
        "(inventario o fabricacion). Con cualquier otra llave se ignora."
    ),
)


@router.put(
    "",
    summary="Registrar o actualizar la URL del callback del equipo",
    description=(
        "Cada equipo tiene un solo callback: la dirección https pública donde Notificaciones le "
        "entrega las notificaciones con un POST firmado (HU-NOT-17). La primera vez responde 201 "
        "con un secreto, que se muestra **una sola vez**; el equipo lo usa para verificar la "
        "firma. Si ya había callback, actualiza la URL y conserva el secreto, salvo que se envíe "
        "`regenerarSecreto` en verdadero. La llave de administración debe indicar el `rol` del "
        "equipo."
    ),
    response_model=CallbackGuardadoResponse,
    response_model_exclude_none=True,
    responses={
        **respuestas(401, 500),
        201: {"model": CallbackGuardadoResponse, "description": "Callback registrado"},
        422: {"model": ErrorValidacionResponse, "description": MENSAJE_URL_CALLBACK},
        500: {"model": ErrorResponse, "description": MENSAJE_ERROR_CALLBACK},
    },
)
def guardar_callback(
    cuerpo: GuardarCallbackRequest,
    response: Response,
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioCallbacksDep,
) -> CallbackGuardadoResponse:
    resultado = servicio.guardar(identidad, cuerpo.rol, cuerpo.url, cuerpo.regenerar_secreto)
    if resultado.creado:
        response.status_code = status.HTTP_201_CREATED
    return CallbackGuardadoResponse(
        id=resultado.callback.id,
        url=resultado.callback.url,
        secreto=resultado.secreto,
        mensaje=(
            "Callback registrado correctamente"
            if resultado.creado
            else "Callback actualizado correctamente"
        ),
    )


@router.get(
    "",
    summary="Consultar el callback del equipo",
    description="Devuelve la URL, si está activo y cuándo se actualizó. Nunca devuelve el secreto.",
    responses={
        **respuestas(401, 422, 500),
        404: {"model": ErrorResponse, "description": MENSAJE_SIN_CALLBACK},
        500: {"model": ErrorResponse, "description": MENSAJE_ERROR_CALLBACK},
    },
)
def consultar_callback(
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioCallbacksDep,
    rol: Annotated[str | None, _ROL_QUERY] = None,
) -> CallbackResponse:
    callback = servicio.consultar(identidad, rol)
    return CallbackResponse(
        url=callback.url, activo=callback.activo, actualizado_at=callback.actualizado_at
    )


@router.patch(
    "",
    summary="Activar o desactivar el callback del equipo",
    description=(
        "Desactivarlo no lo borra: deja de recibir entregas y sus notificaciones siguen "
        "consultables. Al reactivarlo se entregan las que quedaron pendientes."
    ),
    responses={
        **respuestas(401, 422),
        404: {"model": ErrorResponse, "description": MENSAJE_SIN_CALLBACK},
        500: {"model": ErrorResponse, "description": MENSAJE_ERROR_CALLBACK},
    },
)
def cambiar_estado_callback(
    cuerpo: CambiarEstadoCallbackRequest,
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioCallbacksDep,
) -> MensajeResponse:
    servicio.cambiar_estado(identidad, cuerpo.rol, cuerpo.activo)
    return MensajeResponse(mensaje="Callback activado" if cuerpo.activo else "Callback desactivado")

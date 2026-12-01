from typing import Annotated

from fastapi import APIRouter, Depends, Request, status

from app.api.contrato import respuestas
from app.api.deps import ServicioDestinatariosDep
from app.api.schemas import (
    MENSAJE_VALIDACION_DESTINATARIO,
    DestinatarioIdResponse,
    ErrorResponse,
    ErrorValidacionResponse,
    RegistrarDestinatarioRequest,
)
from app.domain.autenticacion_service import Identidad
from app.domain.errores import NoAutorizado
from app.security.api_key import exigir_api_key, registrar_rechazo_403

RUTA_DESTINATARIOS = "/notificaciones/destinatarios"
MENSAJE_ERROR_REGISTRO = "No fue posible registrar el destinatario, intente de nuevo"

router = APIRouter(prefix=RUTA_DESTINATARIOS)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    tags=["notificaciones"],
    summary="Registrar un destinatario de notificaciones",
    description=(
        "Registra un correo activo para los tipos dirigidos al equipo de la API Key. "
        "Administración puede registrar cualquier tipo del catálogo. "
        "Si el correo ya existe como activo, obtiene su identificador en la respuesta 409."
    ),
    responses={
        **respuestas(401, 403),
        409: {"model": DestinatarioIdResponse, "description": "Correo activo ya registrado"},
        422: {
            "model": ErrorValidacionResponse,
            "description": MENSAJE_VALIDACION_DESTINATARIO,
        },
        500: {"model": ErrorResponse, "description": MENSAJE_ERROR_REGISTRO},
    },
)
def registrar_destinatario(
    request: Request,
    cuerpo: RegistrarDestinatarioRequest,
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioDestinatariosDep,
) -> DestinatarioIdResponse:
    try:
        id = servicio.registrar(identidad, cuerpo.correo, cuerpo.nombre, cuerpo.tipos)
    except NoAutorizado as error:
        registrar_rechazo_403(request, error.motivo, identidad.rol)
        raise
    return DestinatarioIdResponse(id=id, mensaje="Destinatario registrado correctamente")

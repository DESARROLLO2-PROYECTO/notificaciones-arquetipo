from datetime import UTC
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.contrato import respuestas
from app.api.deps import ServicioDestinatariosDep
from app.api.schemas import (
    MENSAJE_VALIDACION_DESTINATARIO,
    ActualizarDestinatarioRequest,
    DestinatarioIdResponse,
    ErrorResponse,
    ErrorValidacionResponse,
    ItemDestinatarioResponse,
    ListadoDestinatariosResponse,
    MensajeResponse,
    RegistrarDestinatarioRequest,
)
from app.domain.autenticacion_service import Identidad
from app.domain.errores import NoAutorizado
from app.security.api_key import exigir_api_key, registrar_rechazo_403

RUTA_DESTINATARIOS = "/notificaciones/destinatarios"
RUTA_ACTUALIZAR_DESTINATARIO = "/{id}"
MENSAJE_ERROR_REGISTRO = "No fue posible registrar el destinatario, intente de nuevo"
MENSAJE_ERROR_CONSULTA = "No fue posible consultar los destinatarios, intente de nuevo"
MENSAJE_ERROR_ACTUALIZACION = "No fue posible actualizar el destinatario, intente de nuevo"
MENSAJE_VALIDACION_ACTUALIZACION = "Los datos enviados no cumplen las reglas establecidas"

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


@router.patch(
    RUTA_ACTUALIZAR_DESTINATARIO,
    tags=["notificaciones"],
    summary="Actualizar un destinatario",
    description=(
        "Modifica el nombre, los tipos o el estado del destinatario. Conserva los campos omitidos "
        "y el historial de correo. Administración puede actualizar destinatarios de cualquier rol."
    ),
    responses={
        **respuestas(401, 403),
        404: {"model": ErrorResponse, "description": "Destinatario no encontrado"},
        409: {"model": ErrorResponse, "description": "El correo ya está activo en otro registro"},
        422: {"model": ErrorValidacionResponse, "description": MENSAJE_VALIDACION_ACTUALIZACION},
        500: {"model": ErrorResponse, "description": MENSAJE_ERROR_ACTUALIZACION},
    },
)
def actualizar_destinatario(
    id: int,
    request: Request,
    cuerpo: ActualizarDestinatarioRequest,
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioDestinatariosDep,
) -> MensajeResponse:
    try:
        servicio.actualizar(
            identidad, id, nombre=cuerpo.nombre, tipos=cuerpo.tipos, activo=cuerpo.activo
        )
    except NoAutorizado as error:
        registrar_rechazo_403(request, error.motivo, identidad.rol)
        raise
    return MensajeResponse(mensaje="Destinatario actualizado correctamente")


@router.get(
    "",
    tags=["notificaciones"],
    summary="Consultar destinatarios registrados",
    description=(
        "Lista los destinatarios del rol de la API Key, del más reciente al más antiguo. "
        "Administración puede ver todos. El filtro activo se aplica antes de paginar."
    ),
    response_model_exclude_none=True,
    responses={
        **respuestas(401),
        422: {
            "model": ErrorValidacionResponse,
            "description": "Solicitud inválida: verifique los parámetros enviados",
        },
        500: {"model": ErrorResponse, "description": MENSAJE_ERROR_CONSULTA},
    },
)
def listar_destinatarios(
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioDestinatariosDep,
    pagina: Annotated[int, Query(ge=1)] = 1,
    tamano: Annotated[int, Query(ge=1, le=100)] = 20,
    activo: Literal["true", "false"] | None = None,
) -> ListadoDestinatariosResponse:
    listado = servicio.listar(
        identidad,
        pagina=pagina,
        tamano=tamano,
        activo=None if activo is None else activo == "true",
    )
    return ListadoDestinatariosResponse(
        items=[
            ItemDestinatarioResponse(
                id=item.id,
                correo=item.correo,
                nombre=item.nombre,
                tipos=list(item.tipos),
                activo=item.activo,
                fecha_registro=item.fecha_registro.astimezone(UTC),
            )
            for item in listado.items
        ],
        pagina=listado.pagina,
        tamano=listado.tamano,
        total_paginas=listado.total_paginas,
        total=listado.total,
        mensaje=listado.mensaje,
    )

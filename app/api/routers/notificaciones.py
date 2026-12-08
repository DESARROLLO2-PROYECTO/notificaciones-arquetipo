from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from pydantic import AwareDatetime, BeforeValidator

from app.api.contrato import respuestas
from app.api.deps import ServicioNotificacionesDep
from app.api.schemas import (
    AlertaResponse,
    CicloResponse,
    CorreoResponse,
    CrearNotificacionBody,
    DetalleNotificacionResponse,
    ErrorResponse,
    ItemNotificacionResponse,
    ListadoNotificacionesResponse,
    MensajeResponse,
    NotificacionCreadaResponse,
    NotificacionDuplicadaResponse,
)
from app.domain.autenticacion_service import Identidad
from app.domain.errores import NoAutorizado
from app.security.api_key import exigir_api_key, registrar_rechazo_403

MENSAJE_ERROR_CONSULTA = "No fue posible consultar las notificaciones, intente de nuevo"
RUTA_MARCAR_LEIDA = "/estado/{id}/leida"
MENSAJE_ERROR_MARCAR_LEIDA = "No fue posible marcar la notificación, intente de nuevo"

router = APIRouter(prefix="/notificaciones")


TipoFiltro = Literal[
    "STOCK_BAJO_INSUMO", "STOCK_BAJO_PRODUCTO", "CONDICION_URGENTE", "ACUMULACION_PEDIDOS"
]
EstadoFiltro = Literal[
    "pendiente_publicacion", "publicacion_fallida", "publicada", "entregada", "entrega_fallida"
]


def _validar_fecha_iso(valor: str) -> str:
    if "T" not in valor or not valor.endswith(("Z", "+00:00", "-00:00")):
        raise ValueError("Debe ser una fecha ISO 8601 en UTC")
    return valor


FechaFiltro = Annotated[AwareDatetime, BeforeValidator(_validar_fecha_iso)]

_MENSAJE_DUPLICADA = {
    "CONDICION_URGENTE": "Ya existe una alerta activa para esta condición",
    "ACUMULACION_PEDIDOS": "Ya existe una alerta activa de acumulación de pedidos",
}

_UUID_36 = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    tags=["notificaciones"],
    summary="Registrar o resolver una notificación",
    description=(
        "El emisor reporta un evento. Su llave debe ser del rol que emite el tipo: inventario "
        "para STOCK_BAJO_INSUMO y STOCK_BAJO_PRODUCTO (`productoId`, `nombre`, `stockActual`, "
        "`stockMinimo`) y ACUMULACION_PEDIDOS (`cantidadPedidos`, `umbral`), y fabricacion "
        "para CONDICION_URGENTE (`codigoCondicion`, `descripcion`).\n\n"
        "- **DETECTADA**: registra la notificación y activa la alerta (`201`). Si ya hay una "
        "alerta activa para ese tipo y clave (`productoId` o `codigoCondicion`; la acumulación "
        "de pedidos tiene una sola alerta), no crea otra: responde `200` con el id original y "
        "`duplicada: true`. La alerta vence a las 24 h en stock bajo y a los 60 min en "
        "condición urgente y acumulación de pedidos; el reenvío no renueva ese plazo. "
        "Notificaciones no compara `cantidadPedidos` con `umbral`.\n"
        "- **REPUESTO** o **RESUELTA**, con los mismos datos de la activación: resuelve la "
        "alerta activa (`200`, «Alerta resuelta correctamente»). Sin alerta activa no cambia "
        "nada (`200`, «No había una alerta activa»). Un nuevo DETECTADA vuelve a notificar.\n\n"
        "La notificación se publica en la cola del destino después de registrarla; si la cola "
        "no está disponible, la respuesta sigue siendo `201` y se reintenta en el ciclo."
    ),
    responses={
        200: {
            "model": NotificacionDuplicadaResponse | MensajeResponse,
            "description": "Alerta ya activa (DETECTADA repetido) o resultado de una resolución",
            "content": {
                "application/json": {
                    "examples": {
                        "duplicada": {
                            "summary": "DETECTADA con alerta activa",
                            "value": {
                                "id": "0b6f1c7e-5f4e-4d62-9c1a-3f6d0f2f9a11",
                                "duplicada": True,
                                "mensaje": "Ya existe una alerta activa para este artículo",
                            },
                        },
                        "resuelta": {
                            "summary": "REPUESTO o RESUELTA con alerta activa",
                            "value": {"mensaje": "Alerta resuelta correctamente"},
                        },
                        "sinAlerta": {
                            "summary": "REPUESTO o RESUELTA sin alerta activa",
                            "value": {"mensaje": "No había una alerta activa"},
                        },
                    }
                }
            },
        },
        201: {
            "model": NotificacionCreadaResponse,
            "description": "Notificación registrada y alerta activada",
            "content": {
                "application/json": {
                    "example": {
                        "id": "0b6f1c7e-5f4e-4d62-9c1a-3f6d0f2f9a11",
                        "mensaje": "Notificación registrada correctamente",
                    }
                }
            },
        },
        **respuestas(401, 403, 422, 500),
    },
)
def crear_notificacion(
    request: Request,
    body: CrearNotificacionBody,
    response: Response,
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioNotificacionesDep,
) -> NotificacionCreadaResponse | NotificacionDuplicadaResponse | MensajeResponse:
    try:
        resultado = servicio.registrar_notificacion(
            tipo_codigo=body.tipo,
            evento=body.evento.value,
            datos=body.model_dump(mode="json"),
            equipo_emisor_id=identidad.equipo_id,
        )
    except NoAutorizado as error:
        registrar_rechazo_403(request, error.motivo, identidad.rol)
        raise

    if resultado.resultado_log == "SIN_ALERTA_ACTIVA":
        response.status_code = status.HTTP_200_OK
        return MensajeResponse(mensaje="No había una alerta activa")

    if resultado.resultado_log == "ALERTA_CERRADA":
        response.status_code = status.HTTP_200_OK
        return MensajeResponse(mensaje="Alerta resuelta correctamente")

    if resultado.duplicada:
        response.status_code = status.HTTP_200_OK
        return NotificacionDuplicadaResponse(
            id=resultado.notificacion_id,
            duplicada=True,
            mensaje=_MENSAJE_DUPLICADA.get(
                body.tipo, "Ya existe una alerta activa para este artículo"
            ),
        )

    response.status_code = status.HTTP_201_CREATED
    return NotificacionCreadaResponse(
        id=resultado.notificacion_id,
        mensaje="Notificación registrada correctamente",
    )


@router.post(
    "/ciclo",
    tags=["administración"],
    summary="Ejecutar el ciclo de notificaciones",
    description=(
        "Corre las tareas periódicas: cierra con motivo EXPIRACION las alertas vencidas y "
        "publica en el broker las notificaciones pendientes (menos de 3 intentos, de más de "
        "1 minuto) por orden de creación. "
        "Solo la API Key del rol `notificaciones`; pensado para invocarse de forma externa "
        "y periódica. Ciclos simultáneos nunca procesan la misma alerta dos veces."
    ),
    response_model=CicloResponse,
    response_model_by_alias=True,
    responses={
        200: {
            "description": "Resumen del ciclo",
            "content": {
                "application/json": {
                    "example": {"alertasCerradas": 2, "publicadas": 1, "errores": []}
                }
            },
        },
        **respuestas(401, 403, 500),
    },
)
def ejecutar_ciclo(
    request: Request,
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioNotificacionesDep,
) -> CicloResponse:
    if identidad.rol != "notificaciones":
        registrar_rechazo_403(request, "endpoint de administración", identidad.rol)
        raise NoAutorizado("endpoint de administración")
    resumen, errores = servicio.ejecutar_ciclo()
    return CicloResponse(
        alertas_cerradas=resumen.get("alertas", 0),
        publicadas=resumen.get("publicaciones", 0),
        errores=errores,
    )


@router.get(
    "/estado",
    status_code=status.HTTP_200_OK,
    tags=["notificaciones"],
    summary="Consultar el listado de notificaciones",
    description=(
        "Devuelve las notificaciones cuyo destino corresponde al rol de la API Key, de la "
        "más reciente a la más antigua. La llave de administración ve todas; las demás solo "
        "ven las de su propio destino.\n\n"
        "Paginado con `pagina` (entero ≥ 1, por defecto 1) y `tamano` (entero de 1 a 100, "
        "por defecto 20). Cada elemento incluye `estado` (pendiente_publicacion, "
        "publicacion_fallida, publicada, entregada o entrega_fallida), que se calcula al "
        "consultar, y los datos propios de su tipo.\n\n"
        "Los filtros se combinan antes de paginar. El rango de fechas UTC es inclusivo. "
        "Si la búsqueda filtrada no tiene coincidencias, devuelve el mensaje "
        "«No hay notificaciones que cumplan el filtro».\n\n"
        "La consulta no es en tiempo real: para ver notificaciones nuevas hay que volver a "
        "llamar. Si no hay notificaciones para el rol, responde `200` con `items` vacío, "
        "`totalPaginas` y `total` en 0 y el mensaje «No hay notificaciones registradas»."
    ),
    response_model=ListadoNotificacionesResponse,
    response_model_exclude_none=True,
    responses={
        200: {
            "description": "Página de notificaciones (o listado vacío)",
            "content": {
                "application/json": {
                    "examples": {
                        "conNotificaciones": {
                            "summary": "Página con notificaciones",
                            "value": {
                                "items": [
                                    {
                                        "id": "0b6f1c7e-5f4e-4d62-9c1a-3f6d0f2f9a11",
                                        "tipo": "STOCK_BAJO_INSUMO",
                                        "destino": "inventario",
                                        "mensaje": (
                                            "Stock bajo del insumo Acero inoxidable 304: "
                                            "4 unidades (mínimo 10)"
                                        ),
                                        "fechaRegistro": "2026-12-01T15:30:00Z",
                                        "estado": "publicada",
                                        "leida": False,
                                        "productoId": "INS-001",
                                        "nombre": "Acero inoxidable 304",
                                        "stockActual": 4,
                                        "stockMinimo": 10,
                                    }
                                ],
                                "pagina": 1,
                                "tamano": 20,
                                "totalPaginas": 1,
                                "total": 1,
                            },
                        },
                        "sinNotificaciones": {
                            "summary": "Sin notificaciones para el rol",
                            "value": {
                                "items": [],
                                "pagina": 1,
                                "tamano": 20,
                                "totalPaginas": 0,
                                "total": 0,
                                "mensaje": "No hay notificaciones registradas",
                            },
                        },
                    }
                }
            },
        },
        **respuestas(401, 422),
        500: {"model": ErrorResponse, "description": MENSAJE_ERROR_CONSULTA},
    },
)
def listar_notificaciones(
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioNotificacionesDep,
    pagina: Annotated[int, Query(ge=1)] = 1,
    tamano: Annotated[int, Query(ge=1, le=100)] = 20,
    tipo: TipoFiltro | None = None,
    estado: EstadoFiltro | None = None,
    desde: FechaFiltro | None = None,
    hasta: FechaFiltro | None = None,
    producto_id: Annotated[
        str | None, Query(alias="productoId", pattern=r"^[A-Za-z0-9-]+$")
    ] = None,
    leida: Literal["true", "false"] | None = None,
) -> ListadoNotificacionesResponse:
    if desde is not None and hasta is not None and desde > hasta:
        raise RequestValidationError(
            [{"loc": ("query", "hasta"), "msg": "Debe ser igual o posterior a desde"}]
        )
    destino_id = None if identidad.rol == "notificaciones" else identidad.equipo_id
    listado = servicio.listar_estado(
        destino_id,
        pagina,
        tamano,
        tipo=tipo,
        estado=estado,
        desde=desde,
        hasta=hasta,
        producto_id=producto_id,
        leida=None if leida is None else leida == "true",
    )
    return ListadoNotificacionesResponse(
        items=[
            ItemNotificacionResponse(
                id=i.id,
                tipo=i.tipo,
                destino=i.destino,
                mensaje=i.mensaje,
                fechaRegistro=i.fecha_registro,
                estado=i.estado,
                leida=i.leida,
                **i.datos,
            )
            for i in listado.items
        ],
        pagina=listado.pagina,
        tamano=listado.tamano,
        totalPaginas=listado.total_paginas,
        total=listado.total,
        mensaje=listado.mensaje,
    )


@router.get(
    "/estado/{id}",
    status_code=status.HTTP_200_OK,
    tags=["notificaciones"],
    summary="Consultar el detalle de una notificación",
    description=(
        "Devuelve todos los campos del listado y además la publicación (`fechaPublicacion`, "
        "`intentosPublicacion`), la entrega (`fechaEntrega`, `intentosEntrega`, "
        "`proximoIntentoEntrega`), `fechaLectura`, los `correos` y la `alerta`. Los datos "
        "que aún no existen (entrega, lectura) llegan como `null`.\n\n"
        "El `id` debe ser un UUID de 36 caracteres. Solo se ve la notificación si su destino "
        "corresponde al rol de la API Key (la de administración ve todas); si no, responde "
        "`404` igual que si no existiera. La consulta no marca la notificación como leída."
    ),
    response_model=DetalleNotificacionResponse,
    response_model_exclude_unset=True,  # conserva los null de entrega y lectura;
    # omite los datos de otros tipos
    responses={
        **respuestas(401, 422),
        404: {"model": ErrorResponse, "description": "Notificación no encontrada"},
        500: {"model": ErrorResponse, "description": MENSAJE_ERROR_CONSULTA},
    },
)
def consultar_detalle_notificacion(
    id: Annotated[str, Path(pattern=_UUID_36)],  # noqa: A002
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioNotificacionesDep,
) -> DetalleNotificacionResponse:
    destino_id = None if identidad.rol == "notificaciones" else identidad.equipo_id
    d = servicio.consultar_detalle(UUID(id), destino_id)
    i, a = d.item, d.alerta
    return DetalleNotificacionResponse(
        id=i.id,
        tipo=i.tipo,
        destino=i.destino,
        mensaje=i.mensaje,
        fechaRegistro=i.fecha_registro,
        estado=i.estado,
        leida=i.leida,
        **i.datos,
        fechaPublicacion=d.fecha_publicacion,
        intentosPublicacion=d.intentos_publicacion,
        fechaEntrega=d.fecha_entrega,
        intentosEntrega=d.intentos_entrega,
        proximoIntentoEntrega=d.proximo_intento_entrega,
        fechaLectura=d.fecha_lectura,
        correos=[
            CorreoResponse(
                correo=c.correo,
                fechaEnvio=c.fecha_envio,
                intentos=c.intentos,
                fallido=c.fallido,
            )
            for c in d.correos
        ],
        alerta=None
        if a is None
        else AlertaResponse(
            clave=a.clave,
            activa=a.activa,
            fechaExpiracion=a.fecha_expiracion,
            fechaResolucion=a.fecha_resolucion,
            motivoResolucion=(None if a.motivo_resolucion is None else a.motivo_resolucion.value),
        ),
    )


@router.patch(
    RUTA_MARCAR_LEIDA,
    tags=["notificaciones"],
    summary="Marcar una notificación como leída",
    description="Guarda la primera fecha de lectura en UTC y la conserva al repetir la solicitud.",
    responses={
        **respuestas(401, 422),
        404: {"model": ErrorResponse, "description": "Notificación no encontrada"},
        500: {"model": ErrorResponse, "description": MENSAJE_ERROR_MARCAR_LEIDA},
    },
)
def marcar_notificacion_leida(
    id: UUID,
    identidad: Annotated[Identidad, Depends(exigir_api_key)],
    servicio: ServicioNotificacionesDep,
) -> MensajeResponse:
    destino_id = None if identidad.rol == "notificaciones" else identidad.equipo_id
    servicio.marcar_leida(id, destino_id)
    return MensajeResponse(mensaje="Notificación marcada como leída")

"""Validator / DTO (Pydantic v2). JSON en camelCase."""

import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from email_validator import validate_email
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    PlainSerializer,
    StrictBool,
    StrictInt,
    Tag,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pydantic.json_schema import SkipJsonSchema

_CUATRO_DECIMALES = Decimal("0.0001")


def _redondear_existencia(valor: float) -> float:
    """Deja como máximo 4 decimales (mitad hacia arriba); un valor entero se conserva entero."""
    redondeado = Decimal(repr(valor)).quantize(_CUATRO_DECIMALES, rounding=ROUND_HALF_UP)
    return int(redondeado) if redondeado == redondeado.to_integral_value() else float(redondeado)


# Existencia o mínimo de stock: número con o sin decimales, de 0 a 1.000.000, redondeado a 4.
Existencia = Annotated[
    float,
    Field(strict=True, ge=0, le=1_000_000, allow_inf_nan=False),
    AfterValidator(_redondear_existencia),
    PlainSerializer(lambda valor: valor, return_type=int | float),
]


class _Base(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class EquipoIn(_Base):
    nombre: Annotated[
        str,
        Field(min_length=1, max_length=50, pattern=r"^[^\x00]+$", description="Nombre único"),
    ]
    es_admin: StrictBool = Field(description="Verdadero solo para el equipo de administración")


class EquipoOut(_Base):
    id: int = Field(description="Identificador del equipo")
    nombre: str
    es_admin: bool


class TipoStockBajo(StrEnum):
    STOCK_BAJO_INSUMO = "STOCK_BAJO_INSUMO"
    STOCK_BAJO_PRODUCTO = "STOCK_BAJO_PRODUCTO"


class EventoNotificacion(StrEnum):
    DETECTADA = "DETECTADA"
    REPUESTO = "REPUESTO"
    RESUELTA = "RESUELTA"


# Permite validar la validez de un producto ID: SÓLO EN FORMATO

_PATRON_PRODUCTO_ID = re.compile(r"^[A-Za-z0-9-]{1,50}$")


class CrearNotificacionRequest(BaseModel):
    """Evento de stock bajo. REPUESTO y RESUELTA llevan los mismos datos de la activación."""

    model_config = ConfigDict(
        extra="forbid",  # Rechaza campos desconocidos
        json_schema_extra={
            "examples": [
                {
                    "tipo": "STOCK_BAJO_INSUMO",
                    "evento": "DETECTADA",
                    "productoId": "INS-001",
                    "nombre": "Acero inoxidable 304",
                    "stockActual": 4,
                    "stockMinimo": 10,
                },
                {
                    "tipo": "STOCK_BAJO_INSUMO",
                    "evento": "REPUESTO",
                    "productoId": "INS-001",
                    "nombre": "Acero inoxidable 304",
                    "stockActual": 40,
                    "stockMinimo": 10,
                },
            ]
        },
    )
    tipo: TipoStockBajo = Field(
        description=(
            "STOCK_BAJO_INSUMO para materias primas y artículos de terceros; "
            "STOCK_BAJO_PRODUCTO para cadenas y cuchillas"
        )
    )
    evento: EventoNotificacion = Field(
        default=EventoNotificacion.DETECTADA,
        description="DETECTADA activa la alerta; REPUESTO o RESUELTA la resuelven",
    )
    productoId: StrictInt | str = Field(
        description="Código del artículo: entero o texto de 1 a 50 (letras, números y guion)"
    )
    nombre: str = Field(min_length=1, max_length=100, description="Nombre del artículo")
    stockActual: Existencia = Field(
        description="Existencia actual, de 0 a 1.000.000; se redondea a 4 decimales"
    )
    stockMinimo: Existencia = Field(
        description="Mínimo establecido, de 0 a 1.000.000; se redondea a 4 decimales"
    )

    @field_validator("productoId")
    @classmethod
    def validar_producto_id(cls, v: int | str) -> str:
        # En Python bool es subclase de int; lo rechazamos explícitamente
        if isinstance(v, bool):
            raise ValueError("productoId debe ser entero o texto alfanumérico")
        texto = str(v)
        if not _PATRON_PRODUCTO_ID.fullmatch(texto):
            raise ValueError(
                "Debe tener entre 1 y 50 caracteres y contener solo letras, "
                "números y guion, sin espacios"
            )
        return texto

    @field_validator("nombre")
    @classmethod
    def validar_nombre_no_vacio(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("El nombre no puede estar vacío o contener solo espacios")
        return v


_TIPO_CU = "CONDICION_URGENTE"


class CondicionUrgenteRequest(BaseModel):
    """Condición urgente de Fabricación. REPUESTO y RESUELTA llevan los mismos datos."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "tipo": "CONDICION_URGENTE",
                    "evento": "DETECTADA",
                    "codigoCondicion": "LINEA-2-PARADA",
                    "descripcion": "Línea 2 detenida por falla de motor",
                },
                {
                    "tipo": "CONDICION_URGENTE",
                    "evento": "RESUELTA",
                    "codigoCondicion": "LINEA-2-PARADA",
                    "descripcion": "Línea 2 detenida por falla de motor",
                },
            ]
        },
    )
    tipo: Literal["CONDICION_URGENTE"] = Field(description="Solo la llave de fabricacion la emite")
    evento: EventoNotificacion = Field(
        default=EventoNotificacion.DETECTADA,
        description="DETECTADA activa la alerta; REPUESTO o RESUELTA la resuelven",
    )
    codigoCondicion: Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,30}$")] = Field(
        description="Código de la condición: 1 a 30 caracteres (letras, números y guion)"
    )
    descripcion: str = Field(min_length=1, max_length=100, description="Qué ocurre, hasta 100")

    @field_validator("descripcion")
    @classmethod
    def validar_descripcion_no_vacia(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("La descripción no puede estar vacía o contener solo espacios")
        return v


_TIPO_AP = "ACUMULACION_PEDIDOS"
MENSAJE_VALIDACION_PEDIDOS = "Información de pedidos incompleta o inválida"
_Cantidad = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]


class AcumulacionPedidosRequest(BaseModel):
    """Acumulación de pedidos que detecta Inventario. RESUELTA y REPUESTO la resuelven.

    Notificaciones no compara `cantidadPedidos` con `umbral`: el emisor decide cuándo hay
    acumulación (HU-NOT-06).
    """

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "tipo": "ACUMULACION_PEDIDOS",
                    "evento": "DETECTADA",
                    "cantidadPedidos": 120,
                    "umbral": 100,
                },
                {
                    "tipo": "ACUMULACION_PEDIDOS",
                    "evento": "RESUELTA",
                    "cantidadPedidos": 40,
                    "umbral": 100,
                },
            ]
        },
    )
    tipo: Literal["ACUMULACION_PEDIDOS"] = Field(description="Solo la llave de inventario la emite")
    evento: EventoNotificacion = Field(
        default=EventoNotificacion.DETECTADA,
        description="DETECTADA activa la alerta; REPUESTO o RESUELTA la resuelven",
    )
    cantidadPedidos: _Cantidad = Field(description="Pedidos acumulados, entero de 0 a 1.000.000")
    umbral: _Cantidad = Field(description="Umbral de acumulación, entero de 0 a 1.000.000")


def _tipo_cuerpo(v: Any) -> str:
    # Lo que no es CONDICION_URGENTE ni ACUMULACION_PEDIDOS cae en stock: conserva sus errores
    tipo = v.get("tipo") if isinstance(v, dict) else getattr(v, "tipo", None)
    if tipo == _TIPO_CU:
        return "condicion"
    return "pedidos" if tipo == _TIPO_AP else "stock"


CrearNotificacionBody = Annotated[
    Annotated[CrearNotificacionRequest, Tag("stock")]
    | Annotated[CondicionUrgenteRequest, Tag("condicion")]
    | Annotated[AcumulacionPedidosRequest, Tag("pedidos")],
    Discriminator(_tipo_cuerpo),
]


MENSAJE_VALIDACION_DESTINATARIO = (
    "Los datos enviados no cumplen las reglas establecidas. "
    "Debe contener: correo, nombre y al menos un tipo de notificación"
)


class RegistrarDestinatarioRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "correo": "inventario@example.com",
                    "nombre": "Operaciones de Inventario",
                    "tipos": ["STOCK_BAJO_INSUMO", "STOCK_BAJO_PRODUCTO"],
                },
                {
                    "correo": "fabricacion@example.com",
                    "nombre": "Operaciones de Fabricación",
                    "tipos": ["CONDICION_URGENTE"],
                },
            ]
        },
    )

    correo: str = Field(
        max_length=254, description="Dirección de correo", json_schema_extra={"format": "email"}
    )
    nombre: str = Field(
        min_length=1, max_length=120, pattern=r"^[^\x00]+$", description="Nombre del destinatario"
    )
    tipos: list[Annotated[str, Field(min_length=1, max_length=60)]] = Field(
        min_length=1, description="Códigos de tipos del catálogo que recibirá por correo"
    )

    @field_validator("correo")
    @classmethod
    def validar_correo(cls, valor: str) -> str:
        return validate_email(valor, check_deliverability=False).normalized

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str) -> str:
        limpio = valor.strip()
        if not limpio:
            raise ValueError("El nombre no puede contener solo espacios")
        return limpio


class ActualizarDestinatarioRequest(_Base):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "minProperties": 1,
            "examples": [{"activo": False}, {"nombre": "Turno B"}],
        },
    )

    nombre: str | SkipJsonSchema[None] = Field(
        default=None,
        min_length=1,
        max_length=120,
        pattern=r"^[^\x00]+$",
        description="Nuevo nombre del destinatario",
    )
    tipos: (
        Annotated[list[Annotated[str, Field(min_length=1, max_length=60)]], Field(min_length=1)]
        | SkipJsonSchema[None]
    ) = Field(default=None, description="Lista completa de tipos que sustituye la actual")
    activo: StrictBool | SkipJsonSchema[None] = Field(
        default=None, description="Activa o desactiva el destinatario"
    )

    @field_validator("nombre", "tipos", "activo", mode="before")
    @classmethod
    def rechazar_nulos(cls, valor: Any) -> Any:
        if valor is None:
            raise ValueError("El campo no admite null")
        return valor

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str) -> str:
        return RegistrarDestinatarioRequest.validar_nombre(valor)

    @model_validator(mode="after")
    def exigir_cambios(self) -> "ActualizarDestinatarioRequest":
        if not self.model_fields_set:
            raise ValueError("Envíe al menos uno de los campos nombre, tipos o activo")
        return self


class DestinatarioIdResponse(BaseModel):
    id: int
    mensaje: str


class ItemDestinatarioResponse(_Base):
    id: int = Field(description="Identificador del destinatario")
    correo: str = Field(description="Dirección de correo registrada")
    nombre: str = Field(description="Nombre del destinatario")
    tipos: list[str] = Field(description="Códigos de los tipos de notificación suscritos")
    activo: bool = Field(description="Indica si el destinatario puede recibir correos")
    fecha_registro: datetime = Field(description="Fecha de registro en UTC")


class ListadoDestinatariosResponse(_Base):
    items: list[ItemDestinatarioResponse] = Field(description="Destinatarios de la página")
    pagina: int = Field(description="Número de página solicitada")
    tamano: int = Field(description="Tamaño de página solicitado")
    total_paginas: int = Field(description="Número de páginas que cumplen los filtros")
    total: int = Field(description="Número de destinatarios que cumplen los filtros")
    mensaje: str | None = Field(default=None, description="Mensaje cuando la consulta está vacía")


MENSAJE_URL_CALLBACK = "La URL del callback no es válida: debe ser una dirección https pública"
MENSAJE_ERROR_CALLBACK = "No fue posible procesar el callback, intente de nuevo"

_DESCRIPCION_ROL_CALLBACK = (
    "Solo con la llave de administración: equipo dueño del callback (inventario o fabricacion). "
    "Con cualquier otra llave no se acepta y se usa el rol de la llave."
)


class GuardarCallbackRequest(_Base):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {"url": "https://inventario.example.com/notificaciones"},
                {"url": "https://inventario.example.com/hook", "regenerarSecreto": True},
            ]
        },
    )
    url: str = Field(
        min_length=1,
        max_length=2048,
        description="Dirección https pública donde Notificaciones entrega las notificaciones",
    )
    regenerar_secreto: StrictBool = Field(
        default=False, description="Verdadero genera un secreto nuevo e invalida el anterior"
    )
    rol: str | None = Field(default=None, max_length=50, description=_DESCRIPCION_ROL_CALLBACK)


class CambiarEstadoCallbackRequest(_Base):
    model_config = ConfigDict(
        extra="forbid", json_schema_extra={"examples": [{"activo": False}, {"activo": True}]}
    )
    activo: StrictBool = Field(
        description="Falso deja de entregar sin borrar el callback; verdadero lo reactiva"
    )
    rol: str | None = Field(default=None, max_length=50, description=_DESCRIPCION_ROL_CALLBACK)


class CallbackGuardadoResponse(_Base):
    id: int
    url: str
    secreto: str | None = Field(
        default=None,
        description=(
            "Secreto para verificar la firma de las entregas. Solo aparece al registrar el "
            "callback o al regenerarlo: guárdelo, no se vuelve a mostrar"
        ),
    )
    mensaje: str


class CallbackResponse(_Base):
    url: str
    activo: bool
    actualizado_at: datetime = Field(description="Última modificación, en UTC ISO 8601")


class NotificacionCreadaResponse(BaseModel):
    id: UUID
    mensaje: str


class NotificacionDuplicadaResponse(BaseModel):
    id: UUID
    duplicada: bool = True
    mensaje: str


class MensajeResponse(BaseModel):
    mensaje: str


class CicloResponse(_Base):
    alertas_cerradas: int = Field(description="Alertas vencidas cerradas con motivo EXPIRACION")
    publicadas: int = Field(
        description="Notificaciones pendientes que este ciclo publicó en la cola"
    )
    errores: list[str] = Field(description="Tareas del ciclo que fallaron; las demás continuaron")


class ErrorResponse(BaseModel):
    """Error sin detalle por campo: 401, 403, 404, 409 y 500."""

    mensaje: str


class ErrorCampo(BaseModel):
    campo: str = Field(description="Campo del cuerpo o parámetro con el problema")
    error: str


class ErrorValidacionResponse(BaseModel):
    mensaje: str
    errores: list[ErrorCampo]


class ItemNotificacionResponse(BaseModel):
    id: UUID
    tipo: str
    destino: str
    mensaje: str
    fechaRegistro: datetime
    estado: str
    leida: bool
    # stock bajo
    productoId: str | None = None
    nombre: str | None = None
    stockActual: int | float | None = None
    stockMinimo: int | float | None = None
    # condición urgente
    codigoCondicion: str | None = None
    descripcion: str | None = None
    # acumulación de pedidos
    cantidadPedidos: int | None = None
    umbral: int | None = None


class ListadoNotificacionesResponse(BaseModel):
    items: list[ItemNotificacionResponse]
    pagina: int
    tamano: int
    totalPaginas: int
    total: int
    mensaje: str | None = None


class CorreoResponse(BaseModel):
    correo: str
    fechaEnvio: datetime | None
    intentos: int
    fallido: bool


class AlertaResponse(BaseModel):
    clave: str
    activa: bool
    fechaExpiracion: datetime | None
    fechaResolucion: datetime | None
    motivoResolucion: Literal["EMISOR", "EXPIRACION"] | None


class DetalleNotificacionResponse(ItemNotificacionResponse):
    fechaPublicacion: datetime | None
    intentosPublicacion: int
    fechaEntrega: datetime | None  # null si aún no se entregó
    intentosEntrega: int
    proximoIntentoEntrega: datetime | None
    fechaLectura: datetime | None  # null si no se ha leído
    correos: list[CorreoResponse]
    alerta: AlertaResponse | None

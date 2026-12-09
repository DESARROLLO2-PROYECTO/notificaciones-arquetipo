"""Entidades y puertos del dominio. La infraestructura los implementa."""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from types import TracebackType
from typing import Any, Protocol
from uuid import UUID, uuid4


@dataclass(frozen=True)
class Equipo:
    nombre: str
    es_admin: bool
    id: int | None = None


class EquipoRepository(Protocol):
    def crear(self, equipo: Equipo) -> Equipo: ...

    def obtener(self, id: int) -> Equipo | None: ...

    def obtener_por_nombre(self, nombre: str) -> Equipo | None: ...


@dataclass(frozen=True)
class NuevaApiKey:
    equipo_id: int
    hash: str = field(repr=False)
    creada_at: datetime


@dataclass(frozen=True)
class ResumenApiKey:
    """Lo que se puede ver de una llave: nunca su valor, solo con qué identificarla."""

    id: int
    rol: str
    prefijo: str  # primeros 8 caracteres de su hash
    activa: bool
    creada_at: datetime


class ApiKeyRepository(Protocol):
    def bloquear_equipo(self, rol: str) -> int:
        """Bloquea el equipo hasta terminar la transacción de generación."""
        ...

    def contar_activas(self, equipo_id: int) -> int: ...

    def crear(self, llave: NuevaApiKey) -> int: ...

    def desactivar(self, id: int) -> bool:
        """Devuelve False si no existe; desactivar otra vez es idempotente."""
        ...

    def listar(self) -> list[ResumenApiKey]: ...


@dataclass(frozen=True)
class TipoNotificacion:
    """Define un tipo de notificación entre equipos."""

    campo_clave: str | None  # sin clave, el tipo tiene una sola alerta
    ttl_alerta_min: int
    activo: bool
    codigo: str
    equipo_emisor_id: int
    equipo_destino_id: int
    schema: dict[str, Any] | list[str] | None = None


class TipoNotificacionRepository(Protocol):
    def crear(self, tipo_notificacion: TipoNotificacion) -> TipoNotificacion: ...
    def obtener_por_codigo(self, codigo: str) -> TipoNotificacion | None: ...


@dataclass(frozen=True)
class NuevoDestinatario:
    equipo_id: int
    nombre: str
    correo: str
    tipos: tuple[str, ...]
    creado_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class DestinatarioCorreo:
    id: int
    nombre: str
    correo: str


@dataclass(frozen=True)
class DestinatarioListado:
    id: int
    nombre: str
    correo: str
    tipos: tuple[str, ...]
    activo: bool
    fecha_registro: datetime


class DestinatarioRepository(Protocol):
    def crear(self, destinatario: NuevoDestinatario) -> int: ...
    def activos_por_tipo(self, tipo: str) -> list[DestinatarioCorreo]: ...
    def obtener_equipo_id(self, id: int) -> int | None: ...
    def actualizar(
        self,
        id: int,
        *,
        nombre: str | None = None,
        tipos: tuple[str, ...] | None = None,
        activo: bool | None = None,
    ) -> None: ...

    def listar(
        self,
        *,
        equipo_id: int | None,
        activo: bool | None,
        limite: int,
        desplazamiento: int,
    ) -> tuple[list[DestinatarioListado], int]: ...


@dataclass(frozen=True)
class EnvioCorreo:
    notificacion_id: UUID
    destinatario: DestinatarioCorreo
    intentos: int


@dataclass(frozen=True)
class CorreoNotificacion:
    destinatario: str
    nombre: str
    asunto: str
    cuerpo: str
    clave_idempotencia: UUID


@dataclass(frozen=True)
class EstadoCorreo:
    correo: str
    fecha_envio: datetime | None
    intentos: int
    fallido: bool


class EnviadorCorreo(Protocol):
    def enviar(self, correo: CorreoNotificacion) -> None: ...


class EnvioCorreoRepository(Protocol):
    def programar(
        self, notificacion_id: UUID, destinatarios: list[DestinatarioCorreo], ahora: datetime
    ) -> None: ...

    def tomar_pendiente(self, ahora: datetime, notificacion_id: UUID | None) -> EnvioCorreo | None:
        """Bloquea un envío elegible hasta que finalice la transacción."""
        ...

    def guardar_resultado(
        self,
        envio: EnvioCorreo,
        *,
        intentos: int,
        enviado_at: datetime | None = None,
        proximo_intento_at: datetime | None = None,
        fallido: bool = False,
    ) -> None: ...

    def listar_por_notificacion(self, notificacion_id: UUID) -> list[EstadoCorreo]:
        """Estado del correo por destinatario, en orden de alta del destinatario (HU-NOT-09)."""
        ...


@dataclass(frozen=True)
class Callback:
    """URL donde un equipo recibe sus notificaciones; hay uno por equipo."""

    id: int
    equipo_id: int
    url: str
    secreto: str = field(repr=False)  # en claro: HU-NOT-17 lo necesita para firmar cada entrega
    activo: bool
    actualizado_at: datetime


class CallbackRepository(Protocol):
    def obtener_por_equipo(self, equipo_id: int, bloquear: bool = False) -> Callback | None:
        """Con bloquear, la fila queda bloqueada hasta terminar la transacción."""
        ...

    def crear(self, equipo_id: int, url: str, secreto: str, ahora: datetime) -> Callback | None:
        """Devuelve None si el equipo ya tenía callback (por ejemplo, una solicitud simultánea)."""
        ...

    def actualizar(
        self,
        equipo_id: int,
        ahora: datetime,
        *,
        url: str | None = None,
        secreto: str | None = None,
        activo: bool | None = None,
    ) -> Callback:
        """Cambia solo lo indicado y deja `ahora` como fecha de actualización."""
        ...


class ClienteWebhook(Protocol):
    def enviar(self, url: str, cuerpo: bytes, cabeceras: dict[str, str], timeout_s: float) -> int:
        """Hace el POST y devuelve el código HTTP, sin leer el cuerpo de la respuesta.

        Lanza ErrorEntrega si el destino no responde a tiempo o no se puede conectar.
        """
        ...


class ResolutorDns(Protocol):
    def resolver(self, nombre: str) -> list[str]:
        """Direcciones IP de un nombre de equipo; lanza OSError si no resuelve."""
        ...


@dataclass(frozen=True)
class Notificacion:
    tipo: str
    equipo_emisor_id: int
    equipo_destino_id: int
    id: UUID = field(default_factory=uuid4)
    creada_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    intentos_publicacion: int = 0
    intentos_entrega: int = 0
    publicada_at: datetime | None = None
    entregada_at: datetime | None = None
    ultimo_error_publicacion: str | None = None
    proximo_intento_entrega_at: datetime | None = None
    ultimo_error_entrega: str | None = None
    leida_at: datetime | None = None
    payload: dict[str, Any] | list[str] | None = None


MAX_INTENTOS_PUBLICACION = 3
MAX_INTENTOS_ENTREGA = 3
ESPERA_REINTENTO_PUBLICACION = timedelta(minutes=1)  # las nuevas las publica su propia solicitud
ESPERA_PRIMERA_ENTREGA = timedelta(minutes=5)
MAX_INTENTOS_ENTREGA = 3  # contando el primero
ESPERA_REINTENTO_ENTREGA = timedelta(minutes=5)
TIMEOUT_ENTREGA_S = 10.0


class NotificacionRepository(Protocol):
    def crear(self, notificacion: Notificacion) -> Notificacion: ...
    def obtener(self, id: UUID) -> Notificacion | None: ...

    def marcar_leida(self, id: UUID, ahora: datetime) -> None: ...

    def bloquear(self, id: UUID) -> None:
        """Toma la fila hasta el commit: quien quiera entregarla espera a que quede publicada."""
        ...

    def marcar_publicada(self, id: UUID, ahora: datetime) -> None:
        """Fija publicada_at y agenda el primer intento de entrega."""
        ...

    def registrar_fallo_publicacion(self, id: UUID, error: str) -> int:
        """Suma un intento de forma atómica y devuelve el total."""
        ...

    def tomar_pendientes_publicacion(self, ahora: datetime, limite: int) -> list[Notificacion]:
        """Sin publicar, con menos de 3 intentos y de más de 1 min, por orden de creación.

        Bloquea las filas hasta terminar la transacción y se salta las ya bloqueadas.
        """
        ...

    def tomar_pendiente_entrega(
        self, ahora: datetime, excluir: Collection[UUID] = ()
    ) -> UUID | None:
        """Publicada, sin entregar, con menos de 3 intentos, próximo intento vencido y destino con
        callback activo; la más vieja.

        Bloquea la fila hasta terminar la transacción y se salta las ya bloqueadas. `excluir`
        evita volver a tomar en la misma pasada las ya procesadas.
        """
        ...

    def obtener_para_entrega(self, id: UUID) -> Notificacion | None:
        """Como `obtener`, pero deja la fila bloqueada hasta terminar la transacción."""
        ...

    def marcar_entregada(self, id: UUID, ahora: datetime) -> None:
        """Fija entregada_at y quita el próximo intento."""
        ...

    def registrar_fallo_entrega(
        self, id: UUID, error: str, proximo_intento_at: datetime | None
    ) -> int:
        """Suma un intento de forma atómica, guarda el error y devuelve el total."""
        ...

    def listar(
        self,
        equipo_destino_id: int | None,
        pagina: int,
        tamano: int,
        tipo: str | None = None,
        desde: datetime | None = None,
        hasta: datetime | None = None,
        leida: bool | None = None,
        producto_id: str | None = None,
        estado: str | None = None,
    ) -> tuple[list[Notificacion], int]:
        """Devuelve (items de la página, total). equipo_destino_id=None => admin (todas)."""
        ...

    def obtener_visible(self, id: UUID, equipo_destino_id: int | None) -> Notificacion | None:
        """Como `obtener`, pero solo si el destino coincide; None = admin (todas).

        Devuelve None tanto si no existe como si pertenece a otro destino, para no revelar
        su existencia. Solo lectura: no bloquea ni modifica la fila.
        """
        ...


"""
Listado ENUM de motivos válidos para la resolución de la alerta
"""


class ResolucionAlerta(StrEnum):
    EMISOR = "EMISOR"
    EXPIRACION = "EXPIRACION"


"""
Clases de item y listado para retorno paginado y filtrado de notificaciones
"""


@dataclass(frozen=True)
class ItemNotificacion:
    id: UUID
    tipo: str
    destino: str
    mensaje: str
    fecha_registro: datetime
    estado: str
    leida: bool
    datos: dict[str, Any]  # campos propios del tipo (productoId, umbral, ...)


@dataclass(frozen=True)
class ListadoNotificaciones:
    items: list[ItemNotificacion]
    pagina: int
    tamano: int
    total_paginas: int
    total: int
    mensaje: str | None = None


@dataclass(frozen=True)
class AlertaDetalle:
    clave: str
    activa: bool
    fecha_expiracion: datetime | None
    fecha_resolucion: datetime | None
    motivo_resolucion: ResolucionAlerta | None


@dataclass(frozen=True)
class DetalleNotificacion:
    item: ItemNotificacion
    fecha_publicacion: datetime | None
    intentos_publicacion: int
    fecha_entrega: datetime | None  # None si aún no se entregó
    intentos_entrega: int
    proximo_intento_entrega: datetime | None
    fecha_lectura: datetime | None  # None si no se ha leído
    correos: list[EstadoCorreo]
    alerta: AlertaDetalle | None  # None si la notificación no generó alerta


@dataclass(frozen=True)
class Alerta:
    tipo: str
    clave: str
    notificacion_id: UUID
    creada_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    expira_at: datetime | None = None
    motivo_resolucion: ResolucionAlerta | None = None
    cerrada_at: datetime | None = None
    id: int | None = None


class AlertaRepository(Protocol):
    def crear(self, alerta: Alerta) -> Alerta: ...
    def obtener_activa(self, tipo: str, clave: str, ahora: datetime) -> Alerta | None: ...

    def resolver(self, id: int, motivo: ResolucionAlerta, ahora: datetime) -> None: ...

    def expirar_vencidas(
        self, ahora: datetime, tipo: str | None = None, clave: str | None = None
    ) -> list[Alerta]:
        """Cierra con motivo EXPIRACION las vencidas en una sola sentencia atómica."""
        ...

    def obtener_por_notificacion(self, notificacion_id: UUID) -> Alerta | None:
        """La alerta asociada a la notificación (la más reciente), o None si no tiene."""
        ...


"""
Permite garantizar unicidad de transacción
"""


class UnitOfWork(Protocol):
    equipos: EquipoRepository
    tipos: TipoNotificacionRepository
    notificaciones: NotificacionRepository
    alertas: AlertaRepository
    destinatarios: DestinatarioRepository
    envios_correo: EnvioCorreoRepository

    def __enter__(self) -> "UnitOfWork": ...
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...


@dataclass(frozen=True)
class MensajeNotificacion:
    """Lo único que viaja por la cola: el worker lee el resto desde la base de datos."""

    notificacion_id: UUID
    tipo: str
    destino: str


class Publicador(Protocol):
    def publicar(self, mensaje: MensajeNotificacion) -> None:
        """Publica el mensaje en la cola de su destino.

        Lanza ColaNoDisponible si el broker no lo confirma.
        """
        ...

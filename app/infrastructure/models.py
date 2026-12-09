"""Modelo ORM (ER del DAS)."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Equipo(Base):
    __tablename__ = "equipos"

    id: Mapped[int] = mapped_column(primary_key=True)
    nombre: Mapped[str] = mapped_column(String(50), unique=True)
    es_admin: Mapped[bool]


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = (Index("ix_api_keys_equipo_id_activa", "equipo_id", "activa"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    equipo_id: Mapped[int] = mapped_column(ForeignKey("equipos.id"))
    hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefijo: Mapped[str] = mapped_column(String(16))
    activa: Mapped[bool]
    creada_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TipoNotificacion(Base):
    __tablename__ = "tipos_notificacion"
    __table_args__ = (CheckConstraint("ttl_alerta_min >= 1", name="ck_tipos_ttl_positivo"),)

    codigo: Mapped[str] = mapped_column(String(60), primary_key=True)
    equipo_emisor_id: Mapped[int] = mapped_column(ForeignKey("equipos.id"))
    equipo_destino_id: Mapped[int] = mapped_column(ForeignKey("equipos.id"))
    schema: Mapped[dict[str, Any] | list[str]] = mapped_column(JSONB)
    campo_clave: Mapped[str | None] = mapped_column(String(60))  # sin clave: una alerta por tipo
    ttl_alerta_min: Mapped[int] = mapped_column(Integer)
    activo: Mapped[bool] = mapped_column(Boolean)


class Destinatario(Base):
    __tablename__ = "destinatarios"

    id: Mapped[int] = mapped_column(primary_key=True)
    equipo_id: Mapped[int] = mapped_column(ForeignKey("equipos.id"))
    nombre: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(254))
    activo: Mapped[bool]
    creado_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_destinatarios_equipo_creado_at", "equipo_id", "creado_at"),
        Index(
            "uq_destinatarios_email_activo",
            func.lower(email),
            unique=True,
            postgresql_where=text("activo"),
        ),
    )


class DestinatarioTipo(Base):
    __tablename__ = "destinatario_tipos"

    destinatario_id: Mapped[int] = mapped_column(ForeignKey("destinatarios.id"), primary_key=True)
    tipo_codigo: Mapped[str] = mapped_column(
        ForeignKey("tipos_notificacion.codigo"), primary_key=True
    )


class Callback(Base):
    __tablename__ = "callbacks"
    __table_args__ = (UniqueConstraint("equipo_id", name="uq_callbacks_equipo_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    equipo_id: Mapped[int] = mapped_column(ForeignKey("equipos.id"))
    url: Mapped[str] = mapped_column(Text)
    secreto: Mapped[str] = mapped_column(String(128))
    activo: Mapped[bool]
    actualizado_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Notificacion(Base):
    __tablename__ = "notificaciones"
    __table_args__ = (
        Index("ix_notificaciones_creada_at", "creada_at"),
        Index("ix_notificaciones_tipo", "tipo"),
        Index("ix_notificaciones_equipo_destino_id", "equipo_destino_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    tipo: Mapped[str] = mapped_column(String(60), ForeignKey("tipos_notificacion.codigo"))
    creada_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
    )
    intentos_publicacion: Mapped[int] = mapped_column(Integer, default=0)
    intentos_entrega: Mapped[int] = mapped_column(Integer, default=0)
    publicada_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ultimo_error_publicacion: Mapped[str | None] = mapped_column(Text)
    entregada_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    proximo_intento_entrega_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ultimo_error_entrega: Mapped[str | None] = mapped_column(Text)
    leida_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    equipo_emisor_id: Mapped[int] = mapped_column(ForeignKey("equipos.id"))
    equipo_destino_id: Mapped[int] = mapped_column(ForeignKey("equipos.id"))
    payload: Mapped[dict[str, Any] | list[str]] = mapped_column(JSONB)


class EnvioCorreo(Base):
    __tablename__ = "envios_correo"

    notificacion_id: Mapped[UUID] = mapped_column(ForeignKey("notificaciones.id"), primary_key=True)
    destinatario_id: Mapped[int] = mapped_column(ForeignKey("destinatarios.id"), primary_key=True)
    enviado_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    intentos: Mapped[int] = mapped_column(server_default=text("0"))
    fallido: Mapped[bool] = mapped_column(server_default=text("false"))
    proximo_intento_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("intentos BETWEEN 0 AND 3", name="ck_envios_correo_intentos"),
        Index(
            "ix_envios_correo_pendientes",
            "proximo_intento_at",
            postgresql_where=text("proximo_intento_at IS NOT NULL"),
        ),
    )


class Alerta(Base):
    __tablename__ = "alertas"

    id: Mapped[int] = mapped_column(primary_key=True)
    tipo: Mapped[str] = mapped_column(String(60), ForeignKey("tipos_notificacion.codigo"))
    clave: Mapped[str] = mapped_column(String(100), index=True)
    notificacion_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("notificaciones.id"))
    creada_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
    )
    expira_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cerrada_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motivo_resolucion: Mapped[str | None] = mapped_column(String(30))  # EMISOR | EXPIRACION
    __table_args__ = (
        Index(
            "uq_alerta_activa_tipo_clave",
            "tipo",
            "clave",
            unique=True,
            postgresql_where=text("cerrada_at IS NULL"),
        ),
        UniqueConstraint("notificacion_id", name="uq_alertas_notificacion_id"),
        CheckConstraint("motivo_resolucion IN ('EMISOR', 'EXPIRACION')", name="ck_alertas_motivo"),
        CheckConstraint(
            "(cerrada_at IS NULL) = (motivo_resolucion IS NULL)", name="ck_alertas_cierre_coherente"
        ),
    )

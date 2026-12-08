"""Crea el seguimiento de los envíos de correo por destinatario.

Revision ID: 0010_envios_correo
Revises: 0009_callbacks
"""

import sqlalchemy as sa
from alembic import op

revision = "0010_envios_correo"
down_revision = "0009_callbacks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "envios_correo",
        sa.Column(
            "notificacion_id", sa.Uuid(), sa.ForeignKey("notificaciones.id"), primary_key=True
        ),
        sa.Column(
            "destinatario_id", sa.Integer(), sa.ForeignKey("destinatarios.id"), primary_key=True
        ),
        sa.Column("enviado_at", sa.DateTime(timezone=True)),
        sa.Column("intentos", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("fallido", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("proximo_intento_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("intentos BETWEEN 0 AND 3", name="ck_envios_correo_intentos"),
    )
    op.create_index(
        "ix_envios_correo_pendientes",
        "envios_correo",
        ["proximo_intento_at"],
        postgresql_where=sa.text("proximo_intento_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("envios_correo")

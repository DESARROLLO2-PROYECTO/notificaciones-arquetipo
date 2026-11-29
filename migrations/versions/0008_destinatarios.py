"""crea destinatarios y sus tipos

Revision ID: 0008_destinatarios
Revises: 0007_alineacion_er
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_destinatarios"
down_revision = "0007_alineacion_er"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "destinatarios",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("equipo_id", sa.Integer(), sa.ForeignKey("equipos.id"), nullable=False),
        sa.Column("nombre", sa.String(120), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("activo", sa.Boolean(), nullable=False),
        sa.Column("creado_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "uq_destinatarios_email_activo",
        "destinatarios",
        [sa.text("lower(email)")],
        unique=True,
        postgresql_where=sa.text("activo"),
    )
    op.create_table(
        "destinatario_tipos",
        sa.Column(
            "destinatario_id", sa.Integer(), sa.ForeignKey("destinatarios.id"), primary_key=True
        ),
        sa.Column(
            "tipo_codigo",
            sa.String(60),
            sa.ForeignKey("tipos_notificacion.codigo"),
            primary_key=True,
        ),
    )


def downgrade() -> None:
    op.drop_table("destinatario_tipos")
    op.drop_table("destinatarios")

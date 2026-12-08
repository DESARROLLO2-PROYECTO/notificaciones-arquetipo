"""Agrega el índice para listar destinatarios por equipo y fecha.

Revision ID: 0012_indice_destinatarios
Revises: 0011_tipo_acumulacion_pedidos
"""

from alembic import op

revision = "0012_indice_destinatarios"
down_revision = "0011_tipo_acumulacion_pedidos"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_destinatarios_equipo_creado_at", "destinatarios", ["equipo_id", "creado_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_destinatarios_equipo_creado_at", table_name="destinatarios")

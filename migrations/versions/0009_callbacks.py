"""crea callbacks: la URL donde cada equipo recibe sus notificaciones

Revision ID: 0009_callbacks
Revises: 0008_destinatarios
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_callbacks"
down_revision = "0008_destinatarios"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "callbacks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("equipo_id", sa.Integer(), sa.ForeignKey("equipos.id"), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("secreto", sa.String(128), nullable=False),
        sa.Column("activo", sa.Boolean(), nullable=False),
        sa.Column("actualizado_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("equipo_id", name="uq_callbacks_equipo_id"),
    )


def downgrade() -> None:
    op.drop_table("callbacks")

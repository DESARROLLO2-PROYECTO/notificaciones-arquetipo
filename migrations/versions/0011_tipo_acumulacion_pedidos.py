"""siembra el tipo de notificacion ACUMULACION_PEDIDOS

Revision ID: 0011_tipo_acumulacion_pedidos
Revises: 0010_envios_correo
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_tipo_acumulacion_pedidos"
down_revision: str | Sequence[str] | None = "0010_envios_correo"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Emisor y destino: inventario; sin campo clave (una sola alerta activa del tipo);
    # ttl de 60 min por defecto (HU-NOT-06).
    op.execute(
        sa.text(
            """
            INSERT INTO tipos_notificacion
                (codigo, equipo_emisor_id, equipo_destino_id, schema,
                 campo_clave, ttl_alerta_min, activo)
            VALUES (
                'ACUMULACION_PEDIDOS',
                (SELECT id FROM equipos WHERE nombre = 'inventario'),
                (SELECT id FROM equipos WHERE nombre = 'inventario'),
                CAST('["cantidadPedidos", "umbral"]' AS json),
                NULL,
                60,
                true
            )
            ON CONFLICT (codigo) DO NOTHING
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM tipos_notificacion WHERE codigo = 'ACUMULACION_PEDIDOS'"))

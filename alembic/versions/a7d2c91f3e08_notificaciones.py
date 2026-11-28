"""notificaciones (Etapa Resultado: cola de avisos al abogado)

Crea `notificaciones` con FK compuestas de tenancy a `revisiones` y
`usuarios` (patrón de A5.3) y `UNIQUE (organizacion_id, revision_id,
destinatario_usuario_id, canal)`, que hace idempotente encolar la misma novedad
dos veces.

Solo añade una tabla vacía: no toca datos existentes. El `downgrade` aborta si
hay filas: son el registro de qué se avisó y a quién.

Revision ID: a7d2c91f3e08
Revises: c3a1d7e92b40
Create Date: 2026-11-28 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7d2c91f3e08'
down_revision: Union[str, Sequence[str], None] = 'c3a1d7e92b40'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "notificaciones",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "creado_en", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("organizacion_id", sa.Uuid(), nullable=False),
        sa.Column("revision_id", sa.Uuid(), nullable=False),
        sa.Column("destinatario_usuario_id", sa.Uuid(), nullable=False),
        sa.Column("canal", sa.String(length=20), nullable=False),
        sa.Column("estado", sa.String(length=20), nullable=False),
        sa.Column("intentos", sa.Integer(), nullable=False),
        sa.Column("enviada_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["organizacion_id"], ["organizaciones.id"]),
        sa.ForeignKeyConstraint(
            ["organizacion_id", "revision_id"],
            ["revisiones.organizacion_id", "revisiones.id"],
            name="fk_notificaciones_revision_organizacion",
        ),
        sa.ForeignKeyConstraint(
            ["organizacion_id", "destinatario_usuario_id"],
            ["usuarios.organizacion_id", "usuarios.id"],
            name="fk_notificaciones_destinatario_organizacion",
        ),
        sa.UniqueConstraint(
            "organizacion_id",
            "revision_id",
            "destinatario_usuario_id",
            "canal",
            name="uq_notificaciones_revision_destinatario_canal",
        ),
        sa.CheckConstraint("canal IN ('email')", name="ck_notificaciones_canal"),
        sa.CheckConstraint(
            "estado IN ('pendiente', 'enviada', 'fallida')", name="ck_notificaciones_estado"
        ),
    )
    op.create_index(op.f("ix_notificaciones_organizacion_id"), "notificaciones", ["organizacion_id"])
    op.create_index(op.f("ix_notificaciones_revision_id"), "notificaciones", ["revision_id"])
    op.create_index(
        op.f("ix_notificaciones_destinatario_usuario_id"),
        "notificaciones",
        ["destinatario_usuario_id"],
    )


def downgrade() -> None:
    """Downgrade schema."""
    filas = op.get_bind().execute(sa.text("SELECT count(*) FROM notificaciones")).scalar_one()
    if filas:
        raise RuntimeError(
            f"No se puede revertir: notificaciones tiene {filas} fila(s). Son el registro de "
            "qué se avisó y a quién; no se borran en silencio."
        )
    op.drop_index(op.f("ix_notificaciones_destinatario_usuario_id"), table_name="notificaciones")
    op.drop_index(op.f("ix_notificaciones_revision_id"), table_name="notificaciones")
    op.drop_index(op.f("ix_notificaciones_organizacion_id"), table_name="notificaciones")
    op.drop_table("notificaciones")

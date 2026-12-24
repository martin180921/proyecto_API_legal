"""tokens_usuario (invitaciones y restablecimiento de contraseña)

Tabla nueva y vacía, más `usuarios.sesiones_desde` (nullable: no toca datos existentes). Guarda solo el hash del token.

Revision ID: d4e8b1f27a65
Revises: a7d2c91f3e08
Create Date: 2026-12-24 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd4e8b1f27a65'
down_revision: Union[str, Sequence[str], None] = 'a7d2c91f3e08'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("usuarios", sa.Column("sesiones_desde", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "tokens_usuario",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("creado_en", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("organizacion_id", sa.Uuid(), nullable=False),
        sa.Column("tipo", sa.String(length=20), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("nombre", sa.String(length=255), nullable=True),
        sa.Column("usuario_id", sa.Uuid(), nullable=True),
        sa.Column("creado_por_usuario_id", sa.Uuid(), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expira_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("usado_en", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["organizacion_id"], ["organizaciones.id"]),
        sa.UniqueConstraint("token_hash"),
        sa.CheckConstraint("tipo IN ('invitacion', 'restablecer')", name="ck_tokens_usuario_tipo"),
    )
    op.create_index(op.f("ix_tokens_usuario_organizacion_id"), "tokens_usuario", ["organizacion_id"])
    op.create_index(op.f("ix_tokens_usuario_usuario_id"), "tokens_usuario", ["usuario_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_tokens_usuario_usuario_id"), table_name="tokens_usuario")
    op.drop_index(op.f("ix_tokens_usuario_organizacion_id"), table_name="tokens_usuario")
    op.drop_table("tokens_usuario")
    op.drop_column("usuarios", "sesiones_desde")

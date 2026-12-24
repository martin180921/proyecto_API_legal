"""roles de usuario: `usuarios.rol` y `tokens_usuario.rol`

Dos columnas de texto con CHECK. Los usuarios que ya existen quedan como
`admin`: hasta hoy cualquiera podía invitar y desactivar, y nadie debe perder
acceso con el despliegue; después un admin baja a quien corresponda. Los nuevos,
y las invitaciones pendientes, son `miembro` salvo que se diga otra cosa.

El `server_default` se queda: durante el despliegue la versión anterior del
código sigue insertando usuarios sin conocer la columna.

Revision ID: f6b3d0a52c84
Revises: e5a2c9d41b73
Create Date: 2026-12-24 19:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f6b3d0a52c84'
down_revision: Union[str, Sequence[str], None] = 'e5a2c9d41b73'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for tabla in ("usuarios", "tokens_usuario"):
        op.add_column(
            tabla,
            sa.Column("rol", sa.String(length=20), server_default="miembro", nullable=False),
        )
        op.create_check_constraint(f"ck_{tabla}_rol", tabla, "rol IN ('admin', 'miembro')")
    op.execute("UPDATE usuarios SET rol = 'admin'")


def downgrade() -> None:
    for tabla in ("tokens_usuario", "usuarios"):
        op.drop_constraint(f"ck_{tabla}_rol", tabla, type_="check")
        op.drop_column(tabla, "rol")

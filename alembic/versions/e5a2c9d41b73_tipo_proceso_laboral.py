"""tipo_proceso admite 'laboral'

Solo amplía la CHECK de `expedientes.tipo_proceso`; no toca filas.

Revision ID: e5a2c9d41b73
Revises: d4e8b1f27a65
Create Date: 2026-12-24 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5a2c9d41b73'
down_revision: Union[str, Sequence[str], None] = 'd4e8b1f27a65'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NOMBRE = "ck_expedientes_tipo_proceso"


def upgrade() -> None:
    op.drop_constraint(_NOMBRE, "expedientes", type_="check")
    op.create_check_constraint(
        _NOMBRE, "expedientes", "tipo_proceso IN ('civil', 'administrativo', 'laboral')"
    )


def downgrade() -> None:
    filas = op.get_bind().execute(
        sa.text("SELECT count(*) FROM expedientes WHERE tipo_proceso = 'laboral'")
    ).scalar_one()
    if filas:
        raise RuntimeError(f"No se puede revertir: hay {filas} expediente(s) laboral(es).")
    op.drop_constraint(_NOMBRE, "expedientes", type_="check")
    op.create_check_constraint(_NOMBRE, "expedientes", "tipo_proceso IN ('civil', 'administrativo')")

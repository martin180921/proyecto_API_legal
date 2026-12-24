"""Tokens de un solo uso para invitar usuarios y restablecer contraseñas.

Se guarda solo el hash SHA-256 del token (el original viaja una vez, por correo
o en la respuesta al que invita): una fuga de la tabla no entrega enlaces
utilizables. Ver [[Acceso por correo — invitación y recuperación]] (bóveda).

`tipo`: `invitacion` (crea un usuario nuevo; `usuario_id` NULL, `nombre`
sugerido opcional) o `restablecer` (cambia la contraseña de `usuario_id`).
"""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.base import TenantMixin
from app.models.usuario import RolUsuario, tipo_rol


class TokenUsuario(Base, TenantMixin):
    __tablename__ = "tokens_usuario"

    __table_args__ = (
        CheckConstraint("tipo IN ('invitacion', 'restablecer')", name="ck_tokens_usuario_tipo"),
        CheckConstraint("rol IN ('admin', 'miembro')", name="ck_tokens_usuario_rol"),
    )

    tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    nombre: Mapped[str | None] = mapped_column(String(255), nullable=True)
    usuario_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    creado_por_usuario_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # Rol con el que entra el invitado; sin efecto en `restablecer`.
    rol: Mapped[RolUsuario] = mapped_column(
        tipo_rol(), nullable=False, default=RolUsuario.MIEMBRO, server_default="miembro"
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expira_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    usado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

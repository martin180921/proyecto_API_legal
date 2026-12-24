"""Usuario de la plataforma. Pertenece a una organización (TenantMixin).

`contrasena_hash` solo almacena el hash — el hash/verificación en sí (bcrypt)
y los endpoints de auth son T4, fuera de esta tarea.

**El email es único por organización, no globalmente**
([[Email único por organización, no global]], bóveda, 2026-08-05). La misma
persona puede existir en dos firmas con el mismo correo. Consecuencia directa
para T4: el login no puede resolver al usuario solo con el email — necesita
además la organización (subdominio o campo explícito).

`nombre` (A.2.4, Bloque A3, 2026-08-21) hace falta para la regla 7 de Juan
Diego: alerta por correo al abogado responsable de un expediente
(`Expediente.responsable_usuario_id`) necesita un nombre a quien dirigirse,
no solo un email. Obligatorio: la migración hace *backfill* de los usuarios
existentes a partir de la parte local de su email, porque no hay forma de
confirmar contra producción (fuera de alcance de esta sesión) cuántos
usuarios reales existen hoy sin nombre.

`activo` (A.1.3, Bloque A3, 2026-08-21) es lo que permite revocar el acceso
de un usuario sin esperar a que expire su JWT (hasta 8 horas): las rutas que
mutan datos usan `usuario_actual_verificado`
(`app/core/security.py`), que comprueba este campo contra la base en cada
petición.

`rol` ([[Roles de usuario — administrador y miembro]], 2026-12-24): solo un
`admin` invita, desactiva o cambia el rol de otros. Todo lo demás (expedientes)
lo hace cualquier usuario activo. No viaja en el JWT: se lee de la base en cada
petición, así que quitarle el rol a alguien surte efecto de inmediato.
"""
import enum
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, String, UniqueConstraint
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.base import TenantMixin


class RolUsuario(str, enum.Enum):
    ADMIN = "admin"
    MIEMBRO = "miembro"


def tipo_rol() -> SAEnum:
    """Tipo de columna compartido con `TokenUsuario.rol` (texto + CHECK)."""
    return SAEnum(
        RolUsuario,
        name="rol_usuario",
        native_enum=False,
        length=20,
        create_constraint=False,
        values_callable=lambda enum_cls: [miembro.value for miembro in enum_cls],
    )


class Usuario(Base, TenantMixin):
    __tablename__ = "usuarios"

    __table_args__ = (
        UniqueConstraint("organizacion_id", "email", name="uq_usuarios_organizacion_email"),
        CheckConstraint("rol IN ('admin', 'miembro')", name="ck_usuarios_rol"),
    )

    # Índice no único: sirve para buscar por email dentro de una organización.
    # La unicidad la impone `uq_usuarios_organizacion_email`, no este índice.
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    nombre: Mapped[str] = mapped_column(String(255), nullable=False)
    contrasena_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Por defecto el rol con menos permisos: olvidarse de fijarlo no regala nada.
    rol: Mapped[RolUsuario] = mapped_column(
        tipo_rol(), nullable=False, default=RolUsuario.MIEMBRO, server_default="miembro"
    )
    # Si está fijada, un JWT emitido antes de este instante ya no vale: así
    # cambiar o restablecer la contraseña corta las sesiones anteriores en vez
    # de dejarlas vivas hasta 8 h. NULL = sin corte (usuarios previos).
    sesiones_desde: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

"""Cola de avisos al abogado (Etapa Resultado, regla 7 de Juan Diego).

El revisor/job **encola**; un emisor **envía**. Es la costura que deja
webhooks, WhatsApp o un resumen diario como canales nuevos y no como una
reescritura, y da reintentos y trazabilidad: cada intento deja `intentos`,
`estado` y, si falló, el motivo corto en `error`.

Una fila por `(revision, destinatario, canal)`: el `UNIQUE` hace idempotente
encolar dos veces la misma novedad (un job repetido no manda el correo doble).
Solo se encolan revisiones `con_novedad`. No guarda el texto del correo: se
compone al enviar desde `actuaciones`, que es la fuente de verdad.
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.base import TenantMixin


class CanalNotificacion(str, enum.Enum):
    EMAIL = "email"


class EstadoNotificacion(str, enum.Enum):
    PENDIENTE = "pendiente"
    ENVIADA = "enviada"
    FALLIDA = "fallida"


def _enum(clase, nombre: str, largo: int):
    return SAEnum(
        clase,
        name=nombre,
        native_enum=False,
        length=largo,
        create_constraint=False,
        values_callable=lambda enum_cls: [m.value for m in enum_cls],
    )


class Notificacion(Base, TenantMixin):
    __tablename__ = "notificaciones"

    __table_args__ = (
        UniqueConstraint(
            "organizacion_id",
            "revision_id",
            "destinatario_usuario_id",
            "canal",
            name="uq_notificaciones_revision_destinatario_canal",
        ),
        ForeignKeyConstraint(
            ["organizacion_id", "revision_id"],
            ["revisiones.organizacion_id", "revisiones.id"],
            name="fk_notificaciones_revision_organizacion",
        ),
        ForeignKeyConstraint(
            ["organizacion_id", "destinatario_usuario_id"],
            ["usuarios.organizacion_id", "usuarios.id"],
            name="fk_notificaciones_destinatario_organizacion",
        ),
        CheckConstraint("canal IN ('email')", name="ck_notificaciones_canal"),
        CheckConstraint(
            "estado IN ('pendiente', 'enviada', 'fallida')", name="ck_notificaciones_estado"
        ),
    )

    revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    destinatario_usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    canal: Mapped[CanalNotificacion] = mapped_column(
        _enum(CanalNotificacion, "canal_notificacion", 20), nullable=False
    )
    estado: Mapped[EstadoNotificacion] = mapped_column(
        _enum(EstadoNotificacion, "estado_notificacion", 20),
        nullable=False,
        default=EstadoNotificacion.PENDIENTE,
    )
    intentos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enviada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)

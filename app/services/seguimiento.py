"""Lectura del seguimiento de un expediente: actuaciones, revisiones e
historial. Todo filtrado por `organizacion_id` (las tablas ya llevan FK
compuesta de tenancy). Solo lectura: ninguna mutación, ningún evento de
auditoría. El llamador comprueba antes que el expediente es de la
organización (404 si no)."""
import uuid
from datetime import datetime

from sqlalchemy import String, cast, func, literal, select, union_all
from sqlalchemy.orm import Session

from app.models.actuacion import Actuacion
from app.models.evento_auditoria import EventoAuditoria
from app.models.proceso_fuente import ProcesoFuente
from app.models.revision import ResultadoRevision, Revision
from app.schemas.seguimiento import EventoHistorial


def actuaciones(
    db: Session, organizacion_id: uuid.UUID, expediente_id: uuid.UUID, limit: int, offset: int
) -> tuple[list[Actuacion], int]:
    base = (
        select(Actuacion)
        .join(ProcesoFuente, ProcesoFuente.id == Actuacion.proceso_fuente_id)
        .where(
            Actuacion.organizacion_id == organizacion_id,
            ProcesoFuente.organizacion_id == organizacion_id,
            ProcesoFuente.expediente_id == expediente_id,
        )
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    filas = db.scalars(
        base.order_by(Actuacion.fecha_actuacion.desc(), Actuacion.id_externo.desc(), Actuacion.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return list(filas), total


def revisiones(
    db: Session, organizacion_id: uuid.UUID, expediente_id: uuid.UUID, limit: int, offset: int
) -> tuple[list[Revision], int, datetime | None, datetime | None]:
    donde = (Revision.organizacion_id == organizacion_id, Revision.expediente_id == expediente_id)
    total = db.scalar(select(func.count()).select_from(Revision).where(*donde)) or 0
    filas = db.scalars(
        select(Revision)
        .where(*donde)
        .order_by(Revision.revisado_en.desc(), Revision.id)
        .limit(limit)
        .offset(offset)
    ).all()
    verificadas = (ResultadoRevision.CON_NOVEDAD, ResultadoRevision.SIN_NOVEDAD)
    ultima_verificacion = db.scalar(
        select(func.max(Revision.revisado_en)).where(*donde, Revision.resultado.in_(verificadas))
    )
    ultima_novedad = db.scalar(
        select(func.max(Revision.revisado_en)).where(
            *donde, Revision.resultado == ResultadoRevision.CON_NOVEDAD
        )
    )
    return list(filas), total, ultima_verificacion, ultima_novedad


def historial(
    db: Session, organizacion_id: uuid.UUID, expediente_id: uuid.UUID, limit: int, offset: int
) -> tuple[list[EventoHistorial], int]:
    """Actuaciones + revisiones + auditoría del expediente en una sola línea
    de tiempo, la más reciente primero. Una UNION ALL: la paginación es de
    la base, no de Python."""
    de_actuaciones = (
        select(
            literal("actuacion").label("clase"),
            Actuacion.id.label("id"),
            Actuacion.fecha_actuacion.label("fecha"),
            Actuacion.tipo.label("resumen"),
            Actuacion.anotacion.label("detalle"),
        )
        .join(ProcesoFuente, ProcesoFuente.id == Actuacion.proceso_fuente_id)
        .where(
            Actuacion.organizacion_id == organizacion_id,
            ProcesoFuente.organizacion_id == organizacion_id,
            ProcesoFuente.expediente_id == expediente_id,
        )
    )
    de_revisiones = select(
        literal("revision").label("clase"),
        Revision.id.label("id"),
        Revision.revisado_en.label("fecha"),
        cast(Revision.resultado, String).label("resumen"),
        Revision.detalle.label("detalle"),
    ).where(Revision.organizacion_id == organizacion_id, Revision.expediente_id == expediente_id)
    de_auditoria = select(
        literal("auditoria").label("clase"),
        EventoAuditoria.id.label("id"),
        EventoAuditoria.creado_en.label("fecha"),
        EventoAuditoria.accion.label("resumen"),
        cast(literal(None), String).label("detalle"),
    ).where(
        EventoAuditoria.organizacion_id == organizacion_id,
        EventoAuditoria.entidad == "expediente",
        EventoAuditoria.entidad_id == expediente_id,
    )
    union = union_all(de_actuaciones, de_revisiones, de_auditoria).subquery()
    total = db.scalar(select(func.count()).select_from(union)) or 0
    filas = db.execute(
        select(union).order_by(union.c.fecha.desc(), union.c.id).limit(limit).offset(offset)
    ).all()
    return [
        EventoHistorial(
            clase=f.clase, id=f.id, fecha=f.fecha, resumen=f.resumen, detalle=f.detalle
        )
        for f in filas
    ], total

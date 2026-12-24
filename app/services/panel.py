"""Lectura para `GET /v1/panel` y para el estado de revisión de cada fila de
la lista. Solo lee; todo filtrado por `organizacion_id`."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.actuacion import Actuacion
from app.models.expediente import Expediente, Seguimiento
from app.models.proceso_fuente import ProcesoFuente
from app.models.revision import ResultadoRevision, Revision
from app.schemas.estado_fuentes import ConteoResultados
from app.schemas.expediente import UltimaRevision
from app.schemas.panel import ActuacionNueva, AtencionPanel, NovedadPanel, PanelResponse
from app.services import estado_fuentes
from app.services.clasificador import clasificar, requiere_atencion
from app.services.grupos import grupo_de

MAX_NOVEDADES = 50
MAX_ATENCION = 50
MAX_ACTUACIONES_POR_NOVEDAD = 5

_VERIFICADAS = (ResultadoRevision.CON_NOVEDAD, ResultadoRevision.SIN_NOVEDAD)


def ultima_revision_de(
    db: Session, organizacion_id: uuid.UUID, ids: list[uuid.UUID]
) -> dict[uuid.UUID, UltimaRevision]:
    """Estado de revisión de varios expedientes con consultas en lote (no una
    por fila): última revisión, última verificación, última novedad y última
    actuación. Un expediente sin ninguna revisión no aparece en el resultado."""
    if not ids:
        return {}
    de_estos = (Revision.organizacion_id == organizacion_id, Revision.expediente_id.in_(ids))

    ultima = {
        r.expediente_id: r
        for r in db.scalars(
            select(Revision)
            .where(*de_estos)
            .distinct(Revision.expediente_id)
            .order_by(Revision.expediente_id, Revision.revisado_en.desc(), Revision.id)
        )
    }
    verificacion = dict(
        db.execute(
            select(Revision.expediente_id, func.max(Revision.revisado_en))
            .where(*de_estos, Revision.resultado.in_(_VERIFICADAS))
            .group_by(Revision.expediente_id)
        ).all()
    )
    novedad = dict(
        db.execute(
            select(Revision.expediente_id, func.max(Revision.revisado_en))
            .where(*de_estos, Revision.resultado == ResultadoRevision.CON_NOVEDAD)
            .group_by(Revision.expediente_id)
        ).all()
    )
    actuacion = {
        f.expediente_id: f
        for f in db.execute(
            select(ProcesoFuente.expediente_id, Actuacion.fecha_actuacion, Actuacion.tipo)
            .join(Actuacion, Actuacion.proceso_fuente_id == ProcesoFuente.id)
            .where(
                ProcesoFuente.organizacion_id == organizacion_id,
                Actuacion.organizacion_id == organizacion_id,
                ProcesoFuente.expediente_id.in_(ids),
            )
            .distinct(ProcesoFuente.expediente_id)
            .order_by(
                ProcesoFuente.expediente_id,
                Actuacion.fecha_actuacion.desc(),
                Actuacion.id_externo.desc(),
            )
        )
    }
    return {
        i: UltimaRevision(
            revisado_en=r.revisado_en,
            resultado=r.resultado,
            ultima_verificacion_en=verificacion.get(i),
            ultima_novedad_en=novedad.get(i),
            ultima_actuacion_fecha=actuacion[i].fecha_actuacion if i in actuacion else None,
            ultima_actuacion_tipo=actuacion[i].tipo if i in actuacion else None,
        )
        for i, r in ultima.items()
    }


def obtener(
    db: Session, organizacion_id: uuid.UUID, dias: int, ahora: datetime | None = None
) -> PanelResponse:
    ahora = ahora or datetime.now(timezone.utc)
    desde = ahora - timedelta(days=dias)
    estado = estado_fuentes.obtener(db, organizacion_id, 1, 0, ahora)

    activos = (Expediente.organizacion_id == organizacion_id, Expediente.activo.is_(True))
    total_activos = db.scalar(select(func.count()).select_from(Expediente).where(*activos)) or 0
    manuales = (
        db.scalar(
            select(func.count())
            .select_from(Expediente)
            .where(*activos, Expediente.seguimiento == Seguimiento.MANUAL)
        )
        or 0
    )

    sin_primera_revision = (
        db.scalar(
            select(func.count())
            .select_from(Expediente)
            .where(
                *activos,
                Expediente.seguimiento == Seguimiento.AUTOMATICO,
                ~select(Revision.id)
                .where(
                    Revision.organizacion_id == Expediente.organizacion_id,
                    Revision.expediente_id == Expediente.id,
                )
                .exists(),
            )
        )
        or 0
    )

    # --- Novedades: expedientes activos con una revisión `con_novedad` en la ventana.
    con_novedad = (
        select(
            Revision.expediente_id.label("expediente_id"),
            func.max(Revision.revisado_en).label("detectada_en"),
        )
        .join(
            Expediente,
            (Expediente.organizacion_id == Revision.organizacion_id)
            & (Expediente.id == Revision.expediente_id),
        )
        .where(
            Revision.organizacion_id == organizacion_id,
            Revision.resultado == ResultadoRevision.CON_NOVEDAD,
            Revision.revisado_en >= desde,
            Expediente.activo.is_(True),
        )
        .group_by(Revision.expediente_id)
        .subquery()
    )
    novedades_total = db.scalar(select(func.count()).select_from(con_novedad)) or 0
    filas = db.execute(
        select(Expediente, con_novedad.c.detectada_en)
        .join(con_novedad, con_novedad.c.expediente_id == Expediente.id)
        .order_by(con_novedad.c.detectada_en.desc(), Expediente.id)
        .limit(MAX_NOVEDADES)
    ).all()

    ids = [e.id for e, _ in filas]
    por_expediente: dict[uuid.UUID, list[Actuacion]] = {i: [] for i in ids}
    if ids:
        nuevas = db.execute(
            select(Actuacion, ProcesoFuente.expediente_id)
            .join(ProcesoFuente, ProcesoFuente.id == Actuacion.proceso_fuente_id)
            .join(Revision, Revision.id == Actuacion.revision_id)
            .where(
                Actuacion.organizacion_id == organizacion_id,
                ProcesoFuente.organizacion_id == organizacion_id,
                Revision.organizacion_id == organizacion_id,
                Revision.resultado == ResultadoRevision.CON_NOVEDAD,
                Revision.revisado_en >= desde,
                ProcesoFuente.expediente_id.in_(ids),
            )
            .order_by(Actuacion.fecha_actuacion.desc(), Actuacion.id_externo.desc())
        ).all()
        for actuacion, expediente_id in nuevas:
            por_expediente[expediente_id].append(actuacion)

    novedades = []
    for expediente, detectada_en in filas:
        todas = por_expediente[expediente.id]
        vistas = [
            ActuacionNueva(
                fecha_actuacion=a.fecha_actuacion,
                tipo=a.tipo,
                anotacion=a.anotacion,
                categoria=clasificar(a.tipo, a.anotacion),
                requiere_atencion=requiere_atencion(clasificar(a.tipo, a.anotacion)),
                con_documentos=a.con_documentos,
            )
            for a in todas[:MAX_ACTUACIONES_POR_NOVEDAD]
        ]
        novedades.append(
            NovedadPanel(
                expediente_id=expediente.id,
                identificador=expediente.identificador,
                grupo=grupo_de(expediente.tipo_identificador, expediente.tipo_proceso),
                juzgado=expediente.juzgado,
                despacho=expediente.despacho,
                detectada_en=detectada_en,
                actuaciones=vistas,
                actuaciones_total=len(todas),
                requiere_atencion=any(v.requiere_atencion for v in vistas),
            )
        )
    # Lo que pide atención primero; dentro de cada bloque, lo más reciente.
    novedades.sort(key=lambda n: (not n.requiere_atencion, -n.detectada_en.timestamp()))

    # --- Atención: lo que la última corrida no pudo verificar.
    atencion: list[AtencionPanel] = []
    atencion_total = 0
    if estado.ultima_corrida is not None:
        de_la_corrida = (
            Revision.organizacion_id == organizacion_id,
            Revision.corrida_id == estado.ultima_corrida.corrida_id,
            Revision.resultado.in_((ResultadoRevision.NO_VERIFICADO, ResultadoRevision.NO_ENCONTRADO)),
            Expediente.activo.is_(True),
        )
        union = (Expediente.organizacion_id == Revision.organizacion_id) & (
            Expediente.id == Revision.expediente_id
        )
        atencion_total = (
            db.scalar(
                select(func.count(func.distinct(Revision.expediente_id)))
                .join(Expediente, union)
                .where(*de_la_corrida)
            )
            or 0
        )
        for r, e in db.execute(
            select(Revision, Expediente)
            .join(Expediente, union)
            .where(*de_la_corrida)
            .order_by(Revision.resultado, Revision.revisado_en, Revision.id)
            .limit(MAX_ATENCION)
        ).all():
            atencion.append(
                AtencionPanel(
                    expediente_id=e.id,
                    identificador=e.identificador,
                    grupo=grupo_de(e.tipo_identificador, e.tipo_proceso),
                    resultado=r.resultado,
                    detalle=r.detalle,
                    revisado_en=r.revisado_en,
                )
            )

    return PanelResponse(
        ultima_corrida=estado.ultima_corrida,
        vencida=estado.vencida,
        corrida_esperada_para=estado.corrida_esperada_para,
        dias=dias,
        desde=desde,
        total_activos=total_activos,
        manuales=manuales,
        sin_primera_revision=sin_primera_revision,
        conteo=(
            estado.ultima_corrida.resultados if estado.ultima_corrida else ConteoResultados()
        ),
        novedades=novedades,
        novedades_total=novedades_total,
        atencion=atencion,
        atencion_total=atencion_total,
    )

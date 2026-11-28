"""Lectura del estado del motor de revisión para `GET /v1/estado-fuentes`.
Solo lee `revisiones` (de solo añadir): ninguna mutación, ningún evento de
auditoría. Todo filtrado por `organizacion_id`."""
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.dias_habiles import ZONA_BOGOTA, es_dia_habil
from app.models.expediente import Expediente
from app.models.revision import ResultadoRevision, Revision
from app.schemas.estado_fuentes import (
    ConteoResultados,
    CorridaResumen,
    EstadoFuentesResponse,
    ExpedienteNoVerificado,
)


# El cron corre a las 06:00 COT de lunes a viernes; hasta las 09:00 COT no se
# da por faltante la del día (Railway retrasa unos minutos y la corrida puede
# durar varios con las pausas del conector).
_HORA_LIMITE_COT = 9


def corrida_esperada_para(ahora: datetime) -> date:
    """Día de la última corrida que ya debería existir en `ahora`.

    Solo días hábiles de Colombia (`app/core/dias_habiles.py`). El cron hoy
    también corre en festivos y es inocuo: una corrida en festivo nunca da
    vencida (es posterior a la esperada); lo que se evita es dar la alarma
    porque un festivo no corrió algo que nadie espera."""
    local = ahora.astimezone(ZONA_BOGOTA)
    dia = local.date()
    if local.hour < _HORA_LIMITE_COT:
        dia -= timedelta(days=1)
    while not es_dia_habil(dia):
        dia -= timedelta(days=1)
    return dia


def esta_vencida(iniciada_en: datetime | None, ahora: datetime) -> bool:
    esperada = corrida_esperada_para(ahora)
    if iniciada_en is None:
        return True
    return iniciada_en.astimezone(ZONA_BOGOTA).date() < esperada


def obtener(
    db: Session,
    organizacion_id: uuid.UUID,
    limit: int,
    offset: int,
    ahora: datetime | None = None,
) -> EstadoFuentesResponse:
    ahora = ahora or datetime.now(timezone.utc)
    esperada = corrida_esperada_para(ahora)
    # La última corrida de ESTA organización: la revisión más reciente que
    # pertenezca a una corrida del job (las hechas a mano no llevan id).
    corrida_id = db.scalar(
        select(Revision.corrida_id)
        .where(Revision.organizacion_id == organizacion_id, Revision.corrida_id.is_not(None))
        .order_by(Revision.revisado_en.desc(), Revision.id)
        .limit(1)
    )
    if corrida_id is None:
        return EstadoFuentesResponse(
            ultima_corrida=None,
            vencida=True,
            corrida_esperada_para=esperada,
            no_verificados=[],
            no_verificados_total=0,
            limit=limit,
            offset=offset,
        )

    de_la_corrida = (Revision.organizacion_id == organizacion_id, Revision.corrida_id == corrida_id)

    filas = db.execute(
        select(Revision.resultado, func.count()).where(*de_la_corrida).group_by(Revision.resultado)
    ).all()
    conteo = {resultado.value: n for resultado, n in filas}
    inicio, fin = db.execute(
        select(func.min(Revision.revisado_en), func.max(Revision.revisado_en)).where(*de_la_corrida)
    ).one()

    no_verificados = db.execute(
        select(Revision, Expediente.identificador)
        .join(
            Expediente,
            (Expediente.organizacion_id == Revision.organizacion_id)
            & (Expediente.id == Revision.expediente_id),
        )
        .where(*de_la_corrida, Revision.resultado == ResultadoRevision.NO_VERIFICADO)
        .order_by(Revision.revisado_en, Revision.id)
        .limit(limit)
        .offset(offset)
    ).all()

    return EstadoFuentesResponse(
        vencida=esta_vencida(inicio, ahora),
        corrida_esperada_para=esperada,
        ultima_corrida=CorridaResumen(
            corrida_id=corrida_id,
            iniciada_en=inicio,
            ultima_revision_en=fin,
            total=sum(conteo.values()),
            resultados=ConteoResultados(**conteo),
        ),
        no_verificados=[
            ExpedienteNoVerificado(
                expediente_id=r.expediente_id,
                identificador=identificador,
                fuente=r.fuente,
                detalle=r.detalle,
                revisado_en=r.revisado_en,
            )
            for r, identificador in no_verificados
        ],
        no_verificados_total=conteo.get(ResultadoRevision.NO_VERIFICADO.value, 0),
        limit=limit,
        offset=offset,
    )

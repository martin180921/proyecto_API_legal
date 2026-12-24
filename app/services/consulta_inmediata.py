"""Consulta a la Rama en el momento, para UN expediente: quien carga un caso lo
ve ya, sin esperar a la corrida del día siguiente.

Reusa `revisar_expediente`, así que deja la misma `Revision` y las mismas
actuaciones que la corrida (la primera vez es línea base, no novedad), con
`corrida_id` NULL para no pasar por «última corrida».

Cuida la fuente, que rechaza la petición 71 de una IP en pocos minutos:

- comparte el lock de la corrida diaria (nunca dos a la vez, ni con ella);
- sin pausas largas ante un 403: falla rápido y se revisa en la corrida;
- tope por organización y espera mínima por expediente.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker

from app.connectors.base import FuenteConsulta, ProcesoEncontrado
from app.connectors.rama_judicial import RamaJudicial
from app.core.config import settings
from app.core.rate_limit import limite_superado, registrar_intento
from app.models.actuacion import Actuacion
from app.models.expediente import Expediente
from app.models.proceso_fuente import ProcesoFuente
from app.models.revision import ResultadoRevision
from app.schemas.expediente import ExpedienteActualizar
from app.services import auditoria, expedientes
from app.services.revisor import CorridaEnCurso, es_consultable, lock_de_corrida, revisar_expediente

CONSULTAS_POR_VENTANA = 10  # por organización, cada 15 minutos
MENSAJE_NO_ENCONTRADO = (
    "La Rama Judicial no tiene ningún proceso con este radicado. Revisa los 23 dígitos. "
    "Un proceso administrativo (SAMAI), reservado o muy reciente puede no aparecer."
)
MENSAJE_NO_VERIFICADO = (
    "La Rama Judicial no respondió bien en este momento. El proceso quedó guardado y se "
    "revisará en la próxima revisión diaria; también puedes reintentar en unos minutos."
)
MENSAJE_RESERVADO = (
    "La Rama Judicial marca este proceso como reservado: no muestra sus actuaciones. "
    "Revísalo a mano."
)


class ConsultaNoPosible(Exception):
    """El mensaje es para el usuario; `status` es el código HTTP."""

    def __init__(self, status: int, mensaje: str):
        super().__init__(mensaje)
        self.status = status
        self.mensaje = mensaje


def crear_fuente() -> FuenteConsulta:
    return RamaJudicial(
        contacto=settings.contacto_fuente,
        intervalo=settings.fuente_intervalo,
        espera_rechazo=0,
        lote=0,
        reintentos=1,
        presupuesto=30.0,
        max_paginas=10,
    )


class _Espia:
    """Deja ver lo que `resolver` devolvió (partes, reserva) sin pedirlo dos veces."""

    def __init__(self, fuente: FuenteConsulta):
        self._fuente = fuente
        self.encontrados: list[ProcesoEncontrado] = []

    def __getattr__(self, nombre):
        return getattr(self._fuente, nombre)

    def resolver(self, identificador: str) -> list[ProcesoEncontrado]:
        self.encontrados = self._fuente.resolver(identificador)
        return self.encontrados


@dataclass(frozen=True)
class Resultado:
    resultado: ResultadoRevision
    mensaje: str
    actuaciones_total: int


def consultar(
    db: Session,
    organizacion_id: uuid.UUID,
    usuario_id: uuid.UUID,
    expediente: Expediente,
    fuente: FuenteConsulta,
) -> Resultado:
    if not expediente.activo:
        raise ConsultaNoPosible(409, "Este proceso está archivado.")
    if not es_consultable(expediente):
        raise ConsultaNoPosible(
            409,
            "Solo se consultan en la Rama los procesos de seguimiento automático "
            "con radicado de 23 dígitos.",
        )
    clave_org = f"consulta:org:{organizacion_id}"
    clave_exp = f"consulta:exp:{expediente.id}"
    if limite_superado(clave_exp, limite=2):
        raise ConsultaNoPosible(429, "Ya consultaste este proceso hace poco. Espera unos minutos.")
    if limite_superado(clave_org, limite=CONSULTAS_POR_VENTANA):
        raise ConsultaNoPosible(
            429, "Se hicieron muchas consultas seguidas. Espera unos 15 minutos."
        )

    bind = db.get_bind()
    motor = bind.engine if isinstance(bind, Connection) else bind
    fabrica = sessionmaker(bind=bind, autoflush=False, join_transaction_mode="create_savepoint")
    espia = _Espia(fuente)
    expediente_id = expediente.id
    try:
        with lock_de_corrida(motor):
            registrar_intento(clave_org)
            registrar_intento(clave_exp)
            resultado = revisar_expediente(
                fabrica,
                espia,
                organizacion_id=organizacion_id,
                expediente_id=expediente_id,
                corrida_id=None,
                ahora=datetime.now(timezone.utc),
            )
    except CorridaEnCurso:
        raise ConsultaNoPosible(
            409, "Hay una consulta o la revisión diaria en curso. Inténtalo en unos minutos."
        )

    db.expire_all()
    expediente = db.get(Expediente, expediente_id)
    _completar_datos(db, organizacion_id, usuario_id, expediente, espia.encontrados)
    total = (
        db.scalar(
            select(func.count())
            .select_from(Actuacion)
            .join(ProcesoFuente, ProcesoFuente.id == Actuacion.proceso_fuente_id)
            .where(
                Actuacion.organizacion_id == organizacion_id,
                ProcesoFuente.organizacion_id == organizacion_id,
                ProcesoFuente.expediente_id == expediente_id,
            )
        )
        or 0
    )
    auditoria.registrar(
        db,
        organizacion_id=organizacion_id,
        accion="consultar",
        entidad="expediente",
        entidad_id=expediente_id,
        usuario_id=usuario_id,
        detalle={"resultado": resultado.value},
    )
    db.commit()

    if espia.encontrados and all(p.es_privado for p in espia.encontrados) and not total:
        mensaje = MENSAJE_RESERVADO
    elif resultado == ResultadoRevision.NO_ENCONTRADO:
        mensaje = MENSAJE_NO_ENCONTRADO
    elif resultado == ResultadoRevision.NO_VERIFICADO:
        mensaje = MENSAJE_NO_VERIFICADO
    elif resultado == ResultadoRevision.CON_NOVEDAD:
        mensaje = f"Hay actuaciones nuevas. El proceso tiene {total} en total."
    else:
        mensaje = f"Consultado en la Rama Judicial: {total} actuaciones."
    return Resultado(resultado, mensaje, total)


def _completar_datos(
    db: Session,
    organizacion_id: uuid.UUID,
    usuario_id: uuid.UUID,
    expediente: Expediente,
    encontrados: list[ProcesoEncontrado],
) -> None:
    """Rellena despacho y partes VACÍOS con lo que dice la fuente; nunca pisa
    lo que escribió una persona."""
    if not encontrados:
        return
    cambios = {}
    despacho = encontrados[0].despacho
    if despacho and not expediente.despacho:
        cambios["despacho"] = despacho[:255]
    partes = (encontrados[0].crudo or {}).get("sujetosProcesales")
    if isinstance(partes, str) and partes.strip() and not expediente.partes:
        cambios["partes"] = "\n".join(p.strip() for p in partes.split("|"))[:10000]
    if cambios:
        expedientes.actualizar(
            db, organizacion_id, usuario_id, expediente, ExpedienteActualizar(**cambios)
        )

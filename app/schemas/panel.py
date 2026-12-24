"""Esquema de `GET /v1/panel`: la primera pantalla del cliente, «¿qué cambió y
qué necesita atención?», con la constancia de que el resto sí se revisó."""
import uuid
from datetime import date, datetime

from pydantic import BaseModel

from app.models.revision import ResultadoRevision
from app.schemas.estado_fuentes import ConteoResultados, CorridaResumen
from app.services.clasificador import TipoActuacion
from app.services.grupos import Grupo


class ActuacionNueva(BaseModel):
    fecha_actuacion: datetime
    tipo: str
    anotacion: str | None
    categoria: TipoActuacion
    requiere_atencion: bool
    con_documentos: bool


class NovedadPanel(BaseModel):
    expediente_id: uuid.UUID
    identificador: str
    grupo: Grupo
    juzgado: str | None
    despacho: str | None
    # Última revisión `con_novedad` dentro de la ventana.
    detectada_en: datetime
    # Las más recientes primero, hasta 5; `actuaciones_total` cuenta todas las
    # de la ventana.
    actuaciones: list[ActuacionNueva]
    actuaciones_total: int
    requiere_atencion: bool


class AtencionPanel(BaseModel):
    """Un expediente que la última corrida NO pudo dar por revisado."""

    expediente_id: uuid.UUID
    identificador: str
    grupo: Grupo
    resultado: ResultadoRevision  # no_verificado | no_encontrado
    detalle: str | None
    revisado_en: datetime


class PanelResponse(BaseModel):
    ultima_corrida: CorridaResumen | None
    vencida: bool
    corrida_esperada_para: date
    # Ventana de «qué cambió»: las novedades de los últimos `dias` días.
    dias: int
    desde: datetime
    total_activos: int
    # Activos con seguimiento manual: el sistema no los consulta.
    manuales: int
    # Activos automáticos que todavía no tienen ninguna revisión (recién
    # cargados): no cuentan como «sin novedad».
    sin_primera_revision: int
    # De la última corrida (los revisados sin novedad son la «x» del Excel).
    conteo: ConteoResultados
    novedades: list[NovedadPanel]
    novedades_total: int
    atencion: list[AtencionPanel]
    atencion_total: int

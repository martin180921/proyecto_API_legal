"""Esquemas de lectura del seguimiento de un expediente (Etapa Resultado/
Entrega): actuaciones, revisiones e historial. Solo lectura.

Las actuaciones NO exponen `crudo` (el JSON original de la fuente): es
material de auditoría interno, puede traer campos que el contrato no
promete y su forma depende de la Rama.
"""
import uuid
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, computed_field

from app.models.proceso_fuente import FuenteProceso
from app.models.revision import ResultadoRevision
from app.services.clasificador import TipoActuacion, clasificar, requiere_atencion


class ActuacionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    proceso_fuente_id: uuid.UUID
    id_externo: int
    consecutivo: int
    fecha_actuacion: datetime
    tipo: str
    anotacion: str | None
    fecha_inicial: datetime | None
    fecha_final: datetime | None
    fecha_registro: datetime | None
    con_documentos: bool

    # Calculados al leer (no se persisten): ver `app/services/clasificador.py`.
    @computed_field
    @property
    def categoria(self) -> TipoActuacion:
        return clasificar(self.tipo, self.anotacion)

    @computed_field
    @property
    def requiere_atencion(self) -> bool:
        return requiere_atencion(self.categoria)


class ActuacionListaResponse(BaseModel):
    items: list[ActuacionResponse]
    total: int
    limit: int
    offset: int


class RevisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    fuente: FuenteProceso
    resultado: ResultadoRevision
    revisado_en: datetime
    corrida_id: uuid.UUID | None
    detalle: str | None


class RevisionListaResponse(BaseModel):
    items: list[RevisionResponse]
    total: int
    limit: int
    offset: int
    # Constancia explícita (regla 10 de Juan Diego): cuándo se verificó por
    # última vez que la fuente respondía y cuándo hubo la última novedad. Una
    # revisión `no_verificado` o `no_encontrado` NO cuenta como verificación.
    ultima_verificacion_en: datetime | None
    ultima_novedad_en: datetime | None


class ClaseEventoHistorial(str, Enum):
    ACTUACION = "actuacion"
    REVISION = "revision"
    AUDITORIA = "auditoria"


class EventoHistorial(BaseModel):
    clase: ClaseEventoHistorial
    id: uuid.UUID
    fecha: datetime
    # actuacion: tipo · revision: resultado · auditoria: acción.
    resumen: str
    # actuacion: anotación · revision: detalle · auditoria: sin detalle (el
    # JSON de auditoría no se expone por este endpoint).
    detalle: str | None


class HistorialResponse(BaseModel):
    items: list[EventoHistorial]
    total: int
    limit: int
    offset: int

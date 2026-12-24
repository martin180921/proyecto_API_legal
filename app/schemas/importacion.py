"""Esquemas de `/v1/expedientes/importacion` (carga de varios procesos)."""
import enum
import uuid

from pydantic import BaseModel, Field

from app.models.expediente import TipoProceso


class ListaRequest(BaseModel):
    texto: str = Field(
        min_length=1, max_length=200_000, description="Un radicado por línea; admite filas pegadas de Excel"
    )


class EstadoItem(str, enum.Enum):
    NUEVO = "nuevo"
    YA_EXISTE = "ya_existe"
    REPETIDO = "repetido"
    SIN_RADICADO = "sin_radicado"


class ItemVistaPrevia(BaseModel):
    fila: int = Field(description="Fila del Excel o línea de la lista")
    texto: str = Field(description="Lo que se leyó, para reconocer la fila")
    identificador: str | None
    estado: EstadoItem
    motivo: str | None = Field(description="Por qué no se puede cargar; para mostrar tal cual")
    tipo_proceso: TipoProceso | None = Field(description="Propuesto; `null` si no se pudo deducir")
    juzgado: str | None
    partes: str | None
    ultima_actuacion_al_importar: str | None


class VistaPreviaResponse(BaseModel):
    hojas: list[str] = Field(description="Hojas del Excel; vacío si fue una lista")
    hoja: str | None
    items: list[ItemVistaPrevia]
    nuevos: int


class ItemImportar(BaseModel):
    model_config = {"extra": "forbid"}

    identificador: str = Field(pattern=r"^[0-9]{23}$")
    tipo_proceso: TipoProceso
    juzgado: str | None = Field(default=None, max_length=255)
    partes: str | None = Field(default=None, max_length=10_000)
    ultima_actuacion_al_importar: str | None = Field(default=None, max_length=10_000)


class ImportarRequest(BaseModel):
    items: list[ItemImportar] = Field(min_length=1, max_length=300)
    responsable_usuario_id: uuid.UUID | None = None


class Omitido(BaseModel):
    identificador: str
    motivo: str


class ImportarResponse(BaseModel):
    creados: int
    omitidos: list[Omitido]

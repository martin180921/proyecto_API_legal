"""`/v1/expedientes/importacion` — cargar varios procesos desde un Excel o una
lista. Primero una vista previa que no escribe nada; después, la confirmación
con lo que la persona dejó marcado. Lo guardado lo revisa la corrida diaria: aquí
no se consulta la Rama, que bloquea una IP con pocas decenas de peticiones."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.rate_limit import limite_superado, registrar_intento
from app.core.security import ActorActual, usuario_actual_verificado
from app.schemas.importacion import (
    ImportarRequest,
    ImportarResponse,
    ListaRequest,
    VistaPreviaResponse,
)
from app.services import importacion
from app.services.expedientes import RESPUESTA_RESPONSABLE_INVALIDO, ResponsableInvalido

router = APIRouter(prefix="/expedientes/importacion", tags=["importacion"])

TIPO_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _limitar(actor: ActorActual, accion: str, limite: int) -> None:
    clave = f"{accion}:{actor.usuario_id}"
    if limite_superado(clave, limite=limite):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiadas cargas seguidas. Espera unos minutos.",
        )
    registrar_intento(clave)


async def _cuerpo_excel(
    request: Request, actor: ActorActual = Depends(usuario_actual_verificado)
) -> bytes:
    """Cuerpo binario con tope. Depende del actor para no leer megas de nadie
    sin sesión, y corta al pasarse aunque `Content-Length` mienta."""
    partes, total = [], 0
    async for parte in request.stream():
        total += len(parte)
        if total > importacion.MAX_BYTES_EXCEL:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="El archivo pesa más de 30 MB. Quita las imágenes o copia solo la hoja que necesitas.",
            )
        partes.append(parte)
    return b"".join(partes)


@router.post("/lista", response_model=VistaPreviaResponse, operation_id="previsualizar_lista")
def previsualizar_lista(
    payload: ListaRequest,
    actor: ActorActual = Depends(usuario_actual_verificado),
    db: Session = Depends(get_db),
) -> VistaPreviaResponse:
    """Qué se cargaría de una lista pegada. No guarda nada."""
    _limitar(actor, "vista-previa", 40)
    try:
        leidos = importacion.leer_texto(payload.texto)
    except importacion.ArchivoInvalido as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error))
    return importacion.vista_previa(db, actor.organizacion_id, leidos)


@router.post(
    "/excel",
    response_model=VistaPreviaResponse,
    operation_id="previsualizar_excel",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {TIPO_XLSX: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def previsualizar_excel(
    hoja: str | None = Query(default=None, max_length=100, description="Por defecto, la primera"),
    contenido: bytes = Depends(_cuerpo_excel),
    actor: ActorActual = Depends(usuario_actual_verificado),
    db: Session = Depends(get_db),
) -> VistaPreviaResponse:
    """Qué se cargaría de una hoja de un `.xlsx` (el archivo es el cuerpo de la
    petición). No guarda nada, tampoco el archivo."""
    _limitar(actor, "vista-previa", 40)
    try:
        hojas, leida, leidos = importacion.leer_excel(contenido, hoja)
    except importacion.ArchivoInvalido as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error))
    return importacion.vista_previa(db, actor.organizacion_id, leidos, hojas=hojas, hoja=leida)


@router.post(
    "",
    response_model=ImportarResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="importar_expedientes",
)
def importar(
    payload: ImportarRequest,
    actor: ActorActual = Depends(usuario_actual_verificado),
    db: Session = Depends(get_db),
) -> ImportarResponse:
    """Guarda los procesos confirmados (hasta 300), todos de seguimiento
    automático. Los que ya existían se omiten y se dicen."""
    _limitar(actor, "importar", 10)
    try:
        return importacion.crear_varios(db, actor.organizacion_id, actor.usuario_id, payload)
    except ResponsableInvalido:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=RESPUESTA_RESPONSABLE_INVALIDO,
        )

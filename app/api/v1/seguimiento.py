"""Lectura del seguimiento de un expediente (Etapa Resultado/Entrega):

- `GET /v1/expedientes/{id}/actuaciones`
- `GET /v1/expedientes/{id}/revisiones` (constancia de cada revisión, regla 10)
- `GET /v1/expedientes/{id}/historial` (actuaciones + revisiones + auditoría)

Mismo patrón que `expedientes.py`: actor verificado, 404 (no 403) si el
expediente no es de la organización del actor, errores con el sobre de C.1.
Solo lectura, sin migración: lee tablas que el motor ya llena.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import ActorActual, usuario_actual_verificado
from app.schemas.seguimiento import (
    ActuacionListaResponse,
    HistorialResponse,
    RevisionListaResponse,
)
from app.services import expedientes, seguimiento

router = APIRouter(prefix="/expedientes/{expediente_id}", tags=["seguimiento"])

LIMITE_POR_DEFECTO = 50
LIMITE_MAXIMO = 100


def _expediente_o_404(db: Session, actor: ActorActual, expediente_id: uuid.UUID) -> None:
    if expedientes.obtener(db, actor.organizacion_id, expediente_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Expediente no encontrado"
        )


@router.get(
    "/actuaciones", response_model=ActuacionListaResponse, operation_id="listar_actuaciones"
)
def listar_actuaciones(
    expediente_id: uuid.UUID,
    limit: int = Query(default=LIMITE_POR_DEFECTO, ge=1, le=LIMITE_MAXIMO),
    offset: int = Query(default=0, ge=0),
    actor: ActorActual = Depends(usuario_actual_verificado),
    db: Session = Depends(get_db),
) -> ActuacionListaResponse:
    _expediente_o_404(db, actor, expediente_id)
    items, total = seguimiento.actuaciones(db, actor.organizacion_id, expediente_id, limit, offset)
    return ActuacionListaResponse(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/revisiones", response_model=RevisionListaResponse, operation_id="listar_revisiones"
)
def listar_revisiones(
    expediente_id: uuid.UUID,
    limit: int = Query(default=LIMITE_POR_DEFECTO, ge=1, le=LIMITE_MAXIMO),
    offset: int = Query(default=0, ge=0),
    actor: ActorActual = Depends(usuario_actual_verificado),
    db: Session = Depends(get_db),
) -> RevisionListaResponse:
    _expediente_o_404(db, actor, expediente_id)
    items, total, verificacion, novedad = seguimiento.revisiones(
        db, actor.organizacion_id, expediente_id, limit, offset
    )
    return RevisionListaResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        ultima_verificacion_en=verificacion,
        ultima_novedad_en=novedad,
    )


@router.get("/historial", response_model=HistorialResponse, operation_id="obtener_historial")
def obtener_historial(
    expediente_id: uuid.UUID,
    limit: int = Query(default=LIMITE_POR_DEFECTO, ge=1, le=LIMITE_MAXIMO),
    offset: int = Query(default=0, ge=0),
    actor: ActorActual = Depends(usuario_actual_verificado),
    db: Session = Depends(get_db),
) -> HistorialResponse:
    _expediente_o_404(db, actor, expediente_id)
    items, total = seguimiento.historial(db, actor.organizacion_id, expediente_id, limit, offset)
    return HistorialResponse(items=items, total=total, limit=limit, offset=offset)

"""`GET /v1/panel` — resumen de la primera pantalla del cliente (qué cambió,
qué necesita atención, y la constancia de lo revisado sin novedad). Solo
lectura, mismo patrón que `estado_fuentes.py`."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import ActorActual, usuario_actual_verificado
from app.schemas.panel import PanelResponse
from app.services import panel

router = APIRouter(prefix="/panel", tags=["panel"])

DIAS_POR_DEFECTO = 7
DIAS_MAXIMO = 60


@router.get("", response_model=PanelResponse, operation_id="obtener_panel")
def obtener(
    dias: int = Query(default=DIAS_POR_DEFECTO, ge=1, le=DIAS_MAXIMO),
    actor: ActorActual = Depends(usuario_actual_verificado),
    db: Session = Depends(get_db),
) -> PanelResponse:
    return panel.obtener(db, actor.organizacion_id, dias)

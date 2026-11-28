"""Job de alertas por correo (Etapa Resultado).

    python -m app.jobs.alertas

Encola las novedades recientes y envía las pendientes. **Apagado por defecto**:
sin `ALERTAS_ACTIVAS=true` no hace nada y sale con 0 — P5 sigue abierta y el
canal al abogado no se enciende hasta cerrarla. Con `ALERTAS_DESTINO_FORZADO`
todo va a esa dirección (modo de prueba).

Código de salida: `0` terminó (aunque haya envíos reintentables); `1` si no se
pudo ni arrancar (proveedor mal configurado) o hubo notificaciones `fallida`.
"""
from __future__ import annotations

import logging
import sys
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.logging import configure_logging
from app.services import alertas

logger = logging.getLogger("api_legal.alertas")


def correr(
    *,
    session_factory: Callable[[], Session] = SessionLocal,
    proveedor: alertas.ProveedorCorreo | None = None,
) -> int:
    if not settings.alertas_activas:
        logger.info("alertas: apagadas (ALERTAS_ACTIVAS no está en true); no se hace nada")
        return 0
    try:
        proveedor = proveedor or alertas.proveedor_por_defecto()
    except Exception:  # noqa: BLE001
        logger.exception("alertas: proveedor mal configurado")
        return 1
    with session_factory() as db:
        nuevas = alertas.encolar_novedades(db)
        cuenta = alertas.enviar_pendientes(db, proveedor)
    logger.info("alertas: terminado", extra={"encoladas": nuevas, **cuenta})
    return 1 if cuenta["fallidas"] else 0


if __name__ == "__main__":
    configure_logging()
    sys.exit(correr())

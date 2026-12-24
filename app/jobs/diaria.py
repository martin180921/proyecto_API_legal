"""Corrida diaria completa para el cron: canario y después revisión.

    python -m app.jobs.diaria

La revisión corre SIEMPRE, aunque el canario falle (un día sin ninguna
`Revision` es peor que uno con `no_verificado`), y el proceso termina con
error si falló cualquiera de los dos, para que Railway lo marque en rojo.
Sustituye a `canario && revision_diaria` (saltaba la revisión) y a
`canario; revision_diaria` (ocultaba el fallo del canario).
"""
import logging
import sys

from app.core.logging import configure_logging
from app.jobs import canario, revision_diaria

logger = logging.getLogger("api_legal.diaria")


def correr(*, paso_canario=canario.correr, paso_revision=revision_diaria.correr) -> int:
    codigos = []
    for nombre, paso in (("canario", paso_canario), ("revision", paso_revision)):
        try:
            codigos.append(paso())
        except Exception:  # noqa: BLE001 — un paso roto no impide el otro
            logger.exception("diaria: el paso %s falló", nombre)
            codigos.append(1)
    return 1 if any(codigos) else 0


if __name__ == "__main__":
    configure_logging()
    sys.exit(correr())

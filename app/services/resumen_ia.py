"""Resumen preliminar de las novedades de una revisión (regla 7).

Interfaz genérica de proveedor (`ProveedorResumen.resumir(texto) -> str`) y, por
ahora, **una sola implementación: `ResumenSinIA`**, determinista y local. Ningún
texto judicial sale del sistema.

El proveedor de IA real **no se conecta** hasta la sesión regulatoria (Ley 1581,
habeas data): ella decide qué proveedor y qué se le puede mandar. Por eso
`resumen_proveedor` solo acepta `ninguno`; cualquier otro valor es un error al
construir, no un envío silencioso a un tercero.

`resumir_con_respaldo` garantiza la regla del plan: la alerta nunca se queda
sin enviar por culpa del resumen.
"""
from __future__ import annotations

import logging
from collections import Counter
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger("api_legal.resumen_ia")

_MAX = 300


class ProveedorResumen(Protocol):
    def resumir(self, texto: str) -> str: ...


class ResumenSinIA:
    """Resumen sin modelo: cuenta líneas de actuación por categoría.

    Espera el bloque de actuaciones que compone `alertas.componer`: una línea
    por actuación con la forma `- fecha · tipo [categoria] — anotación`. No
    interpreta el texto libre de la anotación (es dato, no instrucción).
    """

    def resumir(self, texto: str) -> str:
        categorias: Counter[str] = Counter()
        for linea in texto.splitlines():
            if not linea.startswith("- "):
                continue
            if "[" in linea and "]" in linea:
                categorias[linea[linea.index("[") + 1 : linea.index("]")]] += 1
        total = sum(categorias.values())
        if total == 0:
            return "Sin actuaciones nuevas para resumir."
        partes = ", ".join(f"{n} {cat}" for cat, n in categorias.most_common())
        plural = "actuación nueva" if total == 1 else "actuaciones nuevas"
        return f"{total} {plural}: {partes}."[:_MAX]


def proveedor_por_defecto() -> ProveedorResumen:
    if settings.resumen_proveedor == "ninguno":
        return ResumenSinIA()
    raise RuntimeError(
        f"RESUMEN_PROVEEDOR={settings.resumen_proveedor!r} no está disponible: solo 'ninguno' "
        "hasta cerrar la sesión regulatoria (Ley 1581)"
    )


def resumir_con_respaldo(texto: str, proveedor: ProveedorResumen | None = None) -> str:
    """Resume con `proveedor` y, si falla o devuelve vacío, con `ResumenSinIA`."""
    sin_ia = ResumenSinIA()
    try:
        resumen = (proveedor or proveedor_por_defecto()).resumir(texto).strip()
    except Exception:  # noqa: BLE001 - el resumen nunca bloquea la alerta
        logger.warning("resumen_ia: el proveedor falló; se usa el resumen sin IA")
        return sin_ia.resumir(texto)
    return resumen or sin_ia.resumir(texto)

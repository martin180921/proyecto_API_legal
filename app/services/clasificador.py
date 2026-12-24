"""Clasificador de actuaciones (Etapa Procesamiento, regla 5 de Juan Diego):
por reglas y palabras clave, sin IA. El hueco para clasificar con IA se deja
para F2, cuando haya casos reales con los que medirla.

Función pura de `(tipo, anotación)`: no toca la base de datos ni guarda nada.
La clasificación no se persiste en `actuaciones` a propósito — así un cambio
de reglas no deja filas viejas con la etiqueta anterior ni exige migración.
Quien la necesite (alertas, `terminos.py`, la API) la calcula al leer.

Cómo decide:

- Mira primero el `tipo` (el campo `actuacion` de la fuente), con las reglas en
  orden de especificidad: «inadmite» antes de «admite», «fijación en lista»
  antes de «fijación estado», y las categorías de contenido antes del `auto`
  genérico.
- Solo si el `tipo` es un `auto` genérico, la sustancia vive en la anotación
  («Auto — ordena correr traslado»), y entonces se mira ahí. Con cualquier
  otro `tipo` la anotación **no** se consulta: «Recepción memorial» con una
  anotación que dice «solicita audiencia» es un memorial, no una audiencia.
- Lo que no encaja es `OTRO`, nunca una categoría adivinada.
"""
from __future__ import annotations

import enum
import re
import unicodedata


class TipoActuacion(str, enum.Enum):
    AUTO = "auto"
    SENTENCIA = "sentencia"
    TRASLADO = "traslado"
    REQUERIMIENTO = "requerimiento"
    ESTADO = "estado"
    FIJACION_EN_LISTA = "fijacion_en_lista"
    AUDIENCIA = "audiencia"
    MANDAMIENTO_DE_PAGO = "mandamiento_de_pago"
    ADMISION = "admision"
    INADMISION = "inadmision"
    ARCHIVO = "archivo"
    OTRO = "otro"


# Orden = prioridad. Los patrones corren sobre texto sin tildes y en minúsculas.
_REGLAS: tuple[tuple[TipoActuacion, re.Pattern[str]], ...] = (
    (TipoActuacion.MANDAMIENTO_DE_PAGO, re.compile(r"\bmandamiento\b")),
    (TipoActuacion.INADMISION, re.compile(r"\binadmi")),
    (TipoActuacion.ADMISION, re.compile(r"\badmit|\badmis|\badmite")),
    (TipoActuacion.SENTENCIA, re.compile(r"\bsentencia")),
    (TipoActuacion.AUDIENCIA, re.compile(r"\baudiencia")),
    (TipoActuacion.ARCHIVO, re.compile(r"\barchiv")),
    (TipoActuacion.FIJACION_EN_LISTA, re.compile(r"\bfijacion\b.*\blista\b|\ben lista\b")),
    (TipoActuacion.ESTADO, re.compile(r"\bestados?\b")),
    (TipoActuacion.TRASLADO, re.compile(r"\btraslado")),
    (TipoActuacion.REQUERIMIENTO, re.compile(r"\brequerimiento|\brequier|\brequerir")),
)
_AUTO = re.compile(r"\bautos?\b")

# En la anotación de un auto, «estado» y «en lista» dicen cómo se notifica
# («Notifíquese por estado»), casi siempre, no qué decide (P5). Estado y
# fijación en lista son actos de secretaría con su propio `tipo`.
_NOTIFICACION = {TipoActuacion.ESTADO, TipoActuacion.FIJACION_EN_LISTA}

# Las anotaciones reales llevan las iniciales de quien las escribe PEGADAS a la
# primera palabra («EJWCORRE TRASLADO», «HVLADMITE DEMANDA»): un `\b` inicial
# no encuentra «admite» dentro de «hvladmite». En la anotación se buscan las
# mismas palabras clave sin ese `\b` (el `tipo` es un campo de la fuente y no
# trae el defecto, así que ahí se conserva).
_REGLAS_ANOTACION = tuple(
    (t, re.compile(p.pattern.replace("\\b", "")))
    for t, p in _REGLAS
    if t not in _NOTIFICACION
)

# Frases que nombran una categoría para decir que NO ocurre: «prescinde de la
# audiencia inicial» decreta pruebas, no cita a audiencia (P5, caso real
# «AUTO DECRETANDO PRUEBAS»). Se quitan antes de buscar.
_NEGACIONES = re.compile(
    r"\bprescind\w*\s+(?:de\s+)?(?:la\s+|las\s+)?audiencias?(?:\s+inicial)?"
    r"|\bsin\s+audiencias?\b"
)


def normalizar(texto: str | None) -> str:
    """Minúsculas, sin tildes ni diacríticos."""
    texto = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in texto if not unicodedata.combining(c)).casefold()


def _buscar(texto: str, reglas=_REGLAS) -> TipoActuacion | None:
    for tipo, patron in reglas:
        if patron.search(texto):
            return tipo
    return None


def clasificar(tipo: str, anotacion: str | None = None) -> TipoActuacion:
    texto = normalizar(tipo)
    encontrado = _buscar(texto)
    if encontrado is not None:
        return encontrado
    if _AUTO.search(texto):
        texto_anotacion = _NEGACIONES.sub(" ", normalizar(anotacion))
        return _buscar(texto_anotacion, _REGLAS_ANOTACION) or TipoActuacion.AUTO
    return TipoActuacion.OTRO


# Categorías que casi siempre piden que el abogado haga algo o mire un plazo.
_QUE_PIDEN_ATENCION = frozenset(
    {
        TipoActuacion.SENTENCIA,
        TipoActuacion.AUDIENCIA,
        TipoActuacion.REQUERIMIENTO,
        TipoActuacion.TRASLADO,
        TipoActuacion.MANDAMIENTO_DE_PAGO,
        TipoActuacion.INADMISION,
    }
)


def requiere_atencion(categoria: TipoActuacion) -> bool:
    return categoria in _QUE_PIDEN_ATENCION

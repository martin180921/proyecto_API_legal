"""Grupo de un expediente en el panel (las pestañas del Excel del abogado).

Hoy se **deriva** de lo que ya existe, sin columna nueva ni migración:

- `contraloria`: `tipo_identificador = expediente_contraloria`.
- `administrativo`: `tipo_proceso = administrativo` (y no Contraloría).
- `laboral`: `tipo_proceso = laboral`.
- `civil`: el resto.

Ejecutivos del Jockey Club **no se pueden derivar** de los datos
actuales; cuando exista una columna `grupo` libre (una migración de una línea),
`grupo_de` y `condicion_de_grupo` son los únicos dos sitios que cambian: el
contrato (`grupo: str`) ya la admite.
"""
import enum

from sqlalchemy import and_

from app.models.expediente import Expediente, TipoIdentificador, TipoProceso


class Grupo(str, enum.Enum):
    CIVIL = "civil"
    ADMINISTRATIVO = "administrativo"
    CONTRALORIA = "contraloria"
    LABORAL = "laboral"


def grupo_de(tipo_identificador: TipoIdentificador, tipo_proceso: TipoProceso) -> Grupo:
    if tipo_identificador == TipoIdentificador.EXPEDIENTE_CONTRALORIA:
        return Grupo.CONTRALORIA
    if tipo_proceso == TipoProceso.ADMINISTRATIVO:
        return Grupo.ADMINISTRATIVO
    if tipo_proceso == TipoProceso.LABORAL:
        return Grupo.LABORAL
    return Grupo.CIVIL


def condicion_de_grupo(grupo: Grupo):
    es_contraloria = Expediente.tipo_identificador == TipoIdentificador.EXPEDIENTE_CONTRALORIA
    if grupo == Grupo.CONTRALORIA:
        return es_contraloria
    if grupo == Grupo.ADMINISTRATIVO:
        return and_(~es_contraloria, Expediente.tipo_proceso == TipoProceso.ADMINISTRATIVO)
    tipo = TipoProceso.LABORAL if grupo == Grupo.LABORAL else TipoProceso.CIVIL
    return and_(~es_contraloria, Expediente.tipo_proceso == tipo)

"""Importa todos los modelos para que Base.metadata los conozca (Alembic autogenerate, create_all)."""
from app.models.organizacion import Organizacion  # noqa: F401
from app.models.usuario import Usuario  # noqa: F401
from app.models.evento_auditoria import EventoAuditoria  # noqa: F401
from app.models.expediente import Expediente  # noqa: F401
from app.models.parte import Parte  # noqa: F401
from app.models.proceso_fuente import ProcesoFuente  # noqa: F401
from app.models.revision import Revision  # noqa: F401
from app.models.actuacion import Actuacion  # noqa: F401
from app.models.notificacion import Notificacion  # noqa: F401
from app.models.token_usuario import TokenUsuario  # noqa: F401

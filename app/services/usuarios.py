"""Usuarios de una organización: lista (selector de responsable, equipo) y
cambios de estado y rol. El alta es por invitación (`credenciales.py`) o, para
el primer usuario, con `scripts/crear_organizacion.py`."""
import uuid

from sqlalchemy.orm import Session

from app.models.organizacion import Organizacion
from app.models.usuario import RolUsuario, Usuario
from app.services import auditoria, credenciales


class UsuarioNoEncontrado(Exception):
    """No existe o es de otra organización: no se distingue."""


class CambioPropio(Exception):
    """Un administrador no se desactiva ni se quita el rol a sí mismo."""


class YaNoEsAdmin(Exception):
    """Perdió el rol entre la comprobación de la ruta y el cambio."""


def listar(db: Session, organizacion_id: uuid.UUID) -> list[Usuario]:
    return (
        db.query(Usuario)
        .filter_by(organizacion_id=organizacion_id)
        .order_by(Usuario.nombre, Usuario.id)
        .all()
    )


def actualizar(
    db: Session,
    organizacion_id: uuid.UUID,
    admin_id: uuid.UUID,
    usuario_id: uuid.UUID,
    *,
    activo: bool | None = None,
    rol: RolUsuario | None = None,
    ip: str | None = None,
) -> Usuario:
    """Cambia estado y/o rol. La organización nunca se queda sin administrador:
    nadie se toca a sí mismo, y los cambios van en serie (bloqueo de la fila de
    la organización) releyendo que quien los hace sigue siendo admin activo —
    si no, dos administradores podrían quitarse el rol a la vez el uno al otro."""
    db.query(Organizacion.id).filter_by(id=organizacion_id).with_for_update().one()
    admin = db.get(Usuario, admin_id, populate_existing=True)
    if admin is None or not admin.activo or admin.rol != RolUsuario.ADMIN:
        raise YaNoEsAdmin()
    usuario = (
        db.query(Usuario)
        .filter_by(id=usuario_id, organizacion_id=organizacion_id)
        .populate_existing()
        .one_or_none()
    )
    if usuario is None:
        raise UsuarioNoEncontrado()
    if usuario.id == admin_id and (activo is False or rol == RolUsuario.MIEMBRO):
        raise CambioPropio()

    def _registrar(accion: str, detalle: dict) -> None:
        auditoria.registrar(
            db,
            organizacion_id=organizacion_id,
            accion=accion,
            entidad="usuario",
            entidad_id=usuario.id,
            usuario_id=admin_id,
            detalle={"ip": ip, **detalle},
        )

    if activo is not None and usuario.activo != activo:
        usuario.activo = activo
        _registrar("reactivar" if activo else "desactivar", {})
    if rol is not None and usuario.rol != rol:
        anterior, usuario.rol = usuario.rol, rol
        _registrar("cambiar_rol", {"antes": anterior.value, "despues": rol.value})
    if not usuario.activo or usuario.rol != RolUsuario.ADMIN:
        credenciales.anular_invitaciones_de(db, organizacion_id, usuario.id)
    db.commit()
    return usuario

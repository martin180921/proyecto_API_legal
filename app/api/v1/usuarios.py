"""`/v1/usuarios` — lista (selector de responsable del SPA), invitación y
baja/alta de usuarios de la propia organización. Todo filtrado por la
`organizacion_id` del actor. Listar puede cualquiera; invitar, desactivar y
cambiar roles, solo un `admin` ([[Roles de usuario — administrador y miembro]]).
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db
from app.core.rate_limit import limite_superado, registrar_intento
from app.core.red import ip_cliente
from app.core.security import (
    REQUIERE_ADMIN,
    ActorActual,
    administrador_actual,
    usuario_actual_verificado,
)
from app.models.organizacion import Organizacion
from app.models.usuario import Usuario
from app.schemas.usuario import (
    ActualizarUsuarioRequest,
    InvitacionResponse,
    InvitarRequest,
    UsuarioListaResponse,
    UsuarioResponse,
)
from app.services import auditoria, credenciales, usuarios

router = APIRouter(prefix="/usuarios", tags=["usuarios"])


@router.get("", response_model=UsuarioListaResponse, operation_id="listar_usuarios")
def listar(
    actor: ActorActual = Depends(usuario_actual_verificado),
    db: Session = Depends(get_db),
) -> UsuarioListaResponse:
    return UsuarioListaResponse(items=usuarios.listar(db, actor.organizacion_id))


@router.post(
    "/invitaciones",
    response_model=InvitacionResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="invitar_usuario",
)
def invitar(
    payload: InvitarRequest,
    request: Request,
    actor: ActorActual = Depends(administrador_actual),
    db: Session = Depends(get_db),
) -> InvitacionResponse:
    """Crea un enlace de un solo uso (7 días) y lo envía por correo. También
    se devuelve en la respuesta: sin SMTP configurado, quien invita lo comparte
    a mano. Reinvitar al mismo correo invalida el enlace anterior."""
    clave = f"invitar:{actor.usuario_id}"
    if limite_superado(clave, limite=20):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Demasiadas invitaciones seguidas.")
    registrar_intento(clave)

    email = credenciales.normalizar_email(payload.email)
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Correo no válido.")
    if credenciales.usuarios_por_email(db, email, actor.organizacion_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ese correo ya tiene cuenta en tu organización.")

    quien = db.get(Usuario, actor.usuario_id)
    organizacion = db.get(Organizacion, actor.organizacion_id)
    token = credenciales.crear_token(
        db,
        organizacion_id=actor.organizacion_id,
        tipo="invitacion",
        email=email,
        nombre=(payload.nombre or None),
        creado_por=actor.usuario_id,
        rol=payload.rol,
    )
    auditoria.registrar(
        db,
        organizacion_id=actor.organizacion_id,
        accion="invitar",
        entidad="usuario",
        usuario_id=actor.usuario_id,
        detalle={"email": email, "rol": payload.rol.value, "ip": ip_cliente(request)},
    )
    db.commit()

    base = settings.base_publica(str(request.base_url))
    if base is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="El servidor no tiene URL pública configurada.")
    enlace = f"{base}/app/#/aceptar/{token}"
    asunto, cuerpo = credenciales.correo_invitacion(organizacion.nombre, quien.nombre, enlace)
    enviado = settings.alertas_proveedor == "smtp" and credenciales.enviar(email, asunto, cuerpo)
    return InvitacionResponse(email=email, enlace=enlace, correo_enviado=bool(enviado), vence_en_dias=7)


@router.patch("/{usuario_id}", response_model=UsuarioResponse, operation_id="actualizar_usuario")
def actualizar(
    usuario_id: uuid.UUID,
    payload: ActualizarUsuarioRequest,
    request: Request,
    actor: ActorActual = Depends(administrador_actual),
    db: Session = Depends(get_db),
) -> Usuario:
    """Desactiva, reactiva o cambia el rol de un compañero. No puedes
    desactivarte ni quitarte el rol a ti mismo: la organización se quedaría
    sin nadie que la administre."""
    try:
        return usuarios.actualizar(
            db,
            actor.organizacion_id,
            actor.usuario_id,
            usuario_id,
            activo=payload.activo,
            rol=payload.rol,
            ip=ip_cliente(request),
        )
    except usuarios.UsuarioNoEncontrado:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuario no encontrado")
    except usuarios.YaNoEsAdmin:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=REQUIERE_ADMIN)
    except usuarios.CambioPropio:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No puedes desactivar tu propia cuenta ni quitarte el rol de administrador.",
        )

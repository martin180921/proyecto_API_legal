"""Invitaciones, recuperación y cambio de contraseña.

Decisión y razones: [[Acceso por correo — invitación y recuperación]] (bóveda,
API Legal/Decisiones). Resumen: el alta es por invitación (un usuario ya dentro
invita a un correo); el registro abierto sigue detrás de `REGISTRO_ABIERTO`.
Los tokens son aleatorios de 256 bits, de un solo uso, y en la base solo vive
su SHA-256.
"""
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.token_usuario import TokenUsuario
from app.models.usuario import RolUsuario, Usuario
from app.services.alertas import ProveedorCorreo, proveedor_por_defecto

logger = logging.getLogger("api_legal")

VIGENCIA_INVITACION = timedelta(days=7)
VIGENCIA_RESTABLECER = timedelta(hours=1)

ENLACE_INVALIDO = "El enlace no es válido o ya venció. Pide uno nuevo."


def normalizar_email(email: str) -> str:
    return email.strip().lower()


def usuarios_por_email(db: Session, email: str, organizacion_id=None) -> list[Usuario]:
    consulta = db.query(Usuario).filter(func.lower(Usuario.email) == normalizar_email(email))
    if organizacion_id is not None:
        consulta = consulta.filter(Usuario.organizacion_id == organizacion_id)
    return consulta.all()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def crear_token(
    db: Session,
    *,
    organizacion_id,
    tipo: str,
    email: str,
    nombre: str | None = None,
    usuario_id=None,
    creado_por=None,
    rol: RolUsuario = RolUsuario.MIEMBRO,
) -> str:
    """Devuelve el token en claro (única vez que existe fuera del correo).
    Invalida los anteriores pendientes del mismo tipo y destinatario."""
    ahora = datetime.now(timezone.utc)
    pendientes = db.query(TokenUsuario).filter(
        TokenUsuario.organizacion_id == organizacion_id,
        TokenUsuario.tipo == tipo,
        func.lower(TokenUsuario.email) == normalizar_email(email),
        TokenUsuario.usado_en.is_(None),
    )
    for previo in pendientes:
        previo.usado_en = ahora
    token = secrets.token_urlsafe(32)
    vigencia = VIGENCIA_INVITACION if tipo == "invitacion" else VIGENCIA_RESTABLECER
    db.add(
        TokenUsuario(
            organizacion_id=organizacion_id,
            tipo=tipo,
            email=normalizar_email(email),
            nombre=nombre,
            usuario_id=usuario_id,
            creado_por_usuario_id=creado_por,
            rol=rol,
            token_hash=_hash(token),
            expira_en=ahora + vigencia,
        )
    )
    db.flush()
    return token


def anular_invitaciones_de(db: Session, organizacion_id, usuario_id) -> int:
    """Quien deja de poder invitar no debe conservar enlaces vivos: con uno
    dirigido a otro correo suyo volvería a entrar."""
    pendientes = db.query(TokenUsuario).filter_by(
        organizacion_id=organizacion_id,
        tipo="invitacion",
        creado_por_usuario_id=usuario_id,
        usado_en=None,
    ).all()
    for token in pendientes:
        token.usado_en = datetime.now(timezone.utc)
    return len(pendientes)


def buscar_vigente(db: Session, token: str, tipo: str, *, bloquear: bool = False) -> TokenUsuario:
    """El token existe, es del tipo pedido, no se usó y no venció. Un solo
    mensaje para todos los fallos: no se distingue inexistente de vencido."""
    consulta = db.query(TokenUsuario).filter_by(token_hash=_hash(token), tipo=tipo)
    if bloquear:
        consulta = consulta.with_for_update()
    fila = consulta.one_or_none()
    if fila is None or fila.usado_en is not None or fila.expira_en <= datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=ENLACE_INVALIDO)
    return fila


def enviar(destinatario: str, asunto: str, cuerpo: str, proveedor: ProveedorCorreo | None = None) -> bool:
    """Intenta enviar; nunca propaga el fallo (el flujo no debe revelar si el
    correo existe ni caerse por el SMTP). Devuelve si salió."""
    try:
        (proveedor or proveedor_por_defecto()).enviar(destinatario, asunto, cuerpo)
        return True
    except Exception:  # noqa: BLE001 — registrado sin datos personales
        logger.exception("correo_acceso_no_enviado")
        return False


def correo_invitacion(nombre_org: str, quien: str, enlace: str) -> tuple[str, str]:
    return (
        f"{quien} te invitó a API Legal",
        f"Hola,\n\n{quien} te invitó a la organización «{nombre_org}» en API Legal.\n\n"
        f"Crea tu contraseña aquí (el enlace vale 7 días y sirve una sola vez):\n{enlace}\n\n"
        "Si no esperabas esta invitación, ignora este correo.\n\n"
        "API Legal apoya la revisión del abogado; no la sustituye.",
    )


def correo_restablecer(enlace: str) -> tuple[str, str]:
    return (
        "Restablece tu contraseña de API Legal",
        "Hola,\n\nRecibimos una solicitud para restablecer tu contraseña.\n\n"
        f"Elige una nueva aquí (el enlace vale 1 hora y sirve una sola vez):\n{enlace}\n\n"
        "Si no fuiste tú, ignora este correo: tu contraseña no cambia.",
    )

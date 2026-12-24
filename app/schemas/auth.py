"""Esquemas de `/v1/auth`.

`email` se tipa como `str`, no `EmailStr`: `EmailStr` exige el extra
`email-validator`, que no está en la lista de dependencias que fija el plan
para T4 (`bcrypt`, `pyjwt`). Añadir una dependencia no pedida es la
clase de decisión silenciosa que las reglas de trabajo piden evitar — se deja
anotado aquí en vez de resolverlo de paso.
"""
import uuid

from pydantic import BaseModel, Field

from app.models.usuario import RolUsuario


class RegistroRequest(BaseModel):
    nombre_organizacion: str = Field(min_length=1, max_length=255)
    # Nombre del usuario, no de la organización — hace falta desde A.2.4
    # (Bloque A3, 2026-08-21) para que las alertas por correo al abogado
    # responsable tengan a quién dirigirse, no solo un email.
    nombre: str = Field(min_length=1, max_length=255)
    email: str = Field(min_length=3, max_length=255)
    contrasena: str = Field(min_length=8, max_length=72)


class RegistroResponse(BaseModel):
    organizacion_id: uuid.UUID
    organizacion_slug: str
    usuario_id: uuid.UUID
    email: str


class LoginRequest(BaseModel):
    # Opcional: sin ella se busca el correo en todas las organizaciones y solo
    # hace falta indicarla si el mismo correo y contraseña existen en varias.
    organizacion: str | None = Field(
        default=None, max_length=255, description="Slug de la organización (opcional)"
    )
    email: str = Field(min_length=3, max_length=255)
    contrasena: str = Field(min_length=1, max_length=72)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expira_en_segundos: int


class YoResponse(BaseModel):
    usuario_id: uuid.UUID
    organizacion_id: uuid.UUID
    email: str
    nombre: str | None = None
    organizacion: str | None = None
    rol: RolUsuario


class ConfigAccesoResponse(BaseModel):
    registro_abierto: bool
    correo_activo: bool = Field(description="Si el servidor envía correos de verdad")


class OlvideRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)


class RestablecerRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    contrasena: str = Field(min_length=8, max_length=72)


class CambiarContrasenaRequest(BaseModel):
    contrasena_actual: str = Field(min_length=1, max_length=72)
    contrasena_nueva: str = Field(min_length=8, max_length=72)


class ConsultarInvitacionRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class InvitacionInfoResponse(BaseModel):
    email: str
    nombre: str | None
    organizacion: str


class AceptarInvitacionRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    nombre: str = Field(min_length=1, max_length=255)
    contrasena: str = Field(min_length=8, max_length=72)


class MensajeResponse(BaseModel):
    mensaje: str

"""Esquema de `Usuario` para el selector de responsable del SPA (C.5, Bloque
C). Alta por invitación (`InvitarRequest`), no por contraseña dada."""
import uuid

from pydantic import BaseModel, Field, model_validator

from app.models.usuario import RolUsuario


class UsuarioResponse(BaseModel):
    id: uuid.UUID
    nombre: str
    email: str
    activo: bool
    rol: RolUsuario

    model_config = {"from_attributes": True}


class UsuarioListaResponse(BaseModel):
    items: list[UsuarioResponse]


class InvitarRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    nombre: str | None = Field(default=None, max_length=255)
    rol: RolUsuario = RolUsuario.MIEMBRO


class InvitacionResponse(BaseModel):
    email: str
    enlace: str
    correo_enviado: bool
    vence_en_dias: int


class ActualizarUsuarioRequest(BaseModel):
    """Solo se toca lo que llega; hace falta al menos uno de los dos."""

    model_config = {"extra": "forbid"}

    activo: bool | None = None
    rol: RolUsuario | None = None

    @model_validator(mode="after")
    def _algo_que_cambiar(self) -> "ActualizarUsuarioRequest":
        if self.activo is None and self.rol is None:
            raise ValueError("Indica `activo` o `rol`")
        return self

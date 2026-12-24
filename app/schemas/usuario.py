"""Esquema de `Usuario` para el selector de responsable del SPA (C.5, Bloque
C). Alta por invitación (`InvitarRequest`), no por contraseña dada."""
import uuid

from pydantic import BaseModel, Field


class UsuarioResponse(BaseModel):
    id: uuid.UUID
    nombre: str
    email: str
    activo: bool

    model_config = {"from_attributes": True}


class UsuarioListaResponse(BaseModel):
    items: list[UsuarioResponse]


class InvitarRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    nombre: str | None = Field(default=None, max_length=255)


class InvitacionResponse(BaseModel):
    email: str
    enlace: str
    correo_enviado: bool
    vence_en_dias: int


class ActualizarUsuarioRequest(BaseModel):
    activo: bool

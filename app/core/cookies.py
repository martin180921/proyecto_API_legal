"""Cookie de sesión y token CSRF (C.3, Bloque C).

La cookie `sesion` (httpOnly) lleva el mismo JWT que el header `Authorization:
Bearer`; la usan `app/web` y el SPA servido bajo `/app/`. Con cookie, toda
mutación exige doble envío: la cookie `csrf` (legible por JS, no httpOnly) debe
llegar igual en la cabecera `X-CSRF-Token`. Con Bearer no hay cookie ambiente
que un tercero pueda aprovechar, así que no se exige.
"""
import secrets

from app.core.config import settings
from app.core.security import EXPIRACION_TOKEN

NOMBRE_COOKIE = "sesion"
NOMBRE_COOKIE_CSRF = "csrf"
CABECERA_CSRF = "X-CSRF-Token"


def _opciones(httponly: bool) -> dict:
    """`secure` solo en producción: en local (HTTP) el navegador descartaría
    una cookie `secure` y nadie podría entrar."""
    return {
        "max_age": int(EXPIRACION_TOKEN.total_seconds()),
        "httponly": httponly,
        "samesite": "lax",
        "secure": settings.app_env == "production",
    }


def poner_cookie_sesion(response, token: str) -> None:
    response.set_cookie(NOMBRE_COOKIE, token, **_opciones(httponly=True))


def poner_cookie_csrf(response) -> None:
    response.set_cookie(NOMBRE_COOKIE_CSRF, secrets.token_urlsafe(32), **_opciones(httponly=False))


def borrar_cookies_sesion(response) -> None:
    response.delete_cookie(NOMBRE_COOKIE)
    response.delete_cookie(NOMBRE_COOKIE_CSRF)

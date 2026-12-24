"""`/v1/auth` — sesión de usuario, con el hueco dejado para API keys futuras.

Parámetros fijados por Martin el 2026-08-05 (Plan técnico por fases, bóveda),
no elegidos aquí: JWT HS256, expiración 8h sin refresh, rate-limit de login
con contador simple (`app/core/rate_limit.py`) de 5 intentos por clave en 15
minutos, con evento de auditoría al superarlo. El login recibe organización
(slug) + email + contraseña como campos explícitos, no subdominio — decisión
directa de [[Email único por organización, no global]].

Qué deja este módulo en el audit log
------------------------------------
| Qué pasa            | accion               | entidad        | usuario_id      |
|---------------------|----------------------|----------------|-----------------|
| Registro            | `crear`              | `organizacion` / `usuario` | el creado |
| Login correcto      | `login`              | `sesion`       | quien entra     |
| Contraseña mala     | `login_fallido`      | `login_fallido`| quien lo intenta |
| Email inexistente   | `login_fallido`      | `login_fallido`| NULL            |
| Rate-limit superado | `rate_limit_superado`| `login_fallido`| NULL            |

*Quién entró y cuándo* es el evento principal de una plataforma legal con un
audit log de posible valor probatorio, así que el login correcto deja rastro
igual que el fallido. En `detalle` va la IP (y el email en los fallidos, que
es lo que se estaba probando) — **nunca la contraseña ni el token**.

Sobre el rate-limit y el audit log: `eventos_auditoria.organizacion_id` es
NOT NULL ([[Multi-tenancy y audit log desde el día 1]]), así que un intento
de login contra un slug que no existe no puede dejar evento — no hay
organización a la que atribuirlo. Se responde 401 sin más, igual que con
credenciales inválidas: no se distingue "organización inexistente" de
"contraseña incorrecta" en la respuesta, para no revelar qué slugs existen.
"""
import logging
import re
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.cookies import borrar_cookies_sesion, poner_cookie_csrf, poner_cookie_sesion
from app.core.db import get_db
from app.core.rate_limit import limite_superado, limpiar, registrar_intento
from app.core.red import ip_cliente
from app.core.security import (
    EXPIRACION_TOKEN,
    ActorActual,
    actor_valido_y_activo,
    crear_token_sesion,
    hash_contrasena,
    usuario_actual,
    usuario_actual_verificado,
    verificar_contrasena,
)
from app.models.organizacion import Organizacion
from app.models.usuario import RolUsuario, Usuario
from app.schemas.auth import (
    AceptarInvitacionRequest,
    CambiarContrasenaRequest,
    ConfigAccesoResponse,
    ConsultarInvitacionRequest,
    InvitacionInfoResponse,
    LoginRequest,
    MensajeResponse,
    OlvideRequest,
    RegistroRequest,
    RegistroResponse,
    RestablecerRequest,
    TokenResponse,
    YoResponse,
)
from app.services import auditoria, credenciales
from app.services.autenticacion import intentar_login

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger("api_legal")

# Tope de reintentos ante una colisión de slug. Con tres ya se ha probado un
# sufijo aleatorio nuevo dos veces; si aún choca, no es concurrencia, es otra
# cosa — y un bucle sin tope en un endpoint público es un problema peor que el
# que resuelve.
MAXIMO_INTENTOS_SLUG = 3


def _slugify(texto: str) -> str:
    slug = texto.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")
    return slug or "org"


def _generar_slug_unico(db: Session, nombre: str) -> str:
    """Reutiliza `MAXIMO_INTENTOS_SLUG` también como tope de este bucle: es un
    número distinto de problema (aquí no hace falta concurrencia, solo que
    `token_hex` repita), pero un mismo orden de magnitud de intentos es
    razonable para los dos, y no vale la pena una segunda constante para eso.
    """
    base = _slugify(nombre)
    slug = base
    intentos = 0
    while db.query(Organizacion).filter_by(slug=slug).one_or_none() is not None:
        if intentos >= MAXIMO_INTENTOS_SLUG:
            logger.error("colision_espacio_de_slugs", extra={"nombre": nombre})
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="No se pudo generar un identificador único para la organización.",
            )
        slug = f"{base}-{secrets.token_hex(4)}"
        intentos += 1
    return slug


def _crear_organizacion_y_usuario(
    db: Session, payload: RegistroRequest
) -> tuple[Organizacion, Usuario]:
    """Crea la organización, su primer usuario y los dos eventos de auditoría.

    Está fuera del endpoint para que el reintento por colisión de slug pueda
    repetirla entera: tras un `rollback` no queda nada en pie, ni la
    organización ni el usuario ni los eventos, así que reintentar solo el
    `INSERT` de la organización dejaría el resto huérfano.
    """
    slug = _generar_slug_unico(db, payload.nombre_organizacion)
    organizacion = Organizacion(nombre=payload.nombre_organizacion, slug=slug)
    db.add(organizacion)
    db.flush()

    usuario = Usuario(
        organizacion_id=organizacion.id,
        email=payload.email,
        nombre=payload.nombre,
        contrasena_hash=hash_contrasena(payload.contrasena),
        rol=RolUsuario.ADMIN,  # quien crea la organización la administra
    )
    db.add(usuario)
    db.flush()

    auditoria.registrar(
        db,
        organizacion_id=organizacion.id,
        accion="crear",
        entidad="organizacion",
        entidad_id=organizacion.id,
    )
    auditoria.registrar(
        db,
        organizacion_id=organizacion.id,
        accion="crear",
        entidad="usuario",
        entidad_id=usuario.id,
        usuario_id=usuario.id,
    )
    db.commit()
    return organizacion, usuario


@router.post(
    "/registro",
    response_model=RegistroResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="registrar_organizacion",
)
def registro(
    payload: RegistroRequest, request: Request, db: Session = Depends(get_db)
) -> RegistroResponse:
    if not settings.registro_abierto:
        # 403 antes de tocar la base de datos y antes de bcrypt: con el
        # registro cerrado, esta petición no debe costar nada. El mensaje es
        # neutro a propósito — no dice si la instancia podría abrirse ni cómo.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El registro no está disponible en esta instancia.",
        )

    # Rate-limit por IP aunque el registro esté abierto: es barato y cubre el
    # día que se abra. Se cuenta ANTES de trabajar, porque lo que se limita es
    # el trabajo caro (bcrypt) y la creación de organizaciones, no el error.
    #
    # Este 429 no deja evento de auditoría, y no es un olvido:
    # `eventos_auditoria.organizacion_id` es NOT NULL y aquí todavía no hay
    # ninguna organización a la que atribuirlo — el mismo razonamiento que el
    # del slug inexistente en el login (ver docstring del módulo).
    clave_registro = f"registro:ip:{ip_cliente(request)}"
    if limite_superado(clave_registro):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiados registros desde esta dirección. Intenta de nuevo en unos minutos.",
        )
    registrar_intento(clave_registro)

    # `_generar_slug_unico` consulta y luego inserta, así que dos registros
    # concurrentes con el mismo nombre pueden elegir el mismo slug y chocar
    # contra el índice único. Sin capturarlo, el IntegrityError sube sin más:
    # 500 genérico y sesión en estado inconsistente. Con un solo usuario no
    # pasa nunca; es de los defectos que solo aparecen el día que importa.
    #
    # Se reintenta con un sufijo nuevo —la siguiente llamada ya ve el slug
    # ocupado— y con un tope, nunca un bucle infinito. Agotados los intentos
    # es un conflicto de verdad, y eso es un 409, no un 500.
    for _ in range(MAXIMO_INTENTOS_SLUG):
        try:
            organizacion, usuario = _crear_organizacion_y_usuario(db, payload)
            break
        except IntegrityError:
            db.rollback()
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No se pudo crear la organización. Vuelve a intentarlo.",
        )

    return RegistroResponse(
        organizacion_id=organizacion.id,
        organizacion_slug=organizacion.slug,
        usuario_id=usuario.id,
        email=usuario.email,
    )


@router.post("/login", response_model=TokenResponse, operation_id="iniciar_sesion")
def login(
    payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)
) -> TokenResponse:
    # El núcleo (rate-limit, verificación y auditoría) vive en
    # `app/services/autenticacion.py`.
    resultado = intentar_login(db, payload.organizacion, payload.email, payload.contrasena, ip_cliente(request))
    # Además del token en el cuerpo (integraciones), la cookie httpOnly y el
    # token CSRF para el SPA (C.3): sin leer el token desde JavaScript.
    poner_cookie_sesion(response, resultado.token)
    poner_cookie_csrf(response)
    return TokenResponse(
        access_token=resultado.token,
        expira_en_segundos=int(EXPIRACION_TOKEN.total_seconds()),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, operation_id="cerrar_sesion")
def logout(response: Response) -> None:
    """Borra la cookie de sesión y la de CSRF. Idempotente y sin autenticar:
    cerrar una sesión que ya no existe no debe fallar."""
    borrar_cookies_sesion(response)


@router.get("/yo", response_model=YoResponse, operation_id="obtener_actor_actual")
def yo(actor: ActorActual = Depends(usuario_actual), db: Session = Depends(get_db)) -> YoResponse:
    usuario = db.get(Usuario, actor.usuario_id)
    # Revalida contra la base: usuario desactivado o sesión cortada por un
    # cambio de contraseña no "restauran" sesión en el SPA.
    if usuario is None or not actor_valido_y_activo(db, actor):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token inválido o expirado")
    organizacion = db.get(Organizacion, usuario.organizacion_id)

    return YoResponse(
        usuario_id=usuario.id,
        organizacion_id=usuario.organizacion_id,
        email=usuario.email,
        nombre=usuario.nombre,
        organizacion=organizacion.nombre if organizacion else None,
        rol=usuario.rol,
    )


# --- Acceso por correo: invitación, recuperación y cambio de contraseña ------
# Decisión: [[Acceso por correo — invitación y recuperación]] (bóveda).

MENSAJE_OLVIDE = "Si el correo está registrado, te enviamos un enlace para elegir una contraseña nueva."
MSG_LIMITE = "Demasiadas solicitudes desde esta dirección. Intenta de nuevo en unos minutos."


def _limitar_ip(request: Request, prefijo: str, limite: int = 10) -> None:
    clave = f"{prefijo}:ip:{ip_cliente(request)}"
    if limite_superado(clave, limite=limite):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=MSG_LIMITE)
    registrar_intento(clave)


def _abrir_sesion(response: Response, usuario: Usuario) -> TokenResponse:
    token = crear_token_sesion(usuario.id, usuario.organizacion_id)
    poner_cookie_sesion(response, token)
    poner_cookie_csrf(response)
    return TokenResponse(access_token=token, expira_en_segundos=int(EXPIRACION_TOKEN.total_seconds()))


@router.get("/config", response_model=ConfigAccesoResponse, operation_id="configuracion_de_acceso")
def configuracion() -> ConfigAccesoResponse:
    """Lo que la pantalla de acceso necesita saber antes de iniciar sesión."""
    return ConfigAccesoResponse(
        registro_abierto=settings.registro_abierto,
        correo_activo=settings.alertas_proveedor == "smtp",
    )


@router.post("/olvide", response_model=MensajeResponse, operation_id="solicitar_restablecer_contrasena")
def olvide(
    payload: OlvideRequest,
    request: Request,
    tareas: BackgroundTasks,
    db: Session = Depends(get_db),
) -> MensajeResponse:
    """Respuesta idéntica exista o no el correo (no revela quién tiene cuenta)."""
    _limitar_ip(request, "olvide", limite=5)
    limite_correo = f"olvide:correo:{credenciales.normalizar_email(payload.email)}"
    base = settings.base_publica(str(request.base_url))
    if base is None:
        logger.error("sin_url_publica_no_se_envian_enlaces")
    elif not limite_superado(limite_correo, limite=3):
        registrar_intento(limite_correo)
        for usuario in credenciales.usuarios_por_email(db, payload.email):
            if not usuario.activo:
                continue
            token = credenciales.crear_token(
                db,
                organizacion_id=usuario.organizacion_id,
                tipo="restablecer",
                email=usuario.email,
                usuario_id=usuario.id,
            )
            auditoria.registrar(
                db,
                organizacion_id=usuario.organizacion_id,
                accion="solicitar_restablecer",
                entidad="usuario",
                entidad_id=usuario.id,
                usuario_id=usuario.id,
                detalle={"ip": ip_cliente(request)},
            )
            db.commit()
            asunto, cuerpo = credenciales.correo_restablecer(f"{base}/app/#/restablecer/{token}")
            # Fuera de la respuesta: el tiempo de SMTP delataría qué correos existen.
            tareas.add_task(credenciales.enviar, usuario.email, asunto, cuerpo)
    return MensajeResponse(mensaje=MENSAJE_OLVIDE)


@router.post("/restablecer", response_model=TokenResponse, operation_id="restablecer_contrasena")
def restablecer(
    payload: RestablecerRequest, request: Request, response: Response, db: Session = Depends(get_db)
) -> TokenResponse:
    _limitar_ip(request, "token", limite=20)
    token = credenciales.buscar_vigente(db, payload.token, "restablecer", bloquear=True)
    usuario = db.get(Usuario, token.usuario_id)
    if (
        usuario is None
        or not usuario.activo
        or usuario.organizacion_id != token.organizacion_id
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=credenciales.ENLACE_INVALIDO)
    ahora = datetime.now(timezone.utc)
    usuario.contrasena_hash = hash_contrasena(payload.contrasena)
    usuario.sesiones_desde = ahora  # corta las sesiones anteriores
    token.usado_en = ahora
    auditoria.registrar(
        db,
        organizacion_id=usuario.organizacion_id,
        accion="restablecer_contrasena",
        entidad="usuario",
        entidad_id=usuario.id,
        usuario_id=usuario.id,
        detalle={"ip": ip_cliente(request)},
    )
    db.commit()
    return _abrir_sesion(response, usuario)


@router.post(
    "/invitacion", response_model=InvitacionInfoResponse, operation_id="consultar_invitacion"
)
def consultar_invitacion(
    payload: ConsultarInvitacionRequest, request: Request, db: Session = Depends(get_db)
) -> InvitacionInfoResponse:
    """Qué se muestra en la pantalla de aceptar: a qué organización y con qué correo."""
    _limitar_ip(request, "token", limite=20)
    token = credenciales.buscar_vigente(db, payload.token, "invitacion")
    organizacion = db.get(Organizacion, token.organizacion_id)
    return InvitacionInfoResponse(
        email=token.email, nombre=token.nombre, organizacion=organizacion.nombre
    )


@router.post(
    "/aceptar-invitacion", response_model=TokenResponse, operation_id="aceptar_invitacion"
)
def aceptar_invitacion(
    payload: AceptarInvitacionRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    _limitar_ip(request, "token", limite=20)
    token = credenciales.buscar_vigente(db, payload.token, "invitacion", bloquear=True)
    if credenciales.usuarios_por_email(db, token.email, token.organizacion_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ese correo ya tiene cuenta. Inicia sesión.")
    usuario = Usuario(
        organizacion_id=token.organizacion_id,
        email=token.email,
        nombre=payload.nombre.strip(),
        contrasena_hash=hash_contrasena(payload.contrasena),
        rol=token.rol,
    )
    db.add(usuario)
    db.flush()
    token.usado_en = datetime.now(timezone.utc)
    auditoria.registrar(
        db,
        organizacion_id=usuario.organizacion_id,
        accion="aceptar_invitacion",
        entidad="usuario",
        entidad_id=usuario.id,
        usuario_id=usuario.id,
        detalle={"ip": ip_cliente(request), "invitado_por": str(token.creado_por_usuario_id)},
    )
    db.commit()
    return _abrir_sesion(response, usuario)


@router.post(
    "/cambiar-contrasena", response_model=TokenResponse, operation_id="cambiar_contrasena"
)
def cambiar_contrasena(
    payload: CambiarContrasenaRequest,
    request: Request,
    response: Response,
    actor: ActorActual = Depends(usuario_actual_verificado),
    db: Session = Depends(get_db),
) -> TokenResponse:
    clave = f"cambiar:{actor.usuario_id}"
    if limite_superado(clave):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=MSG_LIMITE)
    usuario = db.get(Usuario, actor.usuario_id)
    if not verificar_contrasena(payload.contrasena_actual, usuario.contrasena_hash):
        registrar_intento(clave)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La contraseña actual no es correcta.")
    limpiar(clave)
    usuario.contrasena_hash = hash_contrasena(payload.contrasena_nueva)
    usuario.sesiones_desde = datetime.now(timezone.utc)
    auditoria.registrar(
        db,
        organizacion_id=usuario.organizacion_id,
        accion="cambiar_contrasena",
        entidad="usuario",
        entidad_id=usuario.id,
        usuario_id=usuario.id,
        detalle={"ip": ip_cliente(request)},
    )
    db.commit()
    return _abrir_sesion(response, usuario)

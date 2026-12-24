"""Núcleo del login, compartido entre `/v1/auth/login` (JSON, header
`Authorization: Bearer`) y `app/web` (cookie httpOnly con el mismo JWT).

Extraído de `app/api/v1/auth.py` al construir `app/web/` (Etapa Entrada,
S3–4): la alternativa era reimplementar rate-limit + verificación de
contraseña + auditoría una segunda vez para la superficie web, y duplicar
código security-sensitive es exactamente el tipo de divergencia que este
proyecto no se puede permitir en auth.

Bloque A1 (2026-08-16) cerró el oráculo de temporización (A.1.2): los tres
caminos de fallo —organización inexistente, usuario inexistente, contraseña
incorrecta— cuestan lo mismo gracias a `verificar_o_quemar_tiempo`
(`app/core/security.py`), y una clave de rate-limit global por IP
(`login:ip:{ip}`), comprobada antes de resolver el slug, limita también el
camino que antes no consumía nada. Mensajes de error y códigos de estado
siguen siendo los mismos que siempre.
"""
import uuid
from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.rate_limit import (
    LIMITE_INTENTOS_IP_GLOBAL,
    limite_superado,
    limpiar,
    marcar_auditado,
    registrar_intento,
)
from app.core.security import crear_token_sesion, verificar_o_quemar_tiempo
from app.models.organizacion import Organizacion
from app.models.usuario import Usuario
from app.services import auditoria
from app.services.credenciales import normalizar_email, usuarios_por_email


@dataclass(frozen=True)
class ResultadoLogin:
    token: str
    usuario_id: uuid.UUID
    organizacion_id: uuid.UUID


def _login_por_correo(db: Session, email: str, contrasena: str, ip: str) -> ResultadoLogin:
    """Login sin indicar organización: se busca el correo en todas y se prueba
    la contraseña contra cada cuenta activa que lo tenga. Una coincidencia
    entra; ninguna es 401 genérico; varias (mismo correo y misma contraseña en
    dos organizaciones) es 409 y el SPA pide el identificador de organización.

    Cada intento corre al menos un bcrypt (señuelo si no hay cuentas): mismo
    coste con correo inexistente que con contraseña mala (A.1.2). Los fallos
    cuentan contra la IP y contra el correo, y se auditan en cada organización
    donde el correo existe (si no existe en ninguna no hay a quién atribuirlo,
    igual que con un slug inexistente)."""
    clave_ip_global = f"login:ip:{ip}"
    clave_correo = f"login:correo:{normalizar_email(email)}"
    if limite_superado(clave_ip_global, limite=LIMITE_INTENTOS_IP_GLOBAL) or limite_superado(
        clave_correo
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiados intentos fallidos. Intenta de nuevo en unos minutos.",
        )

    candidatos = usuarios_por_email(db, email)
    if not candidatos:
        verificar_o_quemar_tiempo(contrasena, None)
    aciertos = [
        u for u in candidatos if verificar_o_quemar_tiempo(contrasena, u.contrasena_hash) and u.activo
    ]

    if len(aciertos) == 1:
        usuario = aciertos[0]
        limpiar(clave_correo)
        auditoria.registrar(
            db,
            organizacion_id=usuario.organizacion_id,
            accion="login",
            entidad="sesion",
            entidad_id=None,
            usuario_id=usuario.id,
            detalle={"ip": ip},
        )
        db.commit()
        return ResultadoLogin(
            token=crear_token_sesion(usuario.id, usuario.organizacion_id),
            usuario_id=usuario.id,
            organizacion_id=usuario.organizacion_id,
        )

    if len(aciertos) > 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tu correo existe en más de una organización. Indica a cuál quieres entrar.",
        )

    registrar_intento(clave_correo)
    registrar_intento(clave_ip_global)
    for usuario in candidatos:
        auditoria.registrar(
            db,
            organizacion_id=usuario.organizacion_id,
            accion="login_fallido",
            entidad="login_fallido",
            usuario_id=usuario.id,
            detalle={"ip": ip, "email": email},
        )
    db.commit()
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail="Correo o contraseña incorrectos"
    )


def intentar_login(
    db: Session, organizacion_slug: str | None, email: str, contrasena: str, ip: str
) -> ResultadoLogin:
    """Levanta `HTTPException` (401 o 429) igual que hacía el endpoint
    original: cada llamador decide qué hacer con ella (el JSON la deja subir
    tal cual, la web la convierte en un formulario con error)."""
    if not organizacion_slug or not organizacion_slug.strip():
        return _login_por_correo(db, email, contrasena, ip)
    clave_ip_global = f"login:ip:{ip}"

    # Comprobada ANTES de resolver el slug, y sin depender de que la
    # organización exista: antes, un slug inexistente se rechazaba con un
    # SELECT (~1ms) sin tocar ningún contador, así que la enumeración de
    # organizaciones era ilimitada (A.1.2). Con umbral propio, más alto que el
    # de las claves por-organización (Bloque A1 bis, 2026-08-16,
    # `app/core/rate_limit.py::LIMITE_INTENTOS_IP_GLOBAL`): esta clave es un
    # tope de enumeración, no la defensa contra fuerza bruta de una cuenta
    # concreta — eso lo hacen `clave_usuario`/`clave_ip` de más abajo, y con el
    # mismo umbral que esta la dejaban inalcanzables en un ataque de una sola
    # IP contra una organización real, porque las tres suben en el mismo fallo
    # y la global, comprobada primero, ganaba siempre.
    if limite_superado(clave_ip_global, limite=LIMITE_INTENTOS_IP_GLOBAL):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiados intentos fallidos. Intenta de nuevo en unos minutos.",
        )

    organizacion = db.query(Organizacion).filter_by(slug=organizacion_slug).one_or_none()
    if organizacion is None:
        # Sin organización no hay `organizacion_id` para el audit log ni para
        # el contador de rate-limit por-organización: `eventos_auditoria.
        # organizacion_id` es NOT NULL y aquí no hay a quién atribuir el
        # evento — mismo razonamiento que `/registro` (ver
        # `app/api/v1/auth.py`). Se limita el intento con la clave global
        # aunque no se pueda auditar; son dos cosas distintas y hasta ahora
        # estaban acopladas de más. `verificar_o_quemar_tiempo` con hash=None
        # corre bcrypt contra el señuelo para que este camino cueste lo mismo
        # que una contraseña incorrecta (A.1.2).
        registrar_intento(clave_ip_global)
        verificar_o_quemar_tiempo(contrasena, None)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Credenciales inválidas")

    clave_usuario = f"login:org:{organizacion.id}:email:{email}"
    clave_ip = f"login:org:{organizacion.id}:ip:{ip}"

    superadas = [clave for clave in (clave_usuario, clave_ip) if limite_superado(clave)]
    if superadas:
        # Se audita solo la TRANSICIÓN, no cada petición bloqueada — ver
        # `app/api/v1/auth.py` para el razonamiento completo.
        nuevas = [clave for clave in superadas if marcar_auditado(clave)]
        if nuevas:
            auditoria.registrar(
                db,
                organizacion_id=organizacion.id,
                accion="rate_limit_superado",
                entidad="login_fallido",
                detalle={"ip": ip, "email": email},
            )
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiados intentos fallidos. Intenta de nuevo en unos minutos.",
        )

    # Sin distinguir mayúsculas: el correo se teclea a mano (Ana@ == ana@).
    encontrados = usuarios_por_email(db, email, organizacion.id)
    usuario = encontrados[0] if encontrados else None
    contrasena_hash = usuario.contrasena_hash if usuario is not None else None
    credenciales_ok = verificar_o_quemar_tiempo(contrasena, contrasena_hash)

    # `usuario.activo` solo se lee cuando `credenciales_ok` es True: en ese
    # caso `usuario` no puede ser None (la contraseña coincidió contra un hash
    # real), así que no hace falta guardar aparte. Un usuario desactivado
    # cuenta como credencial inválida — mismo 401 genérico y mismo evento
    # `login_fallido` que una contraseña mala, para no revelar por el mensaje
    # que la cuenta existe y está desactivada (R.2). `verificar_o_quemar_tiempo`
    # ya corrió arriba pase lo que pase: cortar antes por `activo` reabriría el
    # oráculo de temporización que A.1.2 cerró.
    if not credenciales_ok or not usuario.activo:
        registrar_intento(clave_usuario)
        registrar_intento(clave_ip)
        registrar_intento(clave_ip_global)
        auditoria.registrar(
            db,
            organizacion_id=organizacion.id,
            accion="login_fallido",
            entidad="login_fallido",
            usuario_id=usuario.id if usuario is not None else None,
            detalle={"ip": ip, "email": email},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Credenciales inválidas")

    # Un acierto borra solo el historial de la cuenta (R.5): las claves por IP
    # quedan vivas y caducan por ventana. Limpiarlas también dejaba borrar el
    # tope de enumeración con cualquier login válido — quien tuviera una
    # cuenta (o un registro abierto) podía intercalar su propio login cada
    # pocos intentos y reiniciar el contador de *password spraying* contra
    # muchos correos distintos, sin llegar nunca al umbral.
    limpiar(clave_usuario)

    auditoria.registrar(
        db,
        organizacion_id=organizacion.id,
        accion="login",
        entidad="sesion",
        entidad_id=None,
        usuario_id=usuario.id,
        detalle={"ip": ip},
    )
    db.commit()

    token = crear_token_sesion(usuario.id, organizacion.id)
    return ResultadoLogin(token=token, usuario_id=usuario.id, organizacion_id=organizacion.id)

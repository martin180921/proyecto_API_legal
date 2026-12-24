"""Alertas por correo al abogado responsable (Etapa Resultado, regla 7).

Dos pasos separados, como fija `Notificacion`:

1. `encolar_novedades`: por cada `Revision` `con_novedad` reciente, una
   notificación `pendiente` para el responsable del expediente. Idempotente.
2. `enviar_pendientes`: compone el correo desde `actuaciones` y lo manda por el
   proveedor; reintenta y, tras `MAX_INTENTOS`, deja la fila `fallida` con el
   motivo. Un fallo de envío nunca tumba el job ni toca `revisiones`.

El texto de una actuación viene de un documento judicial: es **dato, no
instrucción**. Va en un correo de texto plano, sin HTML ni enlaces generados a
partir de él.
"""
from __future__ import annotations

import logging
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.actuacion import Actuacion
from app.models.expediente import Expediente
from app.models.notificacion import CanalNotificacion, EstadoNotificacion, Notificacion
from app.models.revision import ResultadoRevision, Revision
from app.models.usuario import Usuario
from app.services.clasificador import clasificar
from app.services.resumen_ia import resumir_con_respaldo

logger = logging.getLogger("api_legal.alertas")

MAX_INTENTOS = 3
_COLOMBIA = timezone(timedelta(hours=-5))  # sin horario de verano
_ANOTACION_MAX = 300


class ProveedorCorreo(Protocol):
    def enviar(self, destinatario: str, asunto: str, cuerpo: str) -> None: ...


class ProveedorConsola:
    """Registra que enviaría, sin el cuerpo (puede traer datos de partes)."""

    def enviar(self, destinatario: str, asunto: str, cuerpo: str) -> None:
        logger.info("alertas[consola]: enviaría un correo", extra={"asunto": asunto})


class ProveedorSmtp:
    def __init__(self, host: str, puerto: int, usuario: str, contrasena: str, remitente: str):
        self.host, self.puerto = host, puerto
        self.usuario, self.contrasena, self.remitente = usuario, contrasena, remitente

    def enviar(self, destinatario: str, asunto: str, cuerpo: str) -> None:
        mensaje = EmailMessage()
        mensaje["From"], mensaje["To"], mensaje["Subject"] = self.remitente, destinatario, asunto
        mensaje.set_content(cuerpo)
        with smtplib.SMTP(self.host, self.puerto, timeout=30) as smtp:
            smtp.starttls()
            if self.usuario:
                smtp.login(self.usuario, self.contrasena)
            smtp.send_message(mensaje)


def proveedor_por_defecto() -> ProveedorCorreo:
    if settings.alertas_proveedor == "smtp":
        if not (settings.smtp_host and settings.smtp_remitente):
            raise RuntimeError("ALERTAS_PROVEEDOR=smtp exige SMTP_HOST y SMTP_REMITENTE")
        return ProveedorSmtp(
            settings.smtp_host,
            settings.smtp_puerto,
            settings.smtp_usuario,
            settings.smtp_contrasena,
            settings.smtp_remitente,
        )
    return ProveedorConsola()


def encolar_novedades(
    db: Session, desde: datetime | None = None, ahora: datetime | None = None
) -> int:
    """Encola un aviso por cada revisión `con_novedad` desde `desde` (por
    defecto, los últimos `alertas_ventana_dias`: activar las alertas no
    reenvía el histórico). Solo a expedientes con responsable activo. Devuelve
    cuántas filas nuevas."""
    ahora = ahora or datetime.now(timezone.utc)
    desde = desde or ahora - timedelta(days=settings.alertas_ventana_dias)
    candidatas = db.execute(
        select(Revision.id, Revision.organizacion_id, Expediente.responsable_usuario_id)
        .join(
            Expediente,
            (Expediente.organizacion_id == Revision.organizacion_id)
            & (Expediente.id == Revision.expediente_id),
        )
        .join(
            Usuario,
            (Usuario.organizacion_id == Expediente.organizacion_id)
            & (Usuario.id == Expediente.responsable_usuario_id),
        )
        .where(
            Revision.resultado == ResultadoRevision.CON_NOVEDAD,
            Revision.revisado_en >= desde,
            Usuario.activo.is_(True),
        )
    ).all()
    nuevas = 0
    for revision_id, org_id, usuario_id in candidatas:
        existe = db.scalar(
            select(Notificacion.id).where(
                Notificacion.organizacion_id == org_id,
                Notificacion.revision_id == revision_id,
                Notificacion.destinatario_usuario_id == usuario_id,
                Notificacion.canal == CanalNotificacion.EMAIL,
            )
        )
        if existe is not None:
            continue
        db.add(
            Notificacion(
                organizacion_id=org_id,
                revision_id=revision_id,
                destinatario_usuario_id=usuario_id,
                canal=CanalNotificacion.EMAIL,
                estado=EstadoNotificacion.PENDIENTE,
                intentos=0,
            )
        )
        nuevas += 1
    db.commit()
    return nuevas


def componer(db: Session, notificacion: Notificacion) -> tuple[str, str]:
    """(asunto, cuerpo) de una notificación, en texto plano."""
    revision = db.get(Revision, notificacion.revision_id)
    expediente = db.get(Expediente, revision.expediente_id)
    actuaciones = db.scalars(
        select(Actuacion)
        .where(
            Actuacion.organizacion_id == notificacion.organizacion_id,
            Actuacion.revision_id == revision.id,
        )
        .order_by(Actuacion.fecha_actuacion.desc(), Actuacion.id_externo.desc())
    ).all()
    lineas = [
        f"Expediente: {expediente.identificador}",
        f"Despacho: {expediente.juzgado or expediente.despacho or 'sin dato'}",
        f"Revisado: {revision.revisado_en.astimezone(_COLOMBIA):%Y-%m-%d %H:%M} (hora de Colombia)",
        "",
        f"Actuaciones nuevas ({len(actuaciones)}):",
    ]
    for a in actuaciones:
        anotacion = (a.anotacion or "").strip()
        if len(anotacion) > _ANOTACION_MAX:
            anotacion = anotacion[:_ANOTACION_MAX] + "…"
        lineas.append(
            f"- {a.fecha_actuacion.astimezone(_COLOMBIA):%Y-%m-%d} · {a.tipo} [{clasificar(a.tipo, a.anotacion).value}]"
            + (f" — {anotacion}" if anotacion else "")
        )
    lineas += [
        "",
        "Resumen preliminar: " + resumir_con_respaldo("\n".join(lineas)),
        "",
        "Aviso automático del sistema. Verifique siempre en el portal de la Rama Judicial.",
    ]
    return f"Novedad en {expediente.identificador}", "\n".join(lineas)


def enviar_pendientes(db: Session, proveedor: ProveedorCorreo) -> dict[str, int]:
    """Envía las pendientes. Cuenta `enviadas`, `reintentables`, `fallidas` y
    `descartadas` (el destinatario ya no tiene acceso; no es un error)."""
    cuenta = {"enviadas": 0, "reintentables": 0, "fallidas": 0, "descartadas": 0}
    pendientes = db.scalars(
        select(Notificacion)
        .where(Notificacion.estado == EstadoNotificacion.PENDIENTE)
        .order_by(Notificacion.creado_en)
    ).all()
    for n in pendientes:
        usuario = db.get(Usuario, n.destinatario_usuario_id)
        if not usuario.activo:
            # Desactivado entre encolar y enviar: ya no debe recibir datos de casos.
            n.estado = EstadoNotificacion.FALLIDA
            n.error = "destinatario desactivado"
            cuenta["descartadas"] += 1
            db.commit()
            continue
        destino = settings.alertas_destino_forzado or usuario.email
        try:
            asunto, cuerpo = componer(db, n)
            if settings.alertas_destino_forzado:
                asunto = f"[PRUEBA para {usuario.email}] {asunto}"
            proveedor.enviar(destino, asunto, cuerpo)
        except Exception as e:  # noqa: BLE001 - un envío fallido no tumba el job
            n.intentos += 1
            n.error = f"{type(e).__name__}: {e}"[:500]
            if n.intentos >= MAX_INTENTOS:
                n.estado = EstadoNotificacion.FALLIDA
                cuenta["fallidas"] += 1
            else:
                cuenta["reintentables"] += 1
            logger.warning("alertas: envío fallido", extra={"notificacion_id": str(n.id)})
        else:
            n.intentos += 1
            n.estado = EstadoNotificacion.ENVIADA
            n.enviada_en = datetime.now(timezone.utc)
            n.error = None
            cuenta["enviadas"] += 1
        db.commit()
    return cuenta


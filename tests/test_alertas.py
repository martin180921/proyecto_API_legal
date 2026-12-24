"""Alertas por correo: cola idempotente, envío, reintentos, destino forzado y
el candado (apagadas por defecto)."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.jobs import alertas as job
from app.models.actuacion import Actuacion
from app.models.expediente import Expediente, Seguimiento, TipoIdentificador, TipoProceso
from app.models.notificacion import CanalNotificacion, EstadoNotificacion, Notificacion
from app.models.organizacion import Organizacion
from app.models.proceso_fuente import EstadoProcesoFuente, FuenteProceso, ProcesoFuente
from app.models.revision import ResultadoRevision, Revision
from app.models.usuario import Usuario
from app.services import alertas

AHORA = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


class Falso:
    def __init__(self, falla: bool = False):
        self.enviados: list[tuple[str, str, str]] = []
        self.falla = falla

    def enviar(self, destinatario, asunto, cuerpo):
        if self.falla:
            raise OSError("SMTP caído")
        self.enviados.append((destinatario, asunto, cuerpo))


def _org(db, slug="alfa"):
    org = Organizacion(nombre=slug, slug=slug)
    db.add(org)
    db.flush()
    return org


def _usuario(db, org, email="abogado@ejemplo.test", activo=True):
    u = Usuario(
        organizacion_id=org.id, email=email, nombre="Abogado", contrasena_hash="x", activo=activo
    )
    db.add(u)
    db.flush()
    return u


def _caso(db, org, responsable, resultado=ResultadoRevision.CON_NOVEDAD, dias=0, n=1):
    exp = Expediente(
        organizacion_id=org.id,
        identificador=f"{n:023d}",
        tipo_identificador=TipoIdentificador.RADICADO_UNIFICADO,
        seguimiento=Seguimiento.AUTOMATICO,
        tipo_proceso=TipoProceso.CIVIL,
        juzgado="Juzgado 5 Civil",
        responsable_usuario_id=responsable.id if responsable else None,
    )
    db.add(exp)
    db.flush()
    rev = Revision(
        organizacion_id=org.id,
        expediente_id=exp.id,
        fuente=FuenteProceso.RAMA_JUDICIAL,
        resultado=resultado,
        corrida_id=uuid.uuid4(),
        revisado_en=AHORA - timedelta(days=dias),
    )
    db.add(rev)
    db.flush()
    pf = ProcesoFuente(
        organizacion_id=org.id,
        expediente_id=exp.id,
        fuente=FuenteProceso.RAMA_JUDICIAL,
        id_externo=n,
        estado=EstadoProcesoFuente.ACTIVO,
    )
    db.add(pf)
    db.flush()
    db.add(
        Actuacion(
            organizacion_id=org.id,
            proceso_fuente_id=pf.id,
            revision_id=rev.id,
            id_externo=n,
            consecutivo=1,
            fecha_actuacion=AHORA,
            tipo="Auto",
            anotacion="ADMITE DEMANDA",
            con_documentos=False,
            crudo={},
        )
    )
    db.flush()
    return exp, rev


def _notificaciones(db):
    return db.scalars(select(Notificacion)).all()


def test_encola_solo_con_novedad_reciente_y_con_responsable_activo(db_session):
    org = _org(db_session)
    ana = _usuario(db_session, org)
    inactivo = _usuario(db_session, org, "baja@ejemplo.test", activo=False)
    _caso(db_session, org, ana, n=1)  # entra
    _caso(db_session, org, ana, ResultadoRevision.SIN_NOVEDAD, n=2)  # no es novedad
    _caso(db_session, org, ana, dias=10, n=3)  # histórico: no se reenvía
    _caso(db_session, org, None, n=4)  # sin responsable
    _caso(db_session, org, inactivo, n=5)  # responsable dado de baja

    assert alertas.encolar_novedades(db_session, ahora=AHORA) == 1
    assert len(_notificaciones(db_session)) == 1


def test_encolar_es_idempotente(db_session):
    org = _org(db_session)
    _caso(db_session, org, _usuario(db_session, org))

    assert alertas.encolar_novedades(db_session, ahora=AHORA) == 1
    assert alertas.encolar_novedades(db_session, ahora=AHORA) == 0


def test_la_base_impide_la_misma_notificacion_dos_veces(db_session):
    org = _org(db_session)
    ana = _usuario(db_session, org)
    _, rev = _caso(db_session, org, ana)
    campos = dict(
        organizacion_id=org.id,
        revision_id=rev.id,
        destinatario_usuario_id=ana.id,
        canal=CanalNotificacion.EMAIL,
        intentos=0,
    )
    db_session.add(Notificacion(**campos))
    db_session.flush()
    db_session.add(Notificacion(**campos))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_envia_con_el_contenido_de_la_actuacion(db_session):
    org = _org(db_session)
    _caso(db_session, org, _usuario(db_session, org))
    alertas.encolar_novedades(db_session, ahora=AHORA)
    proveedor = Falso()

    cuenta = alertas.enviar_pendientes(db_session, proveedor)

    assert cuenta == {"enviadas": 1, "reintentables": 0, "fallidas": 0, "descartadas": 0}
    destino, asunto, cuerpo = proveedor.enviados[0]
    assert destino == "abogado@ejemplo.test"
    assert asunto == f"Novedad en {1:023d}"
    assert "Juzgado 5 Civil" in cuerpo and "[admision]" in cuerpo
    assert "2026-11-30 07:00 (hora de Colombia)" in cuerpo
    assert "Verifique siempre en el portal" in cuerpo
    assert "Resumen preliminar: 1 actuación nueva: 1 admision." in cuerpo
    n = _notificaciones(db_session)[0]
    assert n.estado is EstadoNotificacion.ENVIADA and n.intentos == 1 and n.enviada_en


def test_un_fallo_reintenta_y_tras_tres_queda_fallida(db_session):
    org = _org(db_session)
    _caso(db_session, org, _usuario(db_session, org))
    alertas.encolar_novedades(db_session, ahora=AHORA)
    proveedor = Falso(falla=True)

    assert alertas.enviar_pendientes(db_session, proveedor)["reintentables"] == 1
    assert alertas.enviar_pendientes(db_session, proveedor)["reintentables"] == 1
    assert alertas.enviar_pendientes(db_session, proveedor)["fallidas"] == 1
    # Fallida: ya no se vuelve a intentar.
    assert alertas.enviar_pendientes(db_session, proveedor) == {
        "enviadas": 0,
        "reintentables": 0,
        "fallidas": 0,
        "descartadas": 0,
    }
    n = _notificaciones(db_session)[0]
    assert n.estado is EstadoNotificacion.FALLIDA and "SMTP caído" in n.error and n.intentos == 3


def test_destino_forzado_manda_todo_a_esa_direccion(db_session, monkeypatch):
    monkeypatch.setattr(settings, "alertas_destino_forzado", "martin@ejemplo.test")
    org = _org(db_session)
    _caso(db_session, org, _usuario(db_session, org))
    alertas.encolar_novedades(db_session, ahora=AHORA)
    proveedor = Falso()

    alertas.enviar_pendientes(db_session, proveedor)

    destino, asunto, _ = proveedor.enviados[0]
    assert destino == "martin@ejemplo.test"
    assert asunto.startswith("[PRUEBA para abogado@ejemplo.test]")


def test_job_apagado_por_defecto_no_hace_nada(db_session):
    org = _org(db_session)
    _caso(db_session, org, _usuario(db_session, org))
    proveedor = Falso()

    codigo = job.correr(session_factory=lambda: db_session, proveedor=proveedor)

    assert codigo == 0 and proveedor.enviados == []
    assert db_session.scalar(select(func.count()).select_from(Notificacion)) == 0


def test_job_encendido_encola_y_envia(db_session, monkeypatch):
    monkeypatch.setattr(settings, "alertas_activas", True)
    monkeypatch.setattr(settings, "alertas_ventana_dias", 36500)  # el AHORA fijo de la prueba es pasado
    org = _org(db_session)
    _caso(db_session, org, _usuario(db_session, org))
    proveedor = Falso()

    codigo = job.correr(session_factory=lambda: _SinCerrar(db_session), proveedor=proveedor)

    assert codigo == 0 and len(proveedor.enviados) == 1


def test_proveedor_smtp_sin_configurar_es_un_error_claro(monkeypatch):
    monkeypatch.setattr(settings, "alertas_proveedor", "smtp")
    monkeypatch.setattr(settings, "smtp_host", "")
    with pytest.raises(RuntimeError, match="SMTP_HOST"):
        alertas.proveedor_por_defecto()


class _SinCerrar:
    """El job usa `with session_factory() as db`; la sesión de la prueba no se
    debe cerrar al salir (la reutiliza el fixture)."""

    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *a):
        return False


def test_no_envia_a_quien_fue_desactivado_despues_de_encolar(db_session):
    org = _org(db_session)
    usuario = _usuario(db_session, org)
    _caso(db_session, org, usuario)
    alertas.encolar_novedades(db_session, ahora=AHORA)
    usuario.activo = False
    db_session.flush()
    proveedor = Falso()

    assert alertas.enviar_pendientes(db_session, proveedor)["descartadas"] == 1
    assert proveedor.enviados == []
    assert _notificaciones(db_session)[0].error == "destinatario desactivado"

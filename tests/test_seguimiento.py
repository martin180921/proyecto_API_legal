"""`GET /v1/expedientes/{id}/actuaciones|revisiones|historial`: camino feliz,
paginación, constancia de verificación y tenancy (404 de otra organización)."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.models.actuacion import Actuacion
from app.models.evento_auditoria import EventoAuditoria
from app.models.expediente import Expediente, Seguimiento, TipoIdentificador, TipoProceso
from app.models.proceso_fuente import EstadoProcesoFuente, FuenteProceso, ProcesoFuente
from app.models.revision import ResultadoRevision, Revision
from app.models.usuario import Usuario

BASE = datetime(2026, 10, 6, 11, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _registro_abierto(monkeypatch):
    monkeypatch.setattr(settings, "registro_abierto", True)


def _registrar_y_loguear(client, nombre="Bufete A", email="a@example.com"):
    contrasena = "clave-larga-1"
    registro = client.post(
        "/v1/auth/registro",
        json={"nombre_organizacion": nombre, "nombre": "Abogado", "email": email, "contrasena": contrasena},
    ).json()
    token = client.post(
        "/v1/auth/login",
        json={"organizacion": registro["organizacion_slug"], "email": email, "contrasena": contrasena},
    ).json()["access_token"]
    return registro, {"Authorization": f"Bearer {token}"}


def _org(db, registro):
    return db.get(Usuario, registro["usuario_id"]).organizacion_id


def _expediente(db, org_id, n=1):
    exp = Expediente(
        organizacion_id=org_id,
        identificador=f"{n:023d}",
        tipo_identificador=TipoIdentificador.RADICADO_UNIFICADO,
        seguimiento=Seguimiento.AUTOMATICO,
        tipo_proceso=TipoProceso.CIVIL,
    )
    db.add(exp)
    db.flush()
    return exp


def _revision(db, exp, resultado, minutos, detalle=None):
    rev = Revision(
        organizacion_id=exp.organizacion_id,
        expediente_id=exp.id,
        fuente=FuenteProceso.RAMA_JUDICIAL,
        resultado=resultado,
        corrida_id=uuid.uuid4(),
        detalle=detalle,
        revisado_en=BASE + timedelta(minutes=minutos),
    )
    db.add(rev)
    db.flush()
    return rev


def _proceso(db, exp, id_externo=1):
    p = ProcesoFuente(
        organizacion_id=exp.organizacion_id,
        expediente_id=exp.id,
        fuente=FuenteProceso.RAMA_JUDICIAL,
        id_externo=id_externo,
        estado=EstadoProcesoFuente.ACTIVO,
    )
    db.add(p)
    db.flush()
    return p


def _actuacion(db, proceso, revision, id_externo, dias, tipo="Auto", anotacion=None):
    a = Actuacion(
        organizacion_id=proceso.organizacion_id,
        proceso_fuente_id=proceso.id,
        revision_id=revision.id,
        id_externo=id_externo,
        consecutivo=id_externo,
        fecha_actuacion=BASE + timedelta(days=dias),
        tipo=tipo,
        anotacion=anotacion,
        con_documentos=False,
        crudo={"secreto_de_la_fuente": True},
    )
    db.add(a)
    db.flush()
    return a


def test_actuaciones_ordenadas_paginadas_y_sin_crudo(client, db_session):
    registro, cab = _registrar_y_loguear(client)
    exp = _expediente(db_session, _org(db_session, registro))
    rev = _revision(db_session, exp, ResultadoRevision.CON_NOVEDAD, 0)
    proc = _proceso(db_session, exp)
    for i in range(3):
        _actuacion(db_session, proc, rev, 100 + i, dias=i, tipo=f"Tipo {i}")

    r = client.get(f"/v1/expedientes/{exp.id}/actuaciones?limit=2", headers=cab)

    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["total"] == 3 and cuerpo["limit"] == 2
    assert [a["tipo"] for a in cuerpo["items"]] == ["Tipo 2", "Tipo 1"]  # la más reciente primero
    assert "crudo" not in cuerpo["items"][0]
    segunda = client.get(f"/v1/expedientes/{exp.id}/actuaciones?limit=2&offset=2", headers=cab)
    assert [a["tipo"] for a in segunda.json()["items"]] == ["Tipo 0"]


def test_revisiones_traen_constancia_de_verificacion_y_novedad(client, db_session):
    registro, cab = _registrar_y_loguear(client)
    exp = _expediente(db_session, _org(db_session, registro))
    _revision(db_session, exp, ResultadoRevision.CON_NOVEDAD, 0)
    sin = _revision(db_session, exp, ResultadoRevision.SIN_NOVEDAD, 10)
    _revision(db_session, exp, ResultadoRevision.NO_VERIFICADO, 20, detalle="HTTP 403")

    r = client.get(f"/v1/expedientes/{exp.id}/revisiones", headers=cab)

    cuerpo = r.json()
    assert cuerpo["total"] == 3
    assert [i["resultado"] for i in cuerpo["items"]] == ["no_verificado", "sin_novedad", "con_novedad"]
    assert cuerpo["items"][0]["detalle"] == "HTTP 403"
    # El `no_verificado` más nuevo NO cuenta como verificación.
    assert datetime.fromisoformat(cuerpo["ultima_verificacion_en"]) == sin.revisado_en
    assert datetime.fromisoformat(cuerpo["ultima_novedad_en"]) == BASE


def test_revisiones_sin_ninguna_verificacion(client, db_session):
    registro, cab = _registrar_y_loguear(client)
    exp = _expediente(db_session, _org(db_session, registro))
    _revision(db_session, exp, ResultadoRevision.NO_VERIFICADO, 0)

    cuerpo = client.get(f"/v1/expedientes/{exp.id}/revisiones", headers=cab).json()

    assert cuerpo["ultima_verificacion_en"] is None and cuerpo["ultima_novedad_en"] is None


def test_historial_mezcla_actuaciones_revisiones_y_auditoria(client, db_session):
    registro, cab = _registrar_y_loguear(client)
    org = _org(db_session, registro)
    exp = _expediente(db_session, org)
    rev = _revision(db_session, exp, ResultadoRevision.CON_NOVEDAD, 5)
    proc = _proceso(db_session, exp)
    _actuacion(db_session, proc, rev, 7, dias=1, tipo="Recepción memorial", anotacion="Control")
    db_session.add(
        EventoAuditoria(
            organizacion_id=org,
            accion="actualizar",
            entidad="expediente",
            entidad_id=exp.id,
            detalle={"campos": ["juzgado"], "dato": "no debe salir"},
        )
    )
    db_session.flush()

    r = client.get(f"/v1/expedientes/{exp.id}/historial", headers=cab)

    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["total"] == 3
    assert {e["clase"] for e in cuerpo["items"]} == {"actuacion", "revision", "auditoria"}
    actuacion = next(e for e in cuerpo["items"] if e["clase"] == "actuacion")
    assert actuacion["resumen"] == "Recepción memorial" and actuacion["detalle"] == "Control"
    revision = next(e for e in cuerpo["items"] if e["clase"] == "revision")
    assert revision["resumen"] == "con_novedad"
    auditoria = next(e for e in cuerpo["items"] if e["clase"] == "auditoria")
    assert auditoria["resumen"] == "actualizar" and auditoria["detalle"] is None
    assert "no debe salir" not in r.text
    fechas = [e["fecha"] for e in cuerpo["items"]]
    assert fechas == sorted(fechas, reverse=True)


@pytest.mark.parametrize("ruta", ["actuaciones", "revisiones", "historial"])
def test_expediente_de_otra_organizacion_es_404(client, db_session, ruta):
    registro_a, _ = _registrar_y_loguear(client, "Bufete A", "a@example.com")
    exp_a = _expediente(db_session, _org(db_session, registro_a))
    rev = _revision(db_session, exp_a, ResultadoRevision.CON_NOVEDAD, 0)
    _actuacion(db_session, _proceso(db_session, exp_a), rev, 1, dias=0)
    _, cab_b = _registrar_y_loguear(client, "Bufete B", "b@example.com")

    r = client.get(f"/v1/expedientes/{exp_a.id}/{ruta}", headers=cab_b)

    assert r.status_code == 404
    assert r.json()["codigo"] == "no_encontrado"


@pytest.mark.parametrize("ruta", ["actuaciones", "revisiones", "historial"])
def test_sin_token_es_401_y_limit_invalido_422(client, db_session, ruta):
    registro, cab = _registrar_y_loguear(client)
    exp = _expediente(db_session, _org(db_session, registro))

    # El login deja la cookie de sesión en el cliente; «sin token» es sin ella.
    client.cookies.clear()
    assert client.get(f"/v1/expedientes/{exp.id}/{ruta}").status_code == 401
    assert client.get(f"/v1/expedientes/{exp.id}/{ruta}?limit=0", headers=cab).status_code == 422

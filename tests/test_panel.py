"""`GET /v1/panel` y el estado de revisión por expediente (`ultima_revision`,
`grupo`). Datos ficticios."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.models.actuacion import Actuacion
from app.models.expediente import Expediente, Seguimiento, TipoIdentificador, TipoProceso
from app.models.proceso_fuente import EstadoProcesoFuente, FuenteProceso, ProcesoFuente
from app.models.revision import ResultadoRevision, Revision
from app.models.usuario import Usuario

AHORA = datetime.now(timezone.utc)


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


def _exp(db, org, n, *, tipo=TipoProceso.CIVIL, ident=TipoIdentificador.RADICADO_UNIFICADO,
         seg=Seguimiento.AUTOMATICO, activo=True):
    e = Expediente(
        organizacion_id=org,
        identificador=f"{n:023d}" if ident == TipoIdentificador.RADICADO_UNIFICADO else f"EXP-{n}",
        tipo_identificador=ident,
        seguimiento=seg,
        tipo_proceso=tipo,
        juzgado="Juzgado 1 Civil de Prueba",
        activo=activo,
    )
    db.add(e)
    db.flush()
    return e


def _rev(db, e, resultado, corrida, antes, detalle=None):
    r = Revision(
        organizacion_id=e.organizacion_id,
        expediente_id=e.id,
        fuente=FuenteProceso.RAMA_JUDICIAL,
        resultado=resultado,
        corrida_id=corrida,
        detalle=detalle,
        revisado_en=AHORA - antes,
    )
    db.add(r)
    db.flush()
    return r


def _actuacion(db, e, rev, tipo, anot=None, n=1, antes=timedelta(hours=1)):
    pf = db.query(ProcesoFuente).filter_by(expediente_id=e.id).first()
    if pf is None:
        pf = ProcesoFuente(
            organizacion_id=e.organizacion_id,
            expediente_id=e.id,
            fuente=FuenteProceso.RAMA_JUDICIAL,
            id_externo=1000 + n,
            es_privado=False,
            estado=EstadoProcesoFuente.ACTIVO,
        )
        db.add(pf)
        db.flush()
    a = Actuacion(
        organizacion_id=e.organizacion_id,
        proceso_fuente_id=pf.id,
        revision_id=rev.id,
        id_externo=5000 + n + int(uuid.uuid4().int % 100000),
        consecutivo=n,
        fecha_actuacion=AHORA - antes,
        tipo=tipo,
        anotacion=anot,
        crudo={},
    )
    db.add(a)
    db.flush()
    return a


def test_panel_vacio_sin_corridas(client):
    _, h = _registrar_y_loguear(client)
    r = client.get("/v1/panel", headers=h)
    assert r.status_code == 200
    j = r.json()
    assert j["ultima_corrida"] is None and j["vencida"] is True
    assert j["novedades"] == [] and j["atencion"] == []
    assert j["total_activos"] == 0


def test_panel_novedades_atencion_y_constancia(client, db_session):
    registro, h = _registrar_y_loguear(client)
    org = _org(db_session, registro)
    corrida = uuid.uuid4()
    e1, e2, e3, e4, e5 = (_exp(db_session, org, n) for n in range(1, 6))
    contra = _exp(db_session, org, 9, ident=TipoIdentificador.EXPEDIENTE_CONTRALORIA, seg=Seguimiento.MANUAL)
    archivado = _exp(db_session, org, 10, activo=False)

    r1 = _rev(db_session, e1, ResultadoRevision.CON_NOVEDAD, corrida, timedelta(minutes=30))
    _actuacion(db_session, e1, r1, "Fijación estado", "Notifica por estado", n=1)
    r2 = _rev(db_session, e2, ResultadoRevision.CON_NOVEDAD, corrida, timedelta(minutes=29))
    _actuacion(db_session, e2, r2, "Audiencia", "Fija audiencia inicial", n=2)
    _rev(db_session, e3, ResultadoRevision.SIN_NOVEDAD, corrida, timedelta(minutes=28))
    _rev(db_session, e4, ResultadoRevision.NO_VERIFICADO, corrida, timedelta(minutes=27), "circuito abierto")
    _rev(db_session, e5, ResultadoRevision.NO_ENCONTRADO, corrida, timedelta(minutes=26))
    # Archivado con novedad: no cuenta.
    ra = _rev(db_session, archivado, ResultadoRevision.CON_NOVEDAD, corrida, timedelta(minutes=25))
    _actuacion(db_session, archivado, ra, "Auto", n=3)
    # Novedad fuera de la ventana de 7 días.
    viejo = _exp(db_session, org, 11)
    _rev(db_session, viejo, ResultadoRevision.CON_NOVEDAD, uuid.uuid4(), timedelta(days=20))

    j = client.get("/v1/panel?dias=7", headers=h).json()

    assert j["total_activos"] == 7  # e1..e5, contraloría, viejo
    assert j["manuales"] == 1
    assert j["sin_primera_revision"] == 0
    assert j["conteo"]["sin_novedad"] == 1 and j["conteo"]["con_novedad"] == 3
    assert j["ultima_corrida"]["total"] == 6
    assert j["novedades_total"] == 2
    # La audiencia pide atención y va primero.
    assert [n["identificador"] for n in j["novedades"]] == [e2.identificador, e1.identificador]
    assert j["novedades"][0]["requiere_atencion"] is True
    assert j["novedades"][0]["actuaciones"][0]["categoria"] == "audiencia"
    assert j["novedades"][1]["requiere_atencion"] is False
    assert j["atencion_total"] == 2
    assert {a["resultado"] for a in j["atencion"]} == {"no_verificado", "no_encontrado"}
    assert any(a["detalle"] == "circuito abierto" for a in j["atencion"])


def test_panel_dias_amplia_la_ventana_y_valida(client, db_session):
    registro, h = _registrar_y_loguear(client)
    org = _org(db_session, registro)
    e = _exp(db_session, org, 1)
    r = _rev(db_session, e, ResultadoRevision.CON_NOVEDAD, uuid.uuid4(), timedelta(days=20))
    _actuacion(db_session, e, r, "Sentencia", n=1, antes=timedelta(days=20))

    assert client.get("/v1/panel?dias=7", headers=h).json()["novedades_total"] == 0
    assert client.get("/v1/panel?dias=30", headers=h).json()["novedades_total"] == 1
    assert client.get("/v1/panel?dias=0", headers=h).status_code == 422
    assert client.get("/v1/panel?dias=999", headers=h).status_code == 422


def test_panel_exige_sesion_y_aisla_organizaciones(client, db_session):
    assert client.get("/v1/panel").status_code == 401
    registro_a, _ = _registrar_y_loguear(client)
    _, hb = _registrar_y_loguear(client, "Bufete B", "b@example.com")
    e = _exp(db_session, _org(db_session, registro_a), 1)
    r = _rev(db_session, e, ResultadoRevision.CON_NOVEDAD, uuid.uuid4(), timedelta(hours=1))
    _actuacion(db_session, e, r, "Auto")

    j = client.get("/v1/panel", headers=hb).json()
    assert j["novedades"] == [] and j["total_activos"] == 0 and j["ultima_corrida"] is None


def test_lista_trae_grupo_y_ultima_revision_y_filtra_por_grupo(client, db_session):
    registro, h = _registrar_y_loguear(client)
    org = _org(db_session, registro)
    civil = _exp(db_session, org, 1)
    adm = _exp(db_session, org, 2, tipo=TipoProceso.ADMINISTRATIVO)
    contra = _exp(
        db_session, org, 3, tipo=TipoProceso.ADMINISTRATIVO,
        ident=TipoIdentificador.EXPEDIENTE_CONTRALORIA, seg=Seguimiento.MANUAL,
    )
    r = _rev(db_session, civil, ResultadoRevision.CON_NOVEDAD, uuid.uuid4(), timedelta(hours=2))
    _actuacion(db_session, civil, r, "Auto admite demanda", n=1)
    _rev(db_session, civil, ResultadoRevision.SIN_NOVEDAD, uuid.uuid4(), timedelta(hours=1))

    todos = client.get("/v1/expedientes", headers=h).json()["items"]
    por_id = {e["id"]: e for e in todos}
    assert por_id[str(civil.id)]["grupo"] == "civil"
    assert por_id[str(adm.id)]["grupo"] == "administrativo"
    assert por_id[str(contra.id)]["grupo"] == "contraloria"
    ur = por_id[str(civil.id)]["ultima_revision"]
    assert ur["resultado"] == "sin_novedad"
    assert ur["ultima_novedad_en"] is not None and ur["ultima_verificacion_en"] is not None
    assert ur["ultima_actuacion_tipo"] == "Auto admite demanda"
    assert por_id[str(adm.id)]["ultima_revision"] is None

    for grupo, esperado in (("civil", civil), ("administrativo", adm), ("contraloria", contra)):
        items = client.get(f"/v1/expedientes?grupo={grupo}", headers=h).json()["items"]
        assert [i["id"] for i in items] == [str(esperado.id)]
    assert client.get("/v1/expedientes?grupo=inexistente", headers=h).status_code == 422

    detalle = client.get(f"/v1/expedientes/{civil.id}", headers=h).json()
    assert detalle["grupo"] == "civil" and detalle["ultima_revision"]["resultado"] == "sin_novedad"


def test_actuaciones_traen_categoria_y_requiere_atencion(client, db_session):
    registro, h = _registrar_y_loguear(client)
    org = _org(db_session, registro)
    e = _exp(db_session, org, 1)
    r = _rev(db_session, e, ResultadoRevision.CON_NOVEDAD, uuid.uuid4(), timedelta(hours=1))
    _actuacion(db_session, e, r, "Audiencia", n=1)
    _actuacion(db_session, e, r, "Fijación estado", n=2, antes=timedelta(hours=5))

    items = client.get(f"/v1/expedientes/{e.id}/actuaciones", headers=h).json()["items"]
    assert [(i["categoria"], i["requiere_atencion"]) for i in items] == [
        ("audiencia", True),
        ("estado", False),
    ]

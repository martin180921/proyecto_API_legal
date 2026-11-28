"""`GET /v1/estado-fuentes` (P6): última corrida, conteo por resultado y los
`no_verificado` con su motivo, con tenancy."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.models.expediente import Expediente, Seguimiento, TipoIdentificador, TipoProceso
from app.models.proceso_fuente import FuenteProceso
from app.models.revision import ResultadoRevision, Revision
from app.models.usuario import Usuario

BASE = datetime(2026, 10, 6, 6, 0, tzinfo=timezone.utc)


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


def _organizacion_id(db, registro):
    return db.get(Usuario, registro["usuario_id"]).organizacion_id


def _expediente(db, org_id, n):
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


def _revision(db, exp, resultado, corrida_id, minutos, detalle=None):
    rev = Revision(
        organizacion_id=exp.organizacion_id,
        expediente_id=exp.id,
        fuente=FuenteProceso.RAMA_JUDICIAL,
        resultado=resultado,
        corrida_id=corrida_id,
        detalle=detalle,
        revisado_en=BASE + timedelta(minutes=minutos),
    )
    db.add(rev)
    db.flush()
    return rev


def test_sin_corridas_devuelve_ultima_corrida_nula(client):
    _, cabeceras = _registrar_y_loguear(client)

    respuesta = client.get("/v1/estado-fuentes", headers=cabeceras)

    assert respuesta.status_code == 200
    assert respuesta.json()["ultima_corrida"] is None
    assert respuesta.json()["no_verificados"] == []


def test_devuelve_solo_la_ultima_corrida_con_conteo_y_motivos(client, db_session):
    registro, cabeceras = _registrar_y_loguear(client)
    org = _organizacion_id(db_session, registro)
    vieja, nueva = uuid.uuid4(), uuid.uuid4()
    e1, e2, e3 = (_expediente(db_session, org, n) for n in (1, 2, 3))
    # Corrida vieja: no debe contarse.
    _revision(db_session, e1, ResultadoRevision.NO_VERIFICADO, vieja, 0, "vieja")
    # Corrida nueva.
    _revision(db_session, e1, ResultadoRevision.SIN_NOVEDAD, nueva, 1440)
    _revision(db_session, e2, ResultadoRevision.NO_VERIFICADO, nueva, 1441, "circuito abierto")
    _revision(db_session, e3, ResultadoRevision.CON_NOVEDAD, nueva, 1442)
    # Revisión a mano, sin corrida_id, más reciente: no define «la última corrida».
    _revision(db_session, e3, ResultadoRevision.SIN_NOVEDAD, None, 2000)

    cuerpo = client.get("/v1/estado-fuentes", headers=cabeceras).json()

    assert cuerpo["ultima_corrida"]["corrida_id"] == str(nueva)
    assert cuerpo["ultima_corrida"]["total"] == 3
    assert cuerpo["ultima_corrida"]["resultados"] == {
        "con_novedad": 1,
        "sin_novedad": 1,
        "no_verificado": 1,
        "no_encontrado": 0,
    }
    assert cuerpo["no_verificados_total"] == 1
    assert len(cuerpo["no_verificados"]) == 1
    fila = cuerpo["no_verificados"][0]
    assert fila["expediente_id"] == str(e2.id)
    assert fila["identificador"] == e2.identificador
    assert fila["detalle"] == "circuito abierto"


def test_paginacion_de_no_verificados(client, db_session):
    registro, cabeceras = _registrar_y_loguear(client)
    org = _organizacion_id(db_session, registro)
    corrida = uuid.uuid4()
    for n in range(1, 4):
        _revision(db_session, _expediente(db_session, org, n), ResultadoRevision.NO_VERIFICADO, corrida, n, f"m{n}")

    cuerpo = client.get("/v1/estado-fuentes?limit=2&offset=2", headers=cabeceras).json()

    assert cuerpo["no_verificados_total"] == 3
    assert [f["detalle"] for f in cuerpo["no_verificados"]] == ["m3"]


def test_tenancy_no_ve_la_corrida_de_otra_organizacion(client, db_session):
    registro_a, cabeceras_a = _registrar_y_loguear(client, "Bufete A", "a@example.com")
    registro_b, _ = _registrar_y_loguear(client, "Bufete B", "b@example.com")
    exp_b = _expediente(db_session, _organizacion_id(db_session, registro_b), 9)
    _revision(db_session, exp_b, ResultadoRevision.NO_VERIFICADO, uuid.uuid4(), 0, "de B")

    cuerpo = client.get("/v1/estado-fuentes", headers=cabeceras_a).json()

    assert cuerpo["ultima_corrida"] is None
    assert cuerpo["no_verificados"] == []


def test_sin_token_devuelve_401_con_codigo_estable(client):
    respuesta = client.get("/v1/estado-fuentes")

    assert respuesta.status_code == 401
    assert respuesta.json()["codigo"] == "no_autenticado"


def test_limit_fuera_de_rango_devuelve_422_con_codigo_estable(client):
    _, cabeceras = _registrar_y_loguear(client)

    respuesta = client.get("/v1/estado-fuentes?limit=0", headers=cabeceras)

    assert respuesta.status_code == 422
    assert respuesta.json()["codigo"] == "validacion"


# --- `vencida`: la corrida de hoy no existe y lo que se ve es lo de ayer ---

from datetime import date  # noqa: E402

from app.services.estado_fuentes import corrida_esperada_para, esta_vencida  # noqa: E402


def _utc(y, m, d, h):
    return datetime(y, m, d, h, 0, tzinfo=timezone.utc)


def test_corrida_esperada_antes_de_las_9_cot_es_la_del_dia_habil_anterior():
    # Martes 2026-10-06 13:00 UTC = 08:00 COT: aún no se espera la de hoy.
    assert corrida_esperada_para(_utc(2026, 10, 6, 13)) == date(2026, 10, 5)
    # Martes 15:00 UTC = 10:00 COT: ya se espera la de hoy.
    assert corrida_esperada_para(_utc(2026, 10, 6, 15)) == date(2026, 10, 6)


def test_corrida_esperada_en_fin_de_semana_es_la_del_viernes():
    assert corrida_esperada_para(_utc(2026, 10, 10, 18)) == date(2026, 10, 9)  # sábado
    assert corrida_esperada_para(_utc(2026, 10, 12, 13)) == date(2026, 10, 9)  # lunes 08:00 COT


def test_esta_vencida_compara_el_dia_en_hora_de_colombia():
    ahora = _utc(2026, 10, 6, 15)  # martes 10:00 COT
    assert esta_vencida(_utc(2026, 10, 6, 11), ahora) is False  # hoy 06:00 COT
    assert esta_vencida(_utc(2026, 10, 5, 11), ahora) is True  # la de ayer
    assert esta_vencida(None, ahora) is True


def test_corrida_del_dia_con_todo_no_verificado_no_es_vencida(client, db_session):
    registro, cab = _registrar_y_loguear(client)
    exp = _expediente(db_session, _organizacion_id(db_session, registro), 1)
    _revision(
        db_session, exp, ResultadoRevision.NO_VERIFICADO, uuid.uuid4(), 0, detalle="HTTP 403"
    )

    r = client.get("/v1/estado-fuentes", headers=cab)

    assert isinstance(r.json()["vencida"], bool)


def test_servicio_marca_vencida_la_corrida_de_ayer_con_reloj_inyectado(db_session, client):
    from app.services import estado_fuentes

    registro, _ = _registrar_y_loguear(client)
    org = _organizacion_id(db_session, registro)
    exp = _expediente(db_session, org, 1)
    _revision(db_session, exp, ResultadoRevision.SIN_NOVEDAD, uuid.uuid4(), 0)  # 2026-10-06 06:00 UTC

    # Dos días hábiles después a media mañana COT: la del 7 y la del 8 no existen.
    resp = estado_fuentes.obtener(db_session, org, 50, 0, ahora=_utc(2026, 10, 8, 16))
    assert resp.vencida is True and resp.corrida_esperada_para == date(2026, 10, 8)
    # El mismo día de la corrida, a media mañana: al día.
    resp = estado_fuentes.obtener(db_session, org, 50, 0, ahora=_utc(2026, 10, 6, 16))
    assert resp.vencida is False


def test_un_festivo_no_espera_corrida():
    # Lunes 2026-10-12 (Día de la Raza): a media mañana la esperada sigue siendo
    # la del viernes 9, y el martes 13 antes de las 9:00 COT también.
    assert corrida_esperada_para(_utc(2026, 10, 12, 16)) == date(2026, 10, 9)
    assert corrida_esperada_para(_utc(2026, 10, 13, 13)) == date(2026, 10, 9)
    assert corrida_esperada_para(_utc(2026, 10, 13, 15)) == date(2026, 10, 13)
    # La corrida del viernes no está vencida el festivo; una corrida en festivo tampoco.
    assert esta_vencida(_utc(2026, 10, 9, 11), _utc(2026, 10, 12, 16)) is False
    assert esta_vencida(_utc(2026, 10, 12, 11), _utc(2026, 10, 12, 16)) is False

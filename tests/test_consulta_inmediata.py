"""`POST /v1/expedientes/{id}/consultar`: el radicado que se carga se ve ya."""
import pytest

from app.api.v1.expedientes import fuente_de_consulta
from app.connectors.base import FuenteNoDisponible
from app.core.config import settings
from app.main import app
from app.services import revisor
from tests.test_panel import _registrar_y_loguear
from tests.test_revisor import RADICADO, FuenteFalsa, _act, _con, _encontrado


@pytest.fixture()
def fuente(monkeypatch):
    monkeypatch.setattr(settings, "registro_abierto", True)
    f = FuenteFalsa()
    app.dependency_overrides[fuente_de_consulta] = lambda: f
    yield f
    app.dependency_overrides.pop(fuente_de_consulta, None)


def _crear(client, h, **extra):
    datos = {
        "identificador": RADICADO,
        "tipo_identificador": "radicado_unificado",
        "seguimiento": "automatico",
        "tipo_proceso": "civil",
        **extra,
    }
    r = client.post("/v1/expedientes", json=datos, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _consultar(client, h, exp):
    return client.post(f"/v1/expedientes/{exp}/consultar", headers=h)


def test_trae_actuaciones_despacho_y_partes_como_linea_base(client, fuente):
    h = _registrar_y_loguear(client)[1]
    encontrado = _encontrado(100)
    object.__setattr__(encontrado, "despacho", "JUZGADO 1 CIVIL")
    encontrado.crudo["sujetosProcesales"] = "Demandante: A | Demandado: B"
    fuente.encontrados[RADICADO] = [encontrado]
    fuente.respuestas[100] = _con([_act(2, 2), _act(1, 1)])
    exp = _crear(client, h)

    r = _consultar(client, h, exp)

    assert r.status_code == 200, r.text
    assert r.json()["resultado"] == "sin_novedad" and r.json()["actuaciones_total"] == 2
    e = client.get(f"/v1/expedientes/{exp}", headers=h).json()
    assert e["despacho"] == "JUZGADO 1 CIVIL"
    assert e["partes"] == "Demandante: A\nDemandado: B"
    assert e["ultima_revision"]["resultado"] == "sin_novedad"
    # No pasa por «última corrida»
    assert client.get("/v1/estado-fuentes", headers=h).json()["ultima_corrida"] is None


def test_no_pisa_los_datos_escritos_a_mano(client, fuente):
    h = _registrar_y_loguear(client)[1]
    fuente.encontrados[RADICADO] = [_encontrado(100)]
    fuente.respuestas[100] = _con([_act(1, 1)])
    exp = _crear(client, h, despacho="Mío", partes="Mis partes")
    _consultar(client, h, exp)
    e = client.get(f"/v1/expedientes/{exp}", headers=h).json()
    assert (e["despacho"], e["partes"]) == ("Mío", "Mis partes")


def test_radicado_inexistente_lo_dice(client, fuente):
    h = _registrar_y_loguear(client)[1]
    r = _consultar(client, h, _crear(client, h))
    assert r.json()["resultado"] == "no_encontrado"
    assert "no tiene ningún proceso" in r.json()["mensaje"]


def test_fuente_caida_no_dice_sin_novedad(client, fuente):
    h = _registrar_y_loguear(client)[1]
    fuente.encontrados[RADICADO] = FuenteNoDisponible("x")
    r = _consultar(client, h, _crear(client, h))
    assert r.json()["resultado"] == "no_verificado"
    assert "no respondió" in r.json()["mensaje"]


def test_manual_o_archivado_no_se_consulta(client, fuente):
    h = _registrar_y_loguear(client)[1]
    manual = _crear(client, h, seguimiento="manual")
    assert _consultar(client, h, manual).status_code == 409
    assert fuente.llamadas_resolver == []


def test_no_se_repite_en_seguida(client, fuente):
    h = _registrar_y_loguear(client)[1]
    exp = _crear(client, h)
    assert _consultar(client, h, exp).status_code == 200
    assert _consultar(client, h, exp).status_code == 200
    assert _consultar(client, h, exp).status_code == 429


def test_con_la_revision_diaria_en_curso_espera(client, fuente, engine):
    h = _registrar_y_loguear(client)[1]
    exp = _crear(client, h)
    with revisor.lock_de_corrida(engine):
        r = _consultar(client, h, exp)
    assert r.status_code == 409 and fuente.llamadas_resolver == []


def test_otra_organizacion_no_puede(client, fuente):
    exp = _crear(client, _registrar_y_loguear(client)[1])
    otra = _registrar_y_loguear(client, nombre="Otra", email="b@example.com")[1]
    client.cookies.clear()
    assert _consultar(client, otra, exp).status_code == 404


def test_sin_sesion_401(client, fuente):
    assert client.post("/v1/expedientes/00000000-0000-0000-0000-000000000000/consultar").status_code == 401

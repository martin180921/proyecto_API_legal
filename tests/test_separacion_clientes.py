"""Separación entre clientes: nada de la organización A se ve ni se cambia desde
la B, **en todas las rutas**.

No es otra prueba por endpoint: recorre las rutas registradas en la aplicación.
Una ruta nueva bajo `/v1` hace fallar `test_toda_ruta_esta_clasificada` hasta
que alguien diga aquí cómo se comprueba. Datos ficticios.
"""
import re
import uuid
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import ForeignKeyConstraint, select

from app.api.v1.expedientes import fuente_de_consulta
from app.core.config import settings
from app.core.db import Base
from app.core.security import crear_token_sesion
from app.main import app
from app.models.expediente import Expediente
from app.models.parte import OrigenParte, Parte
from app.models.revision import ResultadoRevision
from app.models.usuario import Usuario
from tests.test_panel import _actuacion, _exp, _org, _registrar_y_loguear, _rev
from tests.test_revisor import FuenteFalsa

# Marca que llevan los textos de la organización A: no puede salir en ninguna
# respuesta a la B, aunque el id no viaje.
MARCA = "SECRETO-DE-A"

# Sin sesión, a propósito. No reciben ids ni devuelven datos de casos.
PUBLICAS = {
    ("GET", "/v1/health"),
    ("GET", "/v1/health/ready"),
    ("GET", "/v1/auth/config"),
    ("POST", "/v1/auth/registro"),
    ("POST", "/v1/auth/login"),
    ("POST", "/v1/auth/logout"),
    ("POST", "/v1/auth/olvide"),
    ("POST", "/v1/auth/restablecer"),
    ("POST", "/v1/auth/invitacion"),
    ("POST", "/v1/auth/aceptar-invitacion"),
}

# Reciben un id en la ruta: con uno de A, B recibe 404. El valor es el cuerpo.
CON_ID = {
    ("GET", "/v1/expedientes/{expediente_id}"): None,
    ("PATCH", "/v1/expedientes/{expediente_id}"): {"juzgado": "Cambiado por B"},
    ("POST", "/v1/expedientes/{expediente_id}/archivar"): None,
    ("POST", "/v1/expedientes/{expediente_id}/consultar"): None,
    ("GET", "/v1/expedientes/{expediente_id}/actuaciones"): None,
    ("GET", "/v1/expedientes/{expediente_id}/revisiones"): None,
    ("GET", "/v1/expedientes/{expediente_id}/historial"): None,
    ("PATCH", "/v1/usuarios/{usuario_id}"): {"activo": False, "rol": "miembro"},
}

# Listados y resúmenes: responden 200 a B sin nada de A.
LECTURAS = {
    ("GET", "/v1/expedientes"),
    ("GET", "/v1/usuarios"),
    ("GET", "/v1/panel"),
    ("GET", "/v1/estado-fuentes"),
    ("GET", "/v1/auth/yo"),
}

# Escriben solo en la organización del actor; cada una con su prueba propia.
ESCRITURAS = {
    ("POST", "/v1/expedientes"),  # test_expedientes: responsable de otra organización
    ("POST", "/v1/usuarios/invitaciones"),  # abajo
    ("POST", "/v1/expedientes/importacion"),  # test_importacion
    ("POST", "/v1/expedientes/importacion/lista"),  # test_importacion
    ("POST", "/v1/expedientes/importacion/excel"),  # test_importacion
    ("POST", "/v1/auth/cambiar-contrasena"),  # solo la propia; no recibe id
}


def _rutas() -> set[tuple[str, str]]:
    """Del contrato OpenAPI, y comprobando que no haya rutas ocultas en /v1."""
    documentadas = {
        (metodo.upper(), ruta)
        for ruta, metodos in app.openapi()["paths"].items()
        for metodo in metodos
    }
    ocultas = [
        r.path
        for r in app.routes
        if isinstance(r, APIRoute) and r.path.startswith("/v1") and not r.include_in_schema
    ]
    assert ocultas == []
    return {(m, r) for m, r in documentadas if r.startswith("/v1")}


@pytest.fixture()
def dos_organizaciones(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "registro_abierto", True)
    reg_a, cab_a = _registrar_y_loguear(client, nombre=f"Firma {MARCA}", email="a@example.com")
    reg_b, cab_b = _registrar_y_loguear(client, nombre="Firma B", email="b@example.com")
    # Sin la cookie del último login: cada petición vale lo que diga su cabecera.
    client.cookies.clear()

    e = _exp(db_session, _org(db_session, reg_a), 1)
    e.juzgado = e.despacho = e.partes = e.ultima_actuacion_al_importar = MARCA
    db_session.add(
        Parte(organizacion_id=e.organizacion_id, expediente_id=e.id, tipo="Demandante",
              nombre=MARCA, origen=OrigenParte.IMPORTACION)
    )
    corrida = uuid.uuid4()
    hora = timedelta(0)
    novedad = _rev(db_session, e, ResultadoRevision.CON_NOVEDAD, corrida, hora, detalle=MARCA)
    _rev(db_session, e, ResultadoRevision.NO_VERIFICADO, corrida, hora, detalle=MARCA)
    _actuacion(db_session, e, novedad, "Auto", anot=MARCA)
    # commit y no flush: un `rollback` dentro de un endpoint se llevaría estas filas.
    db_session.commit()
    return {"a": reg_a, "cab_a": cab_a, "b": reg_b, "cab_b": cab_b, "exp": str(e.id)}


@pytest.fixture()
def fuente():
    f = FuenteFalsa()
    app.dependency_overrides[fuente_de_consulta] = lambda: f
    yield f
    app.dependency_overrides.pop(fuente_de_consulta, None)


def _estado_de(db, organizacion_id) -> dict[str, list]:
    """Foto de todas las filas de una organización, en todas las tablas."""
    db.expire_all()
    return {
        t.name: sorted(
            (tuple(map(str, f)) for f in db.execute(
                select(t).where(t.c.organizacion_id == organizacion_id)
            )),
        )
        for t in Base.metadata.sorted_tables
        if "organizacion_id" in t.c
    }


def _pedir(client, metodo, ruta, cuerpo, cabeceras):
    return client.request(metodo, ruta, json=cuerpo, headers=cabeceras)


def test_toda_ruta_esta_clasificada():
    clasificadas = PUBLICAS | set(CON_ID) | LECTURAS | ESCRITURAS
    assert _rutas() - clasificadas == set(), "ruta nueva sin prueba de separación entre clientes"
    assert clasificadas - _rutas() == set(), "clasificada aquí pero ya no existe"
    con_parametro = {r for r in _rutas() if "{" in r[1]}
    assert con_parametro == set(CON_ID)


def test_sin_sesion_toda_ruta_privada_da_401(client):
    for metodo, ruta in sorted(_rutas() - PUBLICAS):
        url = re.sub(r"\{\w+\}", str(uuid.uuid4()), ruta)
        assert _pedir(client, metodo, url, {}, {}).status_code == 401, (metodo, ruta)


def test_con_un_id_ajeno_404_y_nada_cambia(client, db_session, dos_organizaciones, fuente):
    d = dos_organizaciones
    org_a = _org(db_session, d["a"])
    antes = _estado_de(db_session, org_a)
    for (metodo, ruta), cuerpo in CON_ID.items():
        url = ruta.replace("{expediente_id}", d["exp"]).replace("{usuario_id}", d["a"]["usuario_id"])
        r = _pedir(client, metodo, url, cuerpo, d["cab_b"])
        assert r.status_code == 404, (metodo, ruta, r.text)
        assert MARCA not in r.text
        # El mismo 404 que un id inventado: no se puede averiguar si existe.
        inventada = _pedir(client, metodo, re.sub(r"\{\w+\}", str(uuid.uuid4()), ruta), cuerpo, d["cab_b"])
        assert inventada.status_code == 404
        assert inventada.json()["mensaje"] == r.json()["mensaje"]
    assert _estado_de(db_session, org_a) == antes
    assert fuente.llamadas_resolver == []


def test_los_listados_no_traen_nada_ajeno(client, db_session, dos_organizaciones):
    d = dos_organizaciones
    ajenos = [MARCA, d["exp"], d["a"]["usuario_id"], d["a"]["organizacion_id"], "a@example.com"]
    urls = [ruta for _, ruta in LECTURAS] + [
        f"/v1/expedientes?q={MARCA}",
        f"/v1/expedientes?responsable_id={d['a']['usuario_id']}",
        "/v1/panel?dias=60",
    ]
    for url in urls:
        r = client.get(url, headers=d["cab_b"])
        assert r.status_code == 200, url
        assert [x for x in ajenos if x in r.text] == [], url
    # Contraprueba: con la sesión de A esos datos sí salen; si no, lo de arriba
    # pasaría en verde sin comprobar nada.
    for url in ("/v1/expedientes", "/v1/panel", "/v1/estado-fuentes"):
        assert d["exp"] in client.get(url, headers=d["cab_a"]).text, url


def test_token_con_la_organizacion_de_otro_no_sirve(client, dos_organizaciones):
    """Aunque la firma sea válida, usuario y organización tienen que casar."""
    d = dos_organizaciones
    cruzado = crear_token_sesion(
        uuid.UUID(d["b"]["usuario_id"]), uuid.UUID(d["a"]["organizacion_id"])
    )
    cab = {"Authorization": f"Bearer {cruzado}"}
    for metodo, ruta in sorted(_rutas() - PUBLICAS):
        url = ruta.replace("{expediente_id}", d["exp"]).replace("{usuario_id}", d["a"]["usuario_id"])
        assert _pedir(client, metodo, url, CON_ID.get((metodo, ruta)) or {}, cab).status_code in (401, 422)
    assert client.get("/v1/expedientes", headers=cab).status_code == 401


def test_la_invitacion_entra_a_la_organizacion_de_quien_invita(client, db_session, dos_organizaciones):
    """También si el correo ya tiene cuenta en otra: son cuentas distintas."""
    d = dos_organizaciones
    r = client.post("/v1/usuarios/invitaciones", json={"email": "a@example.com"}, headers=d["cab_b"])
    assert r.status_code == 201  # no revela que ese correo existe en A
    token = r.json()["enlace"].rsplit("/", 1)[-1]
    client.post("/v1/auth/aceptar-invitacion",
                json={"token": token, "nombre": "Otra", "contrasena": "clave-distinta-9"})
    cuentas = db_session.query(Usuario).filter_by(email="a@example.com").all()
    assert {str(u.organizacion_id) for u in cuentas} == {
        d["a"]["organizacion_id"], d["b"]["organizacion_id"]
    }
    assert client.get("/v1/expedientes").json()["total"] == 0  # la cookie es de la cuenta en B


def test_el_mismo_radicado_en_dos_clientes_son_dos_expedientes(client, db_session, dos_organizaciones):
    d = dos_organizaciones
    radicado = db_session.get(Expediente, uuid.UUID(d["exp"])).identificador
    r = client.post(
        "/v1/expedientes",
        json={"identificador": radicado, "tipo_identificador": "radicado_unificado",
              "seguimiento": "automatico", "tipo_proceso": "civil"},
        headers=d["cab_b"],
    )
    assert r.status_code == 201 and r.json()["id"] != d["exp"]
    assert MARCA not in r.text


def test_las_claves_foraneas_entre_tablas_de_negocio_llevan_la_organizacion():
    """La base misma impide colgar una fila de A de otra de B. Una tabla nueva
    con FK simple falla aquí."""
    simples = {
        (t.name, fk.column_keys[0])
        for t in Base.metadata.sorted_tables
        for fk in t.constraints
        if isinstance(fk, ForeignKeyConstraint)
        and "organizacion_id" in fk.referred_table.c
        and "organizacion_id" not in fk.column_keys
    }
    # Conocida: el audit log apunta al usuario sin organización. Solo lo escribe
    # `auditoria.registrar`, con el actor de la sesión.
    assert simples == {("eventos_auditoria", "usuario_id")}
    sin_organizacion = {
        t.name for t in Base.metadata.sorted_tables if "organizacion_id" not in t.c
    }
    assert sin_organizacion == {"organizaciones"}

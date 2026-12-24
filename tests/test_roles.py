"""Roles: solo un `admin` gestiona el equipo ([[Roles de usuario — administrador
y miembro]], bóveda)."""
import uuid

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.models.evento_auditoria import EventoAuditoria
from app.models.usuario import RolUsuario, Usuario
from app.services import usuarios
from tests.test_panel import _registrar_y_loguear

CLAVE = "otra-clave-9"


@pytest.fixture()
def admin(client, monkeypatch):
    monkeypatch.setattr(settings, "registro_abierto", True)
    registro, cabeceras = _registrar_y_loguear(client)
    client.cookies.clear()
    return registro, cabeceras


def _invitar(client, cab, email="ana@example.com", **extra):
    return client.post("/v1/usuarios/invitaciones", json={"email": email, **extra}, headers=cab)


def _aceptar(client, invitacion, clave=CLAVE):
    token = invitacion.json()["enlace"].rsplit("/", 1)[-1]
    r = client.post("/v1/auth/aceptar-invitacion", json={"token": token, "nombre": "Ana", "contrasena": clave})
    client.cookies.clear()
    if r.status_code != 200:
        return r, None, None
    cab = {"Authorization": f"Bearer {r.json()['access_token']}"}
    return r, cab, client.get("/v1/auth/yo", headers=cab).json()


def _cambiar(client, cab, usuario_id, **cuerpo):
    return client.patch(f"/v1/usuarios/{usuario_id}", json=cuerpo, headers=cab)


def test_quien_crea_la_organizacion_es_admin(client, admin):
    assert client.get("/v1/auth/yo", headers=admin[1]).json()["rol"] == "admin"


def test_el_invitado_es_miembro_salvo_que_se_diga_otra_cosa(client, admin):
    assert _aceptar(client, _invitar(client, admin[1]))[2]["rol"] == "miembro"
    jefe = _aceptar(client, _invitar(client, admin[1], email="jefe@example.com", rol="admin"))
    assert jefe[2]["rol"] == "admin"
    assert _invitar(client, admin[1], email="x@example.com", rol="dueño").status_code == 422


def test_un_miembro_no_gestiona_el_equipo_pero_si_los_procesos(client, admin):
    _, ana, yo = _aceptar(client, _invitar(client, admin[1]))
    r = _invitar(client, ana, email="otro@example.com")
    assert r.status_code == 403 and r.json()["codigo"] == "requiere_admin"
    assert "administrador" in r.json()["mensaje"]
    assert _cambiar(client, ana, admin[0]["usuario_id"], activo=False).status_code == 403
    assert _cambiar(client, ana, yo["usuario_id"], rol="admin").status_code == 403

    assert len(client.get("/v1/usuarios", headers=ana).json()["items"]) == 2
    datos = {"identificador": "1" * 23, "tipo_identificador": "radicado_unificado",
             "seguimiento": "automatico", "tipo_proceso": "civil"}
    r = client.post("/v1/expedientes", json=datos, headers=ana)
    assert r.status_code == 201
    assert client.post(f"/v1/expedientes/{r.json()['id']}/archivar", headers=ana).status_code == 200


def test_cambiar_el_rol_surte_efecto_en_la_sesion_abierta_y_se_audita(client, admin, db_session):
    _, ana, yo = _aceptar(client, _invitar(client, admin[1]))
    r = _cambiar(client, admin[1], yo["usuario_id"], rol="admin")
    assert r.status_code == 200 and r.json()["rol"] == "admin" and r.json()["activo"] is True
    assert _invitar(client, ana, email="otro@example.com").status_code == 201
    assert _cambiar(client, admin[1], yo["usuario_id"], rol="miembro").status_code == 200
    assert _invitar(client, ana, email="mas@example.com").status_code == 403

    eventos = db_session.query(EventoAuditoria).filter_by(accion="cambiar_rol").all()
    assert {(e.detalle["antes"], e.detalle["despues"]) for e in eventos} == {
        ("miembro", "admin"), ("admin", "miembro")
    }
    assert {str(e.usuario_id) for e in eventos} == {admin[0]["usuario_id"]}


def test_un_admin_no_se_quita_el_acceso_a_si_mismo(client, admin):
    propio = admin[0]["usuario_id"]
    assert _cambiar(client, admin[1], propio, rol="miembro").status_code == 409
    assert _cambiar(client, admin[1], propio, activo=False).status_code == 409
    assert _cambiar(client, admin[1], propio, rol="admin", activo=True).status_code == 200


def test_patch_vacio_o_con_campos_de_mas_422(client, admin):
    propio = admin[0]["usuario_id"]
    assert _cambiar(client, admin[1], propio).status_code == 422
    assert _cambiar(client, admin[1], propio, activo=True, email="x@example.com").status_code == 422


@pytest.mark.parametrize("cambio", [{"activo": False}, {"rol": "miembro"}])
def test_perder_el_rol_o_el_acceso_anula_las_invitaciones_pendientes(client, admin, cambio):
    _, ana, yo = _aceptar(client, _invitar(client, admin[1], rol="admin"))
    puerta = _invitar(client, ana, email="puerta@example.com", rol="admin")
    del_otro = _invitar(client, admin[1], email="legitimo@example.com")
    assert _cambiar(client, admin[1], yo["usuario_id"], **cambio).status_code == 200
    assert _aceptar(client, puerta)[0].status_code == 400
    assert _aceptar(client, del_otro)[0].status_code == 200


def test_el_servicio_relee_el_rol_de_quien_cambia(client, admin, db_session):
    """Dos administradores a la vez: el segundo ya no lo es cuando le toca."""
    _, _, yo = _aceptar(client, _invitar(client, admin[1], rol="admin"))
    org, uno, dos = (uuid.UUID(x) for x in (admin[0]["organizacion_id"], admin[0]["usuario_id"], yo["usuario_id"]))
    usuarios.actualizar(db_session, org, uno, dos, rol=RolUsuario.MIEMBRO)
    with pytest.raises(usuarios.YaNoEsAdmin):
        usuarios.actualizar(db_session, org, dos, uno, rol=RolUsuario.MIEMBRO)
    db_session.expire_all()
    assert db_session.get(Usuario, uno).rol == RolUsuario.ADMIN


def test_la_base_rechaza_un_rol_desconocido_y_por_defecto_es_miembro(db_session, client, admin):
    org = admin[0]["organizacion_id"]
    insertar = "INSERT INTO usuarios (id, organizacion_id, email, nombre, contrasena_hash, activo{c}) VALUES (:i, :o, :e, 'X', 'h', true{v})"
    db_session.execute(text(insertar.format(c="", v="")), {"i": uuid.uuid4(), "o": org, "e": "p@example.com"})
    assert db_session.query(Usuario).filter_by(email="p@example.com").one().rol == RolUsuario.MIEMBRO
    with pytest.raises(Exception, match="ck_usuarios_rol"):
        db_session.execute(text(insertar.format(c=", rol", v=", 'dueño'")), {"i": uuid.uuid4(), "o": org, "e": "q@example.com"})

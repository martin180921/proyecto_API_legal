"""Acceso por correo: login sin organización, invitación, recuperación y cambio
de contraseña ([[Acceso por correo — invitación y recuperación]])."""
import re
import time

import pytest

from app.core.config import settings
from app.models.evento_auditoria import EventoAuditoria
from app.services import credenciales

CLAVE = "clave-larga-1"


class Buzon:
    def __init__(self):
        self.enviados = []

    def enviar(self, destinatario, asunto, cuerpo):
        self.enviados.append((destinatario, asunto, cuerpo))

    def token(self, indice=-1):
        return re.search(r"/#/\w+/([\w-]+)", self.enviados[indice][2]).group(1)


@pytest.fixture()
def buzon(monkeypatch):
    b = Buzon()
    monkeypatch.setattr(credenciales, "proveedor_por_defecto", lambda: b)
    monkeypatch.setattr(settings, "alertas_proveedor", "smtp")
    monkeypatch.setattr(settings, "registro_abierto", True)
    return b


def _registrar(client, org="Bufete Infante", email="juan@example.com", nombre="Juan", clave=CLAVE):
    r = client.post(
        "/v1/auth/registro",
        json={"nombre_organizacion": org, "nombre": nombre, "email": email, "contrasena": clave},
    )
    assert r.status_code == 201
    return r.json()


def _login(client, email="juan@example.com", clave=CLAVE, org=None):
    cuerpo = {"email": email, "contrasena": clave}
    if org:
        cuerpo["organizacion"] = org
    return client.post("/v1/auth/login", json=cuerpo)


def _bearer(client, **kw):
    return {"Authorization": f"Bearer {_login(client, **kw).json()['access_token']}"}


def test_login_solo_con_correo_ignora_mayusculas(client, buzon):
    _registrar(client)
    r = _login(client, email="  Juan@Example.com ")
    assert r.status_code == 200
    assert client.get("/v1/auth/yo").json()["organizacion"] == "Bufete Infante"


def test_login_solo_con_correo_clave_mala_o_correo_inexistente_401(client, buzon):
    _registrar(client)
    assert _login(client, clave="otra-clave-xx").status_code == 401
    assert _login(client, email="nadie@example.com").status_code == 401


def test_login_correo_en_dos_organizaciones_pide_organizacion(client, buzon):
    a = _registrar(client, org="Firma A")
    _registrar(client, org="Firma B")
    r = _login(client)
    assert r.status_code == 409
    assert _login(client, org=a["organizacion_slug"]).status_code == 200


def test_login_correo_con_distinta_clave_en_cada_organizacion_entra_a_la_que_coincide(client, buzon):
    _registrar(client, org="Firma A", clave="clave-de-a-1")
    b = _registrar(client, org="Firma B", clave="clave-de-b-1")
    assert _login(client, clave="clave-de-b-1").status_code == 200
    assert client.get("/v1/auth/yo").json()["organizacion_id"] == b["organizacion_id"]


def test_login_correo_fallido_deja_auditoria_y_se_limita(client, buzon, db_session):
    reg = _registrar(client)
    for _ in range(5):
        assert _login(client, clave="mala-clave-xx").status_code == 401
    assert _login(client, clave=CLAVE).status_code == 429
    n = db_session.query(EventoAuditoria).filter_by(
        organizacion_id=reg["organizacion_id"], accion="login_fallido"
    ).count()
    assert n == 5


def test_config_publica(client, buzon, monkeypatch):
    assert client.get("/v1/auth/config").json() == {"registro_abierto": True, "correo_activo": True}
    monkeypatch.setattr(settings, "registro_abierto", False)
    monkeypatch.setattr(settings, "alertas_proveedor", "consola")
    assert client.get("/v1/auth/config").json() == {"registro_abierto": False, "correo_activo": False}


def test_invitar_aceptar_y_entrar(client, buzon):
    _registrar(client)
    h = _bearer(client)
    r = client.post("/v1/usuarios/invitaciones", json={"email": "Ana@Example.com", "nombre": "Ana"}, headers=h)
    assert r.status_code == 201
    assert r.json()["correo_enviado"] is True
    assert buzon.enviados[0][0] == "ana@example.com"
    token = buzon.token()
    assert token in r.json()["enlace"]

    client.cookies.clear()
    info = client.post("/v1/auth/invitacion", json={"token": token}).json()
    assert info == {"email": "ana@example.com", "nombre": "Ana", "organizacion": "Bufete Infante"}

    r = client.post("/v1/auth/aceptar-invitacion", json={"token": token, "nombre": "Ana P", "contrasena": "otra-clave-9"})
    assert r.status_code == 200
    assert client.get("/v1/auth/yo").json()["nombre"] == "Ana P"
    # un solo uso
    assert client.post("/v1/auth/aceptar-invitacion", json={"token": token, "nombre": "X", "contrasena": "otra-clave-9"}).status_code == 400
    assert _login(client, email="ana@example.com", clave="otra-clave-9").status_code == 200


def test_invitar_correo_existente_409_y_reinvitar_invalida_el_enlace_anterior(client, buzon):
    _registrar(client)
    h = _bearer(client)
    assert client.post("/v1/usuarios/invitaciones", json={"email": "juan@example.com"}, headers=h).status_code == 409
    client.post("/v1/usuarios/invitaciones", json={"email": "ana@example.com"}, headers=h)
    client.post("/v1/usuarios/invitaciones", json={"email": "ana@example.com"}, headers=h)
    assert client.post("/v1/auth/invitacion", json={"token": buzon.token(0)}).status_code == 400
    assert client.post("/v1/auth/invitacion", json={"token": buzon.token(1)}).status_code == 200


def test_invitar_exige_sesion(client, buzon):
    assert client.post("/v1/usuarios/invitaciones", json={"email": "ana@example.com"}).status_code == 401


def test_invitacion_vencida_o_falsa(client, buzon, db_session):
    _registrar(client)
    h = _bearer(client)
    client.post("/v1/usuarios/invitaciones", json={"email": "ana@example.com"}, headers=h)
    from app.models.token_usuario import TokenUsuario
    from datetime import datetime, timedelta, timezone
    fila = db_session.query(TokenUsuario).one()
    fila.expira_en = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.flush()
    assert client.post("/v1/auth/invitacion", json={"token": buzon.token()}).status_code == 400
    assert client.post("/v1/auth/invitacion", json={"token": "x" * 40}).status_code == 400


def test_olvide_responde_igual_exista_o_no_y_restablece(client, buzon):
    _registrar(client)
    a = client.post("/v1/auth/olvide", json={"email": "juan@example.com"})
    b = client.post("/v1/auth/olvide", json={"email": "nadie@example.com"})
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    assert len(buzon.enviados) == 1

    viejo = _bearer(client)  # sesión anterior
    time.sleep(1.1)  # `iat` va en segundos
    r = client.post("/v1/auth/restablecer", json={"token": buzon.token(), "contrasena": "nueva-clave-1"})
    assert r.status_code == 200
    assert _login(client, clave=CLAVE).status_code == 401
    assert _login(client, clave="nueva-clave-1").status_code == 200
    # el enlace es de un solo uso
    assert client.post("/v1/auth/restablecer", json={"token": buzon.token(), "contrasena": "nueva-clave-2"}).status_code == 400
    # la sesión anterior quedó cortada
    client.cookies.clear()
    assert client.get("/v1/auth/yo", headers=viejo).status_code == 401


def test_olvide_no_envia_a_usuario_desactivado(client, buzon, db_session):
    reg = _registrar(client)
    from app.models.usuario import Usuario
    db_session.get(Usuario, reg["usuario_id"]).activo = False
    db_session.flush()
    client.post("/v1/auth/olvide", json={"email": "juan@example.com"})
    assert buzon.enviados == []


def test_olvide_limita_por_ip(client, buzon):
    for _ in range(5):
        assert client.post("/v1/auth/olvide", json={"email": "a@example.com"}).status_code == 200
    assert client.post("/v1/auth/olvide", json={"email": "a@example.com"}).status_code == 429


def test_cambiar_contrasena(client, buzon):
    _registrar(client)
    h = _bearer(client)
    assert client.post("/v1/auth/cambiar-contrasena", json={"contrasena_actual": "mala-clave-x", "contrasena_nueva": "nueva-clave-1"}, headers=h).status_code == 400
    time.sleep(1.1)
    r = client.post("/v1/auth/cambiar-contrasena", json={"contrasena_actual": CLAVE, "contrasena_nueva": "nueva-clave-1"}, headers=h)
    assert r.status_code == 200
    # la sesión nueva (cookie y token devuelto) sirve; la anterior no
    assert client.get("/v1/auth/yo").status_code == 200
    client.cookies.clear()
    assert client.get("/v1/auth/yo", headers=h).status_code == 401
    assert _login(client, clave="nueva-clave-1").status_code == 200


def test_desactivar_companero_corta_su_acceso_y_no_a_uno_mismo(client, buzon):
    reg = _registrar(client)
    h = _bearer(client)
    client.post("/v1/usuarios/invitaciones", json={"email": "ana@example.com"}, headers=h)
    client.post("/v1/auth/aceptar-invitacion", json={"token": buzon.token(), "nombre": "Ana", "contrasena": "otra-clave-9"})
    ana = _login(client, email="ana@example.com", clave="otra-clave-9").json()["access_token"]
    client.cookies.clear()
    lista = client.get("/v1/usuarios", headers=h).json()["items"]
    id_ana = next(u["id"] for u in lista if u["email"] == "ana@example.com")
    assert client.patch(f"/v1/usuarios/{reg['usuario_id']}", json={"activo": False}, headers=h).status_code == 409
    assert client.patch(f"/v1/usuarios/{id_ana}", json={"activo": False}, headers=h).status_code == 200
    assert client.get("/v1/auth/yo", headers={"Authorization": f"Bearer {ana}"}).status_code == 401
    assert _login(client, email="ana@example.com", clave="otra-clave-9").status_code == 401


def test_en_produccion_los_enlaces_no_salen_de_la_cabecera_host(client, buzon, monkeypatch):
    _registrar(client)
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "url_publica", "")
    monkeypatch.setattr(settings, "railway_public_domain", "")
    client.post("/v1/auth/olvide", json={"email": "juan@example.com"}, headers={"host": "malo.example"})
    assert buzon.enviados == []
    monkeypatch.setattr(settings, "railway_public_domain", "bueno.example")
    client.post("/v1/auth/olvide", json={"email": "juan@example.com"}, headers={"host": "malo.example"})
    assert "https://bueno.example/app/#/restablecer/" in buzon.enviados[-1][2]

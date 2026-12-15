"""C.3: sesión por cookie httpOnly y doble envío CSRF en `/v1`."""
import pytest

from app.core.config import settings

ID = "12345678901234567890123"
CUERPO = {"identificador": ID, "tipo_identificador": "radicado_unificado", "seguimiento": "automatico", "tipo_proceso": "civil"}


@pytest.fixture(autouse=True)
def _registro_abierto(monkeypatch):
    monkeypatch.setattr(settings, "registro_abierto", True)


def _entrar(client):
    registro = client.post(
        "/v1/auth/registro",
        json={"nombre_organizacion": "Bufete", "nombre": "Ana", "email": "a@ejemplo.test", "contrasena": "clave-larga-1"},
    ).json()
    r = client.post(
        "/v1/auth/login",
        json={"organizacion": registro["organizacion_slug"], "email": "a@ejemplo.test", "contrasena": "clave-larga-1"},
    )
    assert r.status_code == 200
    return r


def test_login_pone_cookie_httponly_y_csrf_legible(client):
    r = _entrar(client)
    cookies = r.headers.get_list("set-cookie")
    sesion = next(c for c in cookies if c.startswith("sesion="))
    csrf = next(c for c in cookies if c.startswith("csrf="))
    assert "httponly" in sesion.lower()
    assert "httponly" not in csrf.lower()
    assert "access_token" in r.json()  # el cuerpo no cambia (integraciones)


def test_la_cookie_sola_autentica_una_lectura(client):
    _entrar(client)
    assert client.get("/v1/auth/yo").status_code == 200


def test_mutacion_con_cookie_sin_csrf_es_403(client):
    _entrar(client)
    r = client.post("/v1/expedientes", json=CUERPO)
    assert r.status_code == 403
    r = client.post("/v1/expedientes", json=CUERPO, headers={"X-CSRF-Token": "otro"})
    assert r.status_code == 403


def test_mutacion_con_cookie_y_csrf_correcto_funciona(client):
    _entrar(client)
    r = client.post("/v1/expedientes", json=CUERPO, headers={"X-CSRF-Token": client.cookies["csrf"]})
    assert r.status_code == 201


def test_bearer_no_exige_csrf(client):
    token = _entrar(client).json()["access_token"]
    client.cookies.clear()
    r = client.post("/v1/expedientes", json=CUERPO, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 201


def test_sin_credenciales_sigue_siendo_401(client):
    assert client.get("/v1/auth/yo").status_code == 401


def test_logout_borra_las_cookies_y_cierra_la_sesion(client):
    _entrar(client)
    r = client.post("/v1/auth/logout")
    assert r.status_code == 204
    assert client.get("/v1/auth/yo").status_code == 401

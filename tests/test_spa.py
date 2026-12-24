"""El SPA se sirve desde el mismo origen bajo /app/ sin tocar /v1; las rutas de
la antigua interfaz HTML redirigen a él."""
import pytest

from app.main import app


def test_el_spa_se_sirve_bajo_app(client):
    r = client.get("/app/")
    assert r.status_code == 200
    assert '<div id="root">' in r.text
    assert 'src="/app/assets/' in r.text


def test_los_assets_del_spa_existen(client):
    html = client.get("/app/").text
    ruta = html.split('src="')[1].split('"')[0]
    r = client.get(ruta)
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]


@pytest.mark.parametrize(
    "ruta, destino",
    [
        ("/", "/app/"),
        ("/login", "/app/"),
        ("/expedientes", "/app/#/procesos"),
        ("/expedientes/nuevo", "/app/#/nuevo"),
    ],
)
@pytest.mark.parametrize("metodo", ["GET", "POST"])
def test_las_rutas_antiguas_redirigen_al_spa(client, metodo, ruta, destino):
    r = client.request(metodo, ruta, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == destino


def test_logout_antiguo_borra_las_cookies_y_redirige(client):
    r = client.post("/logout", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/app/"
    borradas = r.headers.get_list("set-cookie")
    assert any(c.startswith("sesion=") for c in borradas)
    assert any(c.startswith("csrf=") for c in borradas)


def test_get_logout_no_cierra_la_sesion(client):
    """Un GET no debe mutar estado (CSRF con un `<img>`)."""
    assert client.get("/logout", follow_redirects=False).status_code == 405


def test_el_spa_no_aparece_en_el_openapi():
    assert not any(p.startswith("/app") for p in app.openapi()["paths"])

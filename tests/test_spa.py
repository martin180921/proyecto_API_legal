"""El SPA se sirve desde el mismo origen bajo /app/ sin tocar /v1 ni app/web."""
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


def test_la_api_y_la_web_no_cambian(client):
    assert client.get("/v1/health").status_code == 200
    assert client.get("/login").status_code == 200


def test_el_spa_no_aparece_en_el_openapi():
    assert not any(p.startswith("/app") for p in app.openapi()["paths"])

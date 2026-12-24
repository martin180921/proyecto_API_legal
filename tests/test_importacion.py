"""`/v1/expedientes/importacion`: Excel o lista → vista previa → carga. Datos
ficticios, con la forma (no el contenido) de los Excel del piloto."""
import io
import uuid

import openpyxl
import pytest

from app.core.config import settings
from app.models.evento_auditoria import EventoAuditoria
from app.models.expediente import Expediente
from app.services import importacion
from tests.test_panel import _registrar_y_loguear

CIVIL = "11001310300120240001200"
CIVIL_2 = "11001400300220230004500"
LABORAL = "11001310500320220007800"
ADMIN = "11001333300420210009100"
FAMILIA = "11001311000520200003300"  # el código no dice si es civil

LISTA = "/v1/expedientes/importacion/lista"
EXCEL = "/v1/expedientes/importacion/excel"
CARGAR = "/v1/expedientes/importacion"


@pytest.fixture()
def cab(client, monkeypatch):
    monkeypatch.setattr(settings, "registro_abierto", True)
    cabeceras = _registrar_y_loguear(client)[1]
    client.cookies.clear()
    return cabeceras


def _excel(*hojas) -> bytes:
    libro = openpyxl.Workbook()
    libro.remove(libro.active)
    for nombre, filas in hojas:
        h = libro.create_sheet(nombre)
        for fila in filas:
            h.append(fila)
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


def _ver_lista(client, cab, texto):
    r = client.post(LISTA, json={"texto": texto}, headers=cab)
    assert r.status_code == 200, r.text
    return r.json()


def _item(radicado, tipo="civil", **extra):
    return {"identificador": radicado, "tipo_proceso": tipo, **extra}


# --- lista ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "texto",
    [
        CIVIL,
        f"  {CIVIL}  ",
        "11001-31-03-001-2024-00012-00",
        "11001 31 03 001 2024 00012 00",
        "11001.31.03.001.2024.00012.00",
        f"4.  {CIVIL}",
        f"12) {CIVIL}",
        f"Radicado: {CIVIL}. JUZGADO 1 CIVIL",
        f"4.\xa0\xa0{CIVIL}",
    ],
)
def test_reconoce_el_radicado_como_se_suele_escribir(texto):
    assert [x.identificador for x in importacion.leer_texto(texto)] == [CIVIL]


@pytest.mark.parametrize("separador", ["\n", ", ", ";", " ", "\r\n\r\n"])
def test_varios_radicados_con_cualquier_separador(separador):
    leidos = importacion.leer_texto(separador.join([CIVIL, LABORAL, ADMIN]))
    assert [x.identificador for x in leidos] == [CIVIL, LABORAL, ADMIN]


def test_no_completa_ni_recorta_un_radicado(client, cab):
    v = _ver_lista(client, cab, f"{CIVIL}\n{CIVIL[:-1]}\n{CIVIL}9")
    assert [i["estado"] for i in v["items"]] == ["nuevo", "sin_radicado", "sin_radicado"]
    assert "hay 22" in v["items"][1]["motivo"] and "hay 24" in v["items"][2]["motivo"]
    assert [i["fila"] for i in v["items"]] == [1, 2, 3]


def test_un_solo_radicado_malo_tambien_se_dice(client, cab):
    v = _ver_lista(client, cab, "1100131030012024")
    assert v["nuevos"] == 0 and "hay 16" in v["items"][0]["motivo"]


def test_propone_el_tipo_segun_el_radicado_y_calla_si_no_lo_sabe(client, cab):
    v = _ver_lista(client, cab, "\n".join([CIVIL, CIVIL_2, LABORAL, ADMIN, FAMILIA]))
    assert [i["tipo_proceso"] for i in v["items"]] == [
        "civil", "civil", "laboral", "administrativo", None
    ]


def test_marca_repetidos_existentes_y_archivados_sin_escribir(client, cab, db_session):
    alta = {"tipo_identificador": "radicado_unificado", "seguimiento": "automatico", "tipo_proceso": "civil"}
    client.post("/v1/expedientes", json={"identificador": CIVIL, **alta}, headers=cab)
    otro = client.post("/v1/expedientes", json={"identificador": ADMIN, **alta}, headers=cab).json()
    client.post(f"/v1/expedientes/{otro['id']}/archivar", headers=cab)
    antes = db_session.query(Expediente).count()

    v = _ver_lista(client, cab, "\n".join([CIVIL, ADMIN, LABORAL, LABORAL]))

    assert [i["estado"] for i in v["items"]] == ["ya_existe", "ya_existe", "nuevo", "repetido"]
    assert "archivado" not in v["items"][0]["motivo"] and "archivado" in v["items"][1]["motivo"]
    assert v["nuevos"] == 1
    assert db_session.query(Expediente).count() == antes


# --- Excel ---------------------------------------------------------------------


def _ver_excel(client, cab, contenido, **params):
    return client.post(EXCEL, content=contenido, params=params, headers=cab)


def test_excel_por_filas_con_secciones_numeracion_y_notas(client, cab):
    contenido = _excel(
        ("Control", [
            [],
            ["Proceso", None, "2026-12-01", "2026-12-02"],
            ["Procesos civiles"],
            [CIVIL, "nota", "x", "FIJACION DE ESTADO"],
            [f"4.  {CIVIL_2}", "x", f"ver también {ADMIN}"],
            [FAMILIA, "x"],
            [None, None, "nota suelta de la fila anterior"],
            ["Fulano vs Mengano", None, "x"],
            ["PROCESOS ADMINISTRATIVOS"],
            [ADMIN, "x"],
            ["CONTRALORIA"],
            ["PRF-2020-1", "x"],
        ]),
        ("Vieja", [[LABORAL]]),
    )
    r = _ver_excel(client, cab, contenido)
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["hojas"] == ["Control", "Vieja"] and v["hoja"] == "Control"
    assert [(i["fila"], i["identificador"], i["tipo_proceso"]) for i in v["items"]] == [
        (4, CIVIL, "civil"),
        (5, CIVIL_2, "civil"),
        (6, FAMILIA, "civil"),  # lo dice la sección
        (8, None, None),
        (10, ADMIN, "administrativo"),
        (12, None, None),
    ]
    assert v["items"][3]["texto"] == "Fulano vs Mengano"
    assert "Contraloría" in v["items"][5]["motivo"]

    otra = _ver_excel(client, cab, contenido, hoja="Vieja").json()
    assert [i["identificador"] for i in otra["items"]] == [LABORAL]
    assert _ver_excel(client, cab, contenido, hoja="No está").status_code == 422


def test_excel_con_encabezados_trae_juzgado_y_partes(client, cab):
    contenido = _excel(("H", [
        ["No.", "Radicado", "Juzgado", "Demandante", "Demandado"],
        [1, CIVIL, "Primero Civil", "Ana", "Beto"],
        [2, LABORAL, "Tercero Laboral", "Caro", None],
    ]))
    items = _ver_excel(client, cab, contenido).json()["items"]
    assert [i["juzgado"] for i in items] == ["Primero Civil", "Tercero Laboral"]
    assert [i["partes"] for i in items] == ["Demandante: Ana\nDemandado: Beto", "Demandante: Caro"]


def test_excel_por_bloques(client, cab):
    contenido = _excel(("H", [
        [None, "procesos civiles"],
        [None, "JUZGADO 1 CIVIL"],
        [None, f"Ref.: {CIVIL}"],
        [None, "Demandante: Ana"],
        [None, "Demandado: Beto"],
        [None, "Asunto: demanda admitida"],
        [],
        [None, "JUZGADO 2 CIVIL"],
        [None, "Demandante: Caro"],
    ]))
    uno, dos = _ver_excel(client, cab, contenido).json()["items"]
    assert uno["identificador"] == CIVIL and uno["juzgado"] == "JUZGADO 1 CIVIL"
    assert uno["partes"] == "Demandante: Ana\nDemandado: Beto"
    assert uno["ultima_actuacion_al_importar"] == "Asunto: demanda admitida"
    assert dos["estado"] == "sin_radicado" and "JUZGADO 2 CIVIL" in dos["texto"]


def test_radicado_guardado_como_numero_se_avisa_y_no_se_inventa(client, cab):
    contenido = _excel(("H", [[CIVIL], [LABORAL], [float(ADMIN)]]))
    malo = _ver_excel(client, cab, contenido).json()["items"][2]
    assert malo["identificador"] is None and "como número" in malo["motivo"]


@pytest.mark.parametrize(
    "contenido, dice",
    [
        (b"", "No se pudo leer"),
        (b"hola", "No se pudo leer"),
        (b"PK\x03\x04roto", "No se pudo leer"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 100, ".xls"),
    ],
)
def test_archivo_que_no_es_xlsx_422_con_mensaje(client, cab, contenido, dice):
    r = _ver_excel(client, cab, contenido)
    assert r.status_code == 422 and dice in r.json()["mensaje"]


def test_topes_de_tamano(client, cab, monkeypatch):
    contenido = _excel(("H", [[CIVIL]] * 20))
    monkeypatch.setattr(importacion, "MAX_FILAS", 10)
    assert "más de 10 filas" in _ver_excel(client, cab, contenido).json()["mensaje"]
    monkeypatch.setattr(importacion, "MAX_XML_DESCOMPRIMIDO", 100)
    assert "demasiados datos" in _ver_excel(client, cab, contenido).json()["mensaje"]
    monkeypatch.setattr(importacion, "MAX_BYTES_EXCEL", 100)
    assert _ver_excel(client, cab, contenido).status_code == 413


# --- cargar --------------------------------------------------------------------


def test_carga_lo_confirmado_con_auditoria(client, cab, db_session):
    yo = client.get("/v1/auth/yo", headers=cab).json()["usuario_id"]
    r = client.post(
        CARGAR,
        json={"items": [_item(CIVIL, juzgado="J1", partes="Ana vs Beto"), _item(LABORAL, "laboral")],
              "responsable_usuario_id": yo},
        headers=cab,
    )
    assert r.status_code == 201 and r.json() == {"creados": 2, "omitidos": []}
    lista = {e["identificador"]: e for e in client.get("/v1/expedientes", headers=cab).json()["items"]}
    assert lista[CIVIL]["juzgado"] == "J1" and lista[CIVIL]["responsable_usuario_id"] == yo
    assert lista[LABORAL]["grupo"] == "laboral" and lista[LABORAL]["seguimiento"] == "automatico"
    eventos = db_session.query(EventoAuditoria).filter_by(accion="crear", entidad="expediente").all()
    assert [e.detalle["origen"] for e in eventos] == ["carga_desde_panel"] * 2


def test_lo_ya_cargado_se_omite_sin_perder_el_resto(client, cab):
    assert client.post(CARGAR, json={"items": [_item(CIVIL)]}, headers=cab).json()["creados"] == 1
    r = client.post(CARGAR, json={"items": [_item(CIVIL), _item(ADMIN), _item(ADMIN)]}, headers=cab).json()
    assert r["creados"] == 1
    assert [o["identificador"] for o in r["omitidos"]] == [CIVIL, ADMIN]


def test_si_otro_lo_carga_a_la_vez_se_omite_y_el_resto_entra(client, cab, monkeypatch):
    """Carrera: la consulta previa no lo ve y es el UNIQUE quien lo rechaza."""
    client.post(CARGAR, json={"items": [_item(CIVIL)]}, headers=cab)
    monkeypatch.setattr(importacion, "_existentes", lambda *a: {})
    r = client.post(CARGAR, json={"items": [_item(LABORAL), _item(CIVIL), _item(ADMIN)]}, headers=cab)
    assert r.status_code == 201 and r.json()["creados"] == 2
    assert [o["identificador"] for o in r.json()["omitidos"]] == [CIVIL]
    assert client.get("/v1/expedientes", headers=cab).json()["total"] == 3


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"items": []},
        {"items": [_item("123")]},
        {"items": [_item(CIVIL, "penal")]},
        {"items": [{"identificador": CIVIL}]},
        {"items": [_item(CIVIL, organizacion_id=str(uuid.uuid4()))]},
        {"items": [_item(f"{n:023d}") for n in range(301)]},
    ],
)
def test_carga_invalida_422(client, cab, cuerpo):
    assert client.post(CARGAR, json=cuerpo, headers=cab).status_code == 422


def test_separacion_entre_clientes(client, cab, db_session):
    """Lo de A no aparece como «ya cargado» para B, ni B puede asignar a A."""
    yo_a = client.get("/v1/auth/yo", headers=cab).json()
    client.post(CARGAR, json={"items": [_item(CIVIL)]}, headers=cab)
    cab_b = _registrar_y_loguear(client, nombre="Firma B", email="b@example.com")[1]
    client.cookies.clear()

    assert _ver_lista(client, cab_b, CIVIL)["items"][0]["estado"] == "nuevo"
    ajeno = {"items": [_item(CIVIL)], "responsable_usuario_id": yo_a["usuario_id"]}
    r = client.post(CARGAR, json=ajeno, headers=cab_b)
    assert r.status_code == 422 and r.json()["codigo"] == "responsable_invalido"
    assert client.post(CARGAR, json={"items": [_item(CIVIL)]}, headers=cab_b).json()["creados"] == 1
    de_a = db_session.query(Expediente).filter_by(organizacion_id=yo_a["organizacion_id"]).all()
    assert len(de_a) == 1


def test_limite_de_cargas_seguidas(client, cab):
    for n in range(10):
        client.post(CARGAR, json={"items": [_item(f"{n:023d}")]}, headers=cab)
    assert client.post(CARGAR, json={"items": [_item(CIVIL)]}, headers=cab).status_code == 429

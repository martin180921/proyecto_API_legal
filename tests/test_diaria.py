from app.jobs import diaria


def test_la_revision_corre_aunque_falle_el_canario_y_el_codigo_es_de_error():
    llamados = []

    def canario():
        llamados.append("c")
        return 1

    def revision():
        llamados.append("r")
        return 0

    assert diaria.correr(paso_canario=canario, paso_revision=revision) == 1
    assert llamados == ["c", "r"]


def test_excepcion_en_un_paso_no_impide_el_otro():
    def revienta():
        raise RuntimeError("x")

    assert diaria.correr(paso_canario=revienta, paso_revision=lambda: 0) == 1
    assert diaria.correr(paso_canario=lambda: 0, paso_revision=lambda: 0) == 0


def test_las_alertas_van_despues_de_la_revision():
    llamados = []
    paso = lambda nombre: lambda: llamados.append(nombre) or 0
    assert diaria.correr(
        paso_canario=paso("c"), paso_revision=paso("r"), paso_alertas=paso("a")
    ) == 0
    assert llamados == ["c", "r", "a"]

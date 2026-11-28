"""Clasificador contra casos reales de producción (revisión P5, 2026-10-22, las
216 actuaciones de solo lectura). Las cadenas son las que la Rama devolvió;
no llevan datos de partes."""
import pytest

from app.services.clasificador import TipoActuacion as T
from app.services.clasificador import clasificar


@pytest.mark.parametrize(
    "tipo, anotacion, esperado",
    [
        # Iniciales pegadas a la primera palabra de la anotación.
        ("Auto", "EJWCORRE TRASLADO", T.TRASLADO),
        ("Auto", "HVLADMITE DEMANDA", T.ADMISION),
        ("Auto", "HVLINADMITE DEMANDA", T.INADMISION),
        ("Auto", "FFPREQUIERE A LA PARTE ACTORA", T.REQUERIMIENTO),
        # Sin categoría reconocible: `auto` genérico, no una categoría adivinada.
        ("Auto", "FFPNIEGA SOLICITUD", T.AUTO),
    ],
)
def test_iniciales_pegadas_en_la_anotacion(tipo, anotacion, esperado):
    assert clasificar(tipo, anotacion) is esperado


def test_prescindir_de_la_audiencia_no_es_una_audiencia():
    # Caso real: decreta pruebas y prescinde de la audiencia inicial.
    assert clasificar("AUTO DECRETANDO PRUEBAS", "PRESCINDE AUDIENCIA INICIAL. DECRETA PRUEBAS") is T.AUTO
    assert clasificar("Auto", "Prescinde de la audiencia inicial y decreta pruebas") is T.AUTO
    assert clasificar("Auto", "Decreta pruebas sin audiencia") is T.AUTO
    # Una audiencia que sí se cita sigue siéndolo.
    assert clasificar("Auto", "Señala fecha para audiencia inicial") is T.AUDIENCIA
    # Y si hay otra categoría real en la misma anotación, esa gana.
    assert clasificar("Auto", "Prescinde de la audiencia. Corre traslado para alegatos") is T.TRASLADO


@pytest.mark.parametrize(
    "tipo, anotacion",
    [
        # Asientos de secretaría que solo nombran un auto: el acto es de la
        # secretaría (recibir, notificar), no la decisión. Se dejan en `otro`
        # a propósito: clasificarlos como `auto` duplicaría la alerta del auto.
        ("RECIBO PROVIDENCIA", "Recibe: AUTO MEDIDAS CAUTELARES"),
        ("A LA SECRETARIA", "Para notificar AUTO"),
    ],
)
def test_asientos_de_secretaria_siguen_siendo_otro(tipo, anotacion):
    assert clasificar(tipo, anotacion) is T.OTRO


@pytest.mark.parametrize(
    "tipo, anotacion",
    [
        # Genéricos aceptados mientras Juan Diego no decida si merecen categoría
        # propia (apelación, terminación por pago, término para alegatos).
        ("Auto concede apelación", None),
        ("Auto termina proceso por pago", None),
        ("AUTO QUE CONCEDE TERMINO PARA ALEGATOS", None),
    ],
)
def test_autos_genericos_pendientes_de_la_decision_de_juan_diego(tipo, anotacion):
    assert clasificar(tipo, anotacion) is T.AUTO

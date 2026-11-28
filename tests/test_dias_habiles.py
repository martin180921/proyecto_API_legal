"""Calendario de días hábiles de Colombia (`app/core/dias_habiles.py`).

Funciones puras: no usan la base de datos, así que estas pruebas no piden
ninguna fixture de `conftest.py`. Las fechas esperadas están escritas a mano a
partir del calendario oficial, no calculadas con `holidays`, para que un cambio
de la librería salga en rojo aquí.
"""
from datetime import date, datetime, timezone

import pytest

from app.core.dias_habiles import es_dia_habil, siguiente_dia_habil, sumar_dias_habiles


@pytest.mark.parametrize(
    "fecha",
    [
        date(2026, 1, 1),    # Año Nuevo, jueves (fijo)
        date(2026, 5, 1),    # Día del Trabajo, viernes (fijo)
        date(2026, 7, 20),   # Independencia, lunes (fijo)
        date(2026, 8, 7),    # Batalla de Boyacá, viernes (fijo)
        date(2026, 12, 8),   # Inmaculada Concepción, martes (fijo)
        date(2026, 12, 25),  # Navidad, viernes (fijo)
    ],
)
def test_festivos_fijos_no_son_habiles(fecha):
    assert not es_dia_habil(fecha)


@pytest.mark.parametrize(
    "dia_original, lunes_trasladado",
    [
        (date(2026, 1, 6), date(2026, 1, 12)),    # Reyes Magos, martes → lunes
        (date(2026, 3, 19), date(2026, 3, 23)),   # San José, jueves → lunes
        (date(2026, 8, 15), date(2026, 8, 17)),   # Asunción, sábado → lunes
        (date(2026, 11, 1), date(2026, 11, 2)),   # Todos los Santos, domingo → lunes
        (date(2026, 11, 11), date(2026, 11, 16)), # Independencia de Cartagena, miércoles → lunes
        (date(2027, 1, 6), date(2027, 1, 11)),    # Reyes Magos 2027, miércoles → lunes
    ],
)
def test_festivos_trasladados_al_lunes(dia_original, lunes_trasladado):
    """Ley Emiliani: el festivo es el lunes; el día original, si es entre
    semana, se trabaja."""
    assert not es_dia_habil(lunes_trasladado)
    if dia_original.weekday() < 5:
        assert es_dia_habil(dia_original)


def test_festivo_trasladable_que_ya_cae_en_lunes_se_queda():
    assert not es_dia_habil(date(2026, 6, 29))  # San Pedro y San Pablo, lunes
    assert not es_dia_habil(date(2026, 10, 12))  # Día de la Raza, lunes
    assert es_dia_habil(date(2026, 7, 6))  # el lunes anterior, normal


@pytest.mark.parametrize(
    "jueves_santo, viernes_santo",
    [
        (date(2025, 4, 17), date(2025, 4, 18)),  # Pascua 20 de abril de 2025
        (date(2026, 4, 2), date(2026, 4, 3)),    # Pascua 5 de abril de 2026
        (date(2027, 3, 25), date(2027, 3, 26)),  # Pascua 28 de marzo de 2027
    ],
)
def test_jueves_y_viernes_santo_no_son_habiles(jueves_santo, viernes_santo):
    assert not es_dia_habil(jueves_santo)
    assert not es_dia_habil(viernes_santo)


def test_lunes_a_miercoles_santo_son_habiles_en_el_calendario():
    """Calendario nacional, no judicial: el cierre de los despachos en Semana
    Santa es una regla procesal que no vive aquí."""
    for dia in (date(2026, 3, 30), date(2026, 3, 31), date(2026, 4, 1)):
        assert es_dia_habil(dia)


@pytest.mark.parametrize(
    "festivo, dia_original",
    [
        (date(2026, 5, 18), date(2026, 5, 14)),  # Ascensión: Pascua + 39 → lunes
        (date(2026, 6, 8), date(2026, 6, 4)),    # Corpus Christi: Pascua + 60 → lunes
        (date(2026, 6, 15), date(2026, 6, 12)),  # Sagrado Corazón: Pascua + 68 → lunes
    ],
)
def test_festivos_que_dependen_de_la_pascua_van_al_lunes(festivo, dia_original):
    assert not es_dia_habil(festivo)
    assert es_dia_habil(dia_original)


def test_virgen_de_chiquinquira_solo_desde_2026():
    """Ley 2578 de 2026: 9 de julio, trasladable. Requiere holidays >= 0.107."""
    assert not es_dia_habil(date(2026, 7, 13))  # jueves 9 → lunes 13
    assert es_dia_habil(date(2026, 7, 9))
    assert es_dia_habil(date(2025, 7, 14))  # en 2025 todavía no existía


def test_fin_de_semana_no_es_habil_y_un_jueves_normal_si():
    assert not es_dia_habil(date(2026, 10, 24))  # sábado
    assert not es_dia_habil(date(2026, 10, 25))  # domingo
    assert es_dia_habil(date(2026, 10, 22))  # jueves sin festivo


@pytest.mark.parametrize(
    "desde, esperado",
    [
        (date(2026, 10, 22), date(2026, 10, 23)),  # jueves hábil → viernes
        (date(2026, 10, 23), date(2026, 10, 26)),  # viernes → lunes
        (date(2026, 4, 1), date(2026, 4, 6)),      # miércoles santo → lunes de Pascua
        (date(2026, 11, 13), date(2026, 11, 17)),  # viernes → martes (lunes festivo)
        (date(2026, 8, 15), date(2026, 8, 18)),    # sábado → martes (lunes festivo)
    ],
)
def test_siguiente_dia_habil_es_estrictamente_posterior(desde, esperado):
    assert siguiente_dia_habil(desde) == esperado


@pytest.mark.parametrize(
    "desde, n, esperado",
    [
        (date(2026, 3, 31), 3, date(2026, 4, 7)),    # cruza Jueves y Viernes Santo
        (date(2026, 12, 18), 5, date(2026, 12, 28)),  # cruza Navidad
        (date(2026, 12, 31), 1, date(2027, 1, 4)),   # cruza el año y el 1 de enero
        (date(2026, 10, 24), 1, date(2026, 10, 26)),  # desde un sábado
        (date(2026, 10, 24), 0, date(2026, 10, 24)),  # n = 0: el propio día
        (date(2026, 4, 6), -1, date(2026, 4, 1)),    # hacia atrás, cruza Semana Santa
        (date(2026, 11, 17), -1, date(2026, 11, 13)),  # hacia atrás, cruza lunes festivo
    ],
)
def test_sumar_dias_habiles(desde, n, esperado):
    assert sumar_dias_habiles(desde, n) == esperado


def test_sumar_y_restar_son_inversos_entre_dias_habiles():
    desde = date(2026, 6, 5)  # viernes antes de Corpus Christi
    assert sumar_dias_habiles(sumar_dias_habiles(desde, 10), -10) == desde


def test_datetime_con_zona_se_lee_en_hora_de_bogota():
    # Sábado 03:00 UTC = viernes 22:00 en Bogotá → hábil.
    assert es_dia_habil(datetime(2026, 10, 24, 3, 0, tzinfo=timezone.utc))
    # Lunes 04:00 UTC = domingo 23:00 en Bogotá → no hábil.
    assert not es_dia_habil(datetime(2026, 10, 26, 4, 0, tzinfo=timezone.utc))
    # Y el día de partida también se toma en Bogotá: viernes 22:00 → lunes.
    assert siguiente_dia_habil(datetime(2026, 10, 24, 3, 0, tzinfo=timezone.utc)) == date(2026, 10, 26)


def test_datetime_sin_zona_se_rechaza():
    with pytest.raises(ValueError):
        es_dia_habil(datetime(2026, 10, 22, 12, 0))

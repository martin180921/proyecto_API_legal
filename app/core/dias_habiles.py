"""Días hábiles de Colombia: el calendario, no los términos (P5, 2026-10-22).

Funciones puras, sin base de datos ni red. Los festivos los da la librería
`holidays` (`holidays.Colombia`), que ya aplica la Ley 51 de 1983 (Ley
Emiliani: la mayoría de festivos se trasladan al lunes siguiente) y calcula los
que dependen de la Pascua (Jueves y Viernes Santo, y Ascensión, Corpus Christi
y Sagrado Corazón trasladados al lunes). Desde la 0.107 incluye también la
Virgen de Chiquinquirá (Ley 2578 de 2026), así que la versión importa.

Hábil = de lunes a viernes y no festivo nacional. **Esto es solo el
calendario**: la vacancia judicial, el cierre de los despachos en Semana Santa,
los días de cierre extraordinario y los plazos por tipo de actuación son
reglas procesales y viven (vivirán) en `app/services/terminos.py`, a la espera
de la tabla que valida Juan Diego.

Zona horaria: America/Bogota es UTC-5 fijo, sin horario de verano desde 1993,
así que se usa un desfase fijo en vez de `zoneinfo` — en Windows `zoneinfo`
necesita el paquete `tzdata` y aquí no aporta nada.
"""
from datetime import date, datetime, timedelta, timezone

import holidays

ZONA_BOGOTA = timezone(timedelta(hours=-5), "America/Bogota")

# Una sola instancia: `holidays` rellena los años a medida que se consultan.
_FESTIVOS = holidays.Colombia()


def _fecha_en_bogota(fecha: date | datetime) -> date:
    """El día del calendario colombiano al que corresponde `fecha`.

    Un `datetime` con zona se convierte a Bogotá antes de quedarse con el día:
    las 02:00 UTC del martes son todavía lunes en Colombia. Un `datetime` sin
    zona se rechaza: no hay forma de saber si es hora UTC o local, y adivinar
    mueve el día justo en el borde de la medianoche.
    """
    if isinstance(fecha, datetime):
        if fecha.tzinfo is None or fecha.utcoffset() is None:
            raise ValueError(
                "datetime sin zona horaria: pásalo con tzinfo o pasa un date"
            )
        return fecha.astimezone(ZONA_BOGOTA).date()
    return fecha


def hoy_bogota() -> date:
    """La fecha de hoy en Colombia (no la del servidor, que corre en UTC)."""
    return datetime.now(ZONA_BOGOTA).date()


def es_dia_habil(fecha: date | datetime) -> bool:
    """`True` si `fecha` cae de lunes a viernes y no es festivo en Colombia."""
    dia = _fecha_en_bogota(fecha)
    return dia.weekday() < 5 and dia not in _FESTIVOS


def siguiente_dia_habil(fecha: date | datetime) -> date:
    """El primer día hábil **estrictamente posterior** a `fecha`.

    Aunque `fecha` sea hábil, devuelve el siguiente: es el día en que empieza
    a correr un término que se cuenta «desde el día siguiente».
    """
    return sumar_dias_habiles(fecha, 1)


def sumar_dias_habiles(fecha: date | datetime, n: int) -> date:
    """El día que resulta de avanzar `n` días hábiles desde `fecha`.

    El día de partida no cuenta: el primer día hábil contado es el siguiente a
    `fecha`, sea `fecha` hábil o no. Con `n` negativo se retrocede igual (útil
    para avisar `n` días hábiles antes de una fecha). Con `n == 0` se devuelve
    el propio día, hábil o no.
    """
    dia = _fecha_en_bogota(fecha)
    paso = timedelta(days=1 if n >= 0 else -1)
    restantes = abs(n)
    while restantes:
        dia += paso
        if es_dia_habil(dia):
            restantes -= 1
    return dia

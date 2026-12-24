"""Lectura de un Excel o una lista pegada para cargar varios procesos a la vez.

Dos pasos: aquí se **lee y se propone** (sin escribir nada) y, cuando la persona
confirma, `crear_varios` guarda. Nada se descarta en silencio: una fila que
parece un proceso y no trae un radicado de 23 dígitos sale con su motivo.

El Excel de un abogado no es una tabla limpia. Se admiten las dos formas vistas
en el piloto:

- **por filas**: un radicado por fila, con o sin encabezados, a veces numerado
  («4.  11001…») y separado por títulos («Procesos civiles»);
- **por bloques**: una ficha de varias líneas por proceso (juzgado, referencia,
  demandante, demandado), separadas por filas en blanco.

Nunca se adivina ni se completa un radicado: o hay 23 dígitos exactos o no. Un
radicado que Excel guardó como número ya perdió los últimos dígitos y se avisa.

El tipo de proceso sale del propio radicado (entidad y especialidad, posiciones
6 a 9) y, si no alcanza, del título de la sección. Es una propuesta que la
persona corrige antes de guardar.
"""
import io
import re
import unicodedata
import uuid
import warnings
import zipfile
from collections import Counter
from dataclasses import dataclass

import openpyxl
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.expediente import Expediente, Seguimiento, TipoIdentificador, TipoProceso
from app.schemas.expediente import ExpedienteCrear
from app.schemas.importacion import (
    EstadoItem,
    ImportarRequest,
    ImportarResponse,
    ItemVistaPrevia,
    Omitido,
    VistaPreviaResponse,
)
from app.services import expedientes

MAX_BYTES_EXCEL = 30 * 1024 * 1024  # el del piloto pesa 21 MB por imágenes pegadas
MAX_XML_DESCOMPRIMIDO = 80 * 1024 * 1024
MAX_FILAS = 3000
MAX_COLUMNAS = 30

_LARGO_RADICADO = 23
# Menos dígitos que esto no es un intento de radicado (un número de juzgado, un año).
_DIGITOS_SOSPECHA = 10

_SEPARADORES = re.compile(r"[\s\-–—./\u200b\ufeff]")
_NUMERACION = re.compile(r"^\s*[0-9]{1,3}\s*[.)\-]\s+")
_SECCIONES = {
    "PROCESOS CIVILES": TipoProceso.CIVIL,
    "PROCESO CIVIL": TipoProceso.CIVIL,
    "PROCESOS ADMINISTRATIVOS": TipoProceso.ADMINISTRATIVO,
    "PROCESO ADMINISTRATIVO": TipoProceso.ADMINISTRATIVO,
    "PROCESOS LABORALES": TipoProceso.LABORAL,
    "PROCESO LABORAL": TipoProceso.LABORAL,
}
_CONTRALORIA = "CONTRALORIA"
_JUZGADO = ("JUZGADO", "JUEZ", "TRIBUNAL")
_PARTE = ("DEMANDANTE", "DEMANDADO", "DDO", "DTE", "ACREEDOR", "DEUDOR")

Fila = tuple[int, list]


class ArchivoInvalido(Exception):
    """El mensaje es para la persona que subió el archivo."""


@dataclass
class Leido:
    fila: int
    texto: str
    identificador: str | None = None
    motivo: str | None = None
    tipo_proceso: TipoProceso | None = None
    juzgado: str | None = None
    partes: str | None = None
    ultima_actuacion: str | None = None


# -- texto de una celda ------------------------------------------------------------


def _normalizar(texto: str) -> str:
    plano = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return " ".join(plano.upper().split())


def _texto(celda) -> str:
    # Postgres no admite NUL en un texto.
    return "" if celda is None else str(celda).replace("\x00", "").strip()


def _es_numero(celda) -> bool:
    return isinstance(celda, (int, float)) and not isinstance(celda, bool)


def _digitos(celda) -> int:
    if _es_numero(celda):
        return len(str(abs(int(celda)))) if abs(celda) < 1e300 else 0
    return len(re.findall("[0-9]", _NUMERACION.sub("", _texto(celda))))


def radicados_en(texto: str) -> list[str]:
    """Radicados de exactamente 23 dígitos en un texto, sin repetir."""

    def _de_23(trozos) -> list[str]:
        tandas = [t for trozo in trozos for t in re.findall("[0-9]+", _SEPARADORES.sub("", trozo))]
        return list(dict.fromkeys(t for t in tandas if len(t) == _LARGO_RADICADO))

    # Primero palabra a palabra (dos radicados separados por un espacio no se
    # funden en uno de 46); si no, el radicado escrito por grupos «11001 31 03…».
    sin_numeracion = _NUMERACION.sub("", texto)
    return _de_23(texto.split()) or _de_23([sin_numeracion]) or _de_23([texto])


def _seccion(celda):
    texto = _normalizar(_texto(celda))
    return _CONTRALORIA if texto == _CONTRALORIA else _SECCIONES.get(texto)


def tipo_segun_radicado(radicado: str) -> TipoProceso | None:
    entidad, especialidad = radicado[5:7], radicado[7:9]
    if entidad in ("33", "23", "03"):  # juzgado y tribunal administrativo, Consejo de Estado
        return TipoProceso.ADMINISTRATIVO
    if especialidad == "05":
        return TipoProceso.LABORAL
    if especialidad == "03" or (entidad, especialidad) == ("41", "89"):
        return TipoProceso.CIVIL
    return None


def _motivo_sin_radicado(celdas: list, seccion) -> str:
    if any(_es_numero(c) and _digitos(c) >= 16 for c in celdas):
        return (
            "Excel guardó este radicado como número y perdió los últimos dígitos. "
            "Escríbelo como texto en la celda, o pégalo en la lista."
        )
    if seccion == _CONTRALORIA:
        return "Es un proceso de Contraloría: créalo desde «Nuevo proceso»."
    n = max((_digitos(c) for c in celdas), default=0)
    if n >= _DIGITOS_SOSPECHA:
        return f"El radicado debe tener 23 dígitos y aquí hay {n}."
    return "No trae un radicado de 23 dígitos."


# -- filas -> procesos ---------------------------------------------------------------


def _completar(leido: Leido, celdas: list, seccion) -> Leido:
    """Juzgado, partes y asunto según cómo empieza cada celda."""
    partes = []
    for celda in celdas:
        texto = _texto(celda)
        inicio = _normalizar(texto)
        if inicio.startswith(_JUZGADO) and leido.juzgado is None:
            leido.juzgado = texto[:255]
        elif inicio.startswith(_PARTE):
            partes.append(texto)
        elif inicio.startswith("ASUNTO") and leido.ultima_actuacion is None:
            leido.ultima_actuacion = texto[:10_000]
    if partes and leido.partes is None:
        leido.partes = "\n".join(partes)[:10_000]
    if leido.identificador:
        tipo = tipo_segun_radicado(leido.identificador)
        leido.tipo_proceso = tipo or (seccion if isinstance(seccion, TipoProceso) else None)
    else:
        leido.motivo = _motivo_sin_radicado(celdas, seccion)
    return leido


def _primer_radicado(celdas: list) -> tuple[int, str] | None:
    """La primera celda de la fila que trae radicado: las de la derecha son
    notas, y pueden citar el radicado de otro proceso."""
    for columna, celda in enumerate(celdas):
        if not _es_numero(celda):
            encontrados = radicados_en(_texto(celda))
            if encontrados:
                return columna, encontrados[0]
    return None


def _encabezados(celdas: list) -> dict[str, int]:
    columnas: dict[str, int] = {}
    for i, celda in enumerate(celdas):
        nombre = _normalizar(_texto(celda))
        for clave in ("JUZGADO", "DESPACHO", "PARTES", "DEMANDANTE", "DEMANDADO"):
            if nombre.startswith(clave) and len(nombre) <= 30:
                columnas.setdefault(clave, i)
    return columnas


def _leer_por_filas(filas: list[Fila]) -> list[Leido]:
    hallados = {n: _primer_radicado(celdas) for n, celdas in filas}
    columnas = Counter(h[0] for h in hallados.values() if h)
    columna = columnas.most_common(1)[0][0] if columnas else 0
    primera = min((n for n, h in hallados.items() if h), default=None)
    encabezados: dict[str, int] = {}
    seccion = None
    leidos: list[Leido] = []

    for n, celdas in filas:
        nueva = next((s for s in map(_seccion, celdas) if s is not None), None)
        if nueva is not None and hallados[n] is None:
            seccion = nueva
            continue
        if hallados[n] is None:
            celda = celdas[columna] if columna < len(celdas) else None
            es_titulo = primera is None or n < primera
            if es_titulo and _digitos(celda) < _DIGITOS_SOSPECHA:
                encabezados = _encabezados(celdas) or encabezados
                continue
            if not _texto(celda):
                continue  # notas sueltas debajo de un proceso
            leido = Leido(n, _texto(celda)[:120])
            leido.motivo = _motivo_sin_radicado([celda], seccion)
            leidos.append(leido)
            continue

        def _de(clave: str) -> str:
            i = encabezados.get(clave)
            return _texto(celdas[i]) if i is not None and i < len(celdas) else ""

        leido = Leido(n, _texto(celdas[hallados[n][0]])[:120], hallados[n][1])
        leido.juzgado = (_de("JUZGADO") or _de("DESPACHO"))[:255] or None
        nombres = [f"{c.capitalize()}: {_de(c)}" for c in ("DEMANDANTE", "DEMANDADO") if _de(c)]
        leido.partes = (_de("PARTES") or "\n".join(nombres))[:10_000] or None
        leidos.append(_completar(leido, celdas, seccion))
    return leidos


def _leer_por_bloques(filas: list[Fila]) -> list[Leido]:
    leidos: list[Leido] = []
    seccion = None
    bloque: list[Fila] = []

    def _cerrar() -> None:
        if bloque:
            celdas = [c for _, fila in bloque for c in fila if _texto(c)]
            radicado = next(
                (r for c in celdas if not _es_numero(c) for r in radicados_en(_texto(c))), None
            )
            extracto = " · ".join(_texto(c) for c in celdas[:3])[:120]
            leidos.append(_completar(Leido(bloque[0][0], extracto, radicado), celdas, seccion))
        bloque.clear()

    anterior = None
    for n, celdas in filas:
        if anterior is not None and n > anterior + 1:
            _cerrar()
        anterior = n
        nueva = next((s for s in map(_seccion, celdas) if s is not None), None)
        if nueva is not None:
            _cerrar()
            seccion = nueva
            continue
        bloque.append((n, celdas))
    _cerrar()
    return leidos


def _es_por_filas(filas: list[Fila]) -> bool:
    """Dos radicados distintos en filas seguidas (sin una en blanco en medio)."""
    anterior: tuple[int, str] | None = None
    ultima = None
    for n, celdas in filas:
        if ultima is not None and n > ultima + 1:
            anterior = None
        ultima = n
        hallado = _primer_radicado(celdas)
        if hallado:
            if anterior and anterior[1] != hallado[1]:
                return True
            anterior = (n, hallado[1])
    return False


# -- entradas ------------------------------------------------------------------------


def leer_texto(texto: str) -> list[Leido]:
    filas: list[Fila] = []
    for n, linea in enumerate(texto.splitlines(), start=1):
        if not linea.strip():
            continue
        trozos = [t for t in re.split(r"[,;]", linea) if t.strip()]
        varios = sum(bool(radicados_en(t)) for t in trozos) > 1
        for trozo in trozos if varios else [linea]:
            sueltos = radicados_en(trozo)
            if len(sueltos) > 1:
                filas += [(n, [r]) for r in sueltos]
            else:
                filas.append((n, trozo.split("\t")))
    if len(filas) > MAX_FILAS:
        raise ArchivoInvalido(f"La lista tiene más de {MAX_FILAS} líneas. Divídela en partes.")
    # Varias entradas pueden compartir línea: se leen con un número interno único.
    lineas = [n for n, _ in filas]
    leidos = _leer_por_filas([(i, celdas) for i, (_, celdas) in enumerate(filas)])
    for leido in leidos:
        leido.fila = lineas[leido.fila]
    return leidos


def leer_excel(contenido: bytes, hoja: str | None = None) -> tuple[list[str], str, list[Leido]]:
    """(nombres de hojas, hoja leída, procesos). Por defecto, la primera hoja."""
    if contenido[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ArchivoInvalido(
            "Este archivo es de un Excel antiguo (.xls) o tiene contraseña. "
            "Guárdalo como .xlsx sin contraseña y vuelve a subirlo."
        )
    try:
        with zipfile.ZipFile(io.BytesIO(contenido)) as z:
            xml = sum(i.file_size for i in z.infolist() if not i.filename.startswith("xl/media/"))
        if xml > MAX_XML_DESCOMPRIMIDO:
            raise ArchivoInvalido("El archivo tiene demasiados datos. Copia solo la hoja que necesitas.")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # avisos de fechas raras del archivo
            libro = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
            try:
                hojas = [h.title for h in libro.worksheets]
                if not hojas:
                    raise ArchivoInvalido("El archivo no tiene ninguna hoja con datos.")
                if hoja is not None and hoja not in hojas:
                    raise ArchivoInvalido("Esa hoja ya no está en el archivo.")
                nombre = hoja if hoja is not None else hojas[0]
                activa = next(h for h in libro.worksheets if h.title == nombre)
                activa.reset_dimensions()  # la dimensión declarada puede mentir
                filas = [
                    (n, list(celdas))
                    for n, celdas in enumerate(
                        activa.iter_rows(
                            max_row=MAX_FILAS + 1, max_col=MAX_COLUMNAS, values_only=True
                        ),
                        start=1,
                    )
                    if any(_texto(c) for c in celdas)
                ]
            finally:
                libro.close()
    except ArchivoInvalido:
        raise
    except Exception as error:  # noqa: BLE001 — cualquier archivo que no se deje leer
        raise ArchivoInvalido("No se pudo leer el archivo. ¿Es un Excel .xlsx?") from error
    if filas and filas[-1][0] > MAX_FILAS:
        raise ArchivoInvalido(f"La hoja tiene más de {MAX_FILAS} filas. Divídela en partes.")
    leer = _leer_por_filas if _es_por_filas(filas) else _leer_por_bloques
    return hojas, nombre, leer(filas)


# -- contra la base ------------------------------------------------------------------


def _existentes(db: Session, organizacion_id: uuid.UUID, radicados: list[str]) -> dict[str, bool]:
    """identificador -> activo, de los que ya están en la organización."""
    if not radicados:
        return {}
    return dict(
        db.query(Expediente.identificador, Expediente.activo)
        .filter(
            Expediente.organizacion_id == organizacion_id,
            Expediente.identificador.in_(radicados),
        )
        .all()
    )


def vista_previa(
    db: Session,
    organizacion_id: uuid.UUID,
    leidos: list[Leido],
    *,
    hojas: list[str] | None = None,
    hoja: str | None = None,
) -> VistaPreviaResponse:
    existentes = _existentes(db, organizacion_id, [x.identificador for x in leidos if x.identificador])
    vistos: set[str] = set()
    items = []
    for leido in leidos:
        motivo = leido.motivo
        if leido.identificador is None:
            estado = EstadoItem.SIN_RADICADO
        elif leido.identificador in vistos:
            estado, motivo = EstadoItem.REPETIDO, "Está más de una vez en lo que subiste."
        elif leido.identificador in existentes:
            estado = EstadoItem.YA_EXISTE
            motivo = (
                "Ya está cargado."
                if existentes[leido.identificador]
                else "Ya está cargado, pero archivado."
            )
        else:
            estado = EstadoItem.NUEVO
        if leido.identificador:
            vistos.add(leido.identificador)
        items.append(
            ItemVistaPrevia(
                fila=leido.fila,
                texto=leido.texto,
                identificador=leido.identificador,
                estado=estado,
                motivo=motivo,
                tipo_proceso=leido.tipo_proceso,
                juzgado=leido.juzgado,
                partes=leido.partes,
                ultima_actuacion_al_importar=leido.ultima_actuacion,
            )
        )
    return VistaPreviaResponse(
        hojas=hojas or [],
        hoja=hoja,
        items=items,
        nuevos=sum(i.estado == EstadoItem.NUEVO for i in items),
    )


def crear_varios(
    db: Session, organizacion_id: uuid.UUID, usuario_id: uuid.UUID, datos: ImportarRequest
) -> ImportarResponse:
    """Guarda lo confirmado en una sola transacción. No confía en la vista
    previa: entre una y otra alguien pudo cargar el mismo radicado, y ese se
    omite con su motivo en vez de tumbar la carga entera."""
    expedientes.validar_responsable(db, organizacion_id, datos.responsable_usuario_id)
    existentes = _existentes(db, organizacion_id, [i.identificador for i in datos.items])
    omitidos: list[Omitido] = []
    creados = 0
    for item in datos.items:
        if item.identificador in existentes:
            omitidos.append(Omitido(identificador=item.identificador, motivo="Ya estaba cargado."))
            continue
        payload = ExpedienteCrear(
            **item.model_dump(),
            tipo_identificador=TipoIdentificador.RADICADO_UNIFICADO,
            seguimiento=Seguimiento.AUTOMATICO,
            responsable_usuario_id=datos.responsable_usuario_id,
        )
        try:
            with db.begin_nested():
                expedientes.agregar(
                    db, organizacion_id, usuario_id, payload, {"origen": "carga_desde_panel"}
                )
        except IntegrityError as error:
            if getattr(error.orig, "sqlstate", None) != "23505":
                raise
            omitidos.append(Omitido(identificador=item.identificador, motivo="Ya estaba cargado."))
            continue
        existentes[item.identificador] = True
        creados += 1
    db.commit()
    return ImportarResponse(creados=creados, omitidos=omitidos)

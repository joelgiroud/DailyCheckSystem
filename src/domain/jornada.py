"""
Reglas puras de secuencia diaria y cálculo de jornada laboral (MVP).

Centraliza la máquina de estados diaria, la conversión UTC <-> zona local,
los rangos semiabiertos, los cortes quincenales y la costura de turnos
(ReglaJornada) y proyección combinada (EventoJornada) para C9 sin importar
src/config/settings.py ni dependencias de infraestructura.
"""

import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.domain.marcaje import (
    TIPO_ENTRADA,
    TIPO_SALIDA,
    TIPOS_MARCAJE_MVP,
    Marcaje,
    normalizar_m_type,
)


class EstadoDiaMarcaje(str, Enum):
    """Estado de la secuencia diaria de marcajes MVP para un empleado."""

    SIN_INICIO = "sin_inicio"
    EN_JORNADA = "en_jornada"
    COMPLETO = "completo"
    INCONSISTENTE = "inconsistente"


class EstadoAsistencia(str, Enum):
    """Clasificación diaria de asistencia respecto a ReglaJornada."""

    PUNTUAL = "puntual"
    RETARDO = "retardo"
    FALTA = "falta"
    SIN_ENTRADA = "sin_entrada"
    NO_LABORABLE = "no_laborable"
    PENDIENTE = "pendiente"


class EventoMarcajeLike(Protocol):
    """Contrato estructural mínimo compartido por Marcaje y EventoJornada."""

    m_type: str
    m_time: datetime


def _validar_id_positivo(valor: int, campo: str) -> None:
    """Exige un entero mayor o igual a 1 descartando booleanos."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El campo ({campo}) debe ser un entero mayor o igual a 1."
        )


def _validar_entero_no_negativo(valor: int, campo: str) -> None:
    """Exige un entero mayor o igual a 0 descartando booleanos."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 0:
        raise ValueError(
            f"El campo ({campo}) debe ser un entero mayor o igual a 0."
        )


def _validar_fecha_pura(valor: date, campo: str) -> None:
    """Exige una instancia de date y rechaza datetime para evitar sesgos UTC."""
    if isinstance(valor, datetime) or not isinstance(valor, date):
        raise TypeError(f"El parámetro {campo} debe ser una instancia de date.")


def _normalizar_instante_utc(valor: datetime, campo: str) -> datetime:
    """Exige datetime con zona horaria (aware) y lo normaliza a UTC."""
    if not isinstance(valor, datetime):
        raise TypeError(
            f"El campo ({campo}) debe ser una instancia de datetime."
        )
    if valor.tzinfo is None or valor.utcoffset() is None:
        raise ValueError(
            f"El campo ({campo}) debe tener zona horaria (aware)."
        )
    return valor.astimezone(timezone.utc)


def _validar_zona_horaria(timezone_nombre: str) -> tuple[str, ZoneInfo]:
    """Valida el identificador IANA mediante stdlib zoneinfo/tzdata."""
    if not isinstance(timezone_nombre, str) or not timezone_nombre.strip():
        raise ValueError("La zona horaria debe ser texto no vacío.")

    nombre_limpio = timezone_nombre.strip()
    try:
        return nombre_limpio, ZoneInfo(nombre_limpio)
    except ZoneInfoNotFoundError:
        raise ValueError(
            f"Zona horaria inválida o no disponible: {nombre_limpio}."
        ) from None


def _validar_cortes_quincenales(
    cortes: tuple[tuple[int, int | None], ...],
) -> None:
    """Valida rangos de corte mensual ordenados y sin solapamiento."""
    if not isinstance(cortes, tuple) or not cortes:
        raise ValueError(
            "cortes_quincenales debe ser una tupla no vacía de rangos."
        )

    normalizados: list[tuple[int, int | None]] = []
    for item in cortes:
        if not isinstance(item, tuple) or len(item) != 2:
            raise ValueError(
                "Cada corte quincenal debe ser una tupla (dia_inicio, dia_fin)."
            )
        dia_inicio, dia_fin = item
        if (
            isinstance(dia_inicio, bool)
            or not isinstance(dia_inicio, int)
            or not (1 <= dia_inicio <= 31)
        ):
            raise ValueError(
                "El día inicial de cada corte debe ser un entero entre 1 y 31."
            )
        if dia_fin is not None:
            if (
                isinstance(dia_fin, bool)
                or not isinstance(dia_fin, int)
                or not (1 <= dia_fin <= 31)
            ):
                raise ValueError(
                    "El día final de cada corte debe ser un entero entre 1 y "
                    "31 o None."
                )
            if dia_inicio > dia_fin:
                raise ValueError(
                    "El día inicial de un corte no puede superar al día final."
                )
        normalizados.append((dia_inicio, dia_fin))

    ordenados = sorted(normalizados, key=lambda rango: rango[0])
    for (_, fin_actual), (inicio_siguiente, _) in zip(ordenados, ordenados[1:]):
        if fin_actual is None or fin_actual >= inicio_siguiente:
            raise ValueError(
                "Los cortes quincenales no deben solaparse entre sí."
            )


@dataclass(frozen=True)
class ReglaJornada:
    """
    Configuración pura de turno alineada con las constantes MVP de settings.py.

    Actúa como costura de dominio para sustituir estos defaults por turnos
    versionados en base de datos sin reescribir CalculadorJornada.
    """

    timezone: str = "America/Mexico_City"
    hora_entrada_base: time = time(9, 0)
    tolerancia_minutos: int = 15
    dias_habiles: tuple[int, ...] = (0, 1, 2, 3, 4)
    cortes_quincenales: tuple[tuple[int, int | None], ...] = (
        (1, 15),
        (16, None),
    )

    def __post_init__(self) -> None:
        """Valida la consistencia de zona horaria, horario, días y cortes."""
        nombre_zona, _ = _validar_zona_horaria(self.timezone)
        object.__setattr__(self, "timezone", nombre_zona)

        if not isinstance(self.hora_entrada_base, time):
            raise TypeError(
                "hora_entrada_base debe ser una instancia de datetime.time."
            )
        if self.hora_entrada_base.tzinfo is not None:
            raise ValueError(
                "hora_entrada_base debe expresarse como hora local sin zona "
                "(naive)."
            )

        _validar_entero_no_negativo(
            self.tolerancia_minutos,
            "tolerancia_minutos",
        )

        if not isinstance(self.dias_habiles, tuple) or not self.dias_habiles:
            raise ValueError(
                "dias_habiles debe ser una tupla no vacía de enteros 0..6."
            )
        vistos: set[int] = set()
        for dia in self.dias_habiles:
            if (
                isinstance(dia, bool)
                or not isinstance(dia, int)
                or not (0 <= dia <= 6)
            ):
                raise ValueError(
                    "Cada elemento de dias_habiles debe ser un entero entre "
                    "0 (lunes) y 6 (domingo)."
                )
            if dia in vistos:
                raise ValueError("dias_habiles no debe contener duplicados.")
            vistos.add(dia)

        _validar_cortes_quincenales(self.cortes_quincenales)

    @property
    def zona(self) -> ZoneInfo:
        """Devuelve la instancia ZoneInfo correspondiente a la regla."""
        return ZoneInfo(self.timezone)


@dataclass(frozen=True)
class EventoJornada:
    """
    Evento efectivo desacoplado para proyección de jornada (costura C9).

    Permite alimentar CalculadorJornada con Marcajes crudos y, desde C9,
    combinarlos con Solicitudes_marcaje aprobadas (incluidos olvidos).
    """

    m_type: str
    m_time: datetime
    origen: str = "marcaje"
    m_id: int | None = None
    solicitud_id: int | None = None

    def __post_init__(self) -> None:
        """Normaliza m_type, m_time (UTC) y metadatos de trazabilidad."""
        object.__setattr__(self, "m_type", normalizar_m_type(self.m_type))
        object.__setattr__(
            self,
            "m_time",
            _normalizar_instante_utc(self.m_time, "m_time"),
        )

        if not isinstance(self.origen, str) or not self.origen.strip():
            raise ValueError("El campo (origen) debe ser texto no vacío.")
        object.__setattr__(self, "origen", self.origen.strip())

        if self.m_id is not None:
            _validar_id_positivo(self.m_id, "m_id")
        if self.solicitud_id is not None:
            _validar_id_positivo(self.solicitud_id, "solicitud_id")


def evento_desde_marcaje(marcaje: Marcaje) -> EventoJornada:
    """Adapta una entidad Marcaje al contrato desacoplado EventoJornada."""
    if not isinstance(marcaje, Marcaje):
        raise TypeError("Se esperaba una instancia de Marcaje.")
    return EventoJornada(
        m_type=marcaje.m_type,
        m_time=marcaje.m_time,
        origen="marcaje",
        m_id=marcaje.m_id,
    )


@dataclass(frozen=True)
class ResultadoTransicionDiaria:
    """Resultado de validar una transición en la máquina de estados diaria."""

    permitido: bool
    estado_actual: EstadoDiaMarcaje
    estado_resultante: EstadoDiaMarcaje | None
    motivo: str | None


@dataclass(frozen=True)
class CorteQuincenal:
    """Límite inclusivo [inicio, fin] de un corte mensual/quincenal."""

    inicio: date
    fin: date
    indice: int


@dataclass(frozen=True)
class JornadaDiaria:
    """Resumen calculado para una fecha calendario local específica."""

    fecha: date
    es_dia_habil: bool
    estado_marcaje: EstadoDiaMarcaje
    clasificacion: EstadoAsistencia
    primera_entrada: datetime | None
    ultima_salida: datetime | None
    duracion_bruta: timedelta | None
    jornada_completa: bool
    requiere_revision: bool
    eventos: tuple[EventoJornada, ...]


@dataclass(frozen=True)
class ResumenPeriodo:
    """
    Totales agregados sobre un intervalo de fechas calendario locales.

    incompletas cuenta días en estado EN_JORNADA (solo "entrada");
    requieren_revision cuenta días con requiere_revision=True (EN_JORNADA
    o INCONSISTENTE).
    """

    desde: date
    hasta: date
    dias: tuple[JornadaDiaria, ...]
    dias_habiles: int
    puntuales: int
    retardos: int
    faltas: int
    sin_entrada: int
    no_laborables: int
    pendientes: int
    incompletas: int
    requieren_revision: int
    total_duracion_bruta: timedelta


def _extraer_eventos_mvp_ordenados(
    eventos: Sequence[EventoMarcajeLike],
) -> list[tuple[str, datetime]]:
    """
    Normaliza, ignora tipos futuros fuera del MVP y ordena cronológicamente.
    """
    relevantes: list[tuple[int, str, datetime]] = []
    for idx, evento in enumerate(eventos):
        tipo = normalizar_m_type(evento.m_type)
        instante_utc = _normalizar_instante_utc(evento.m_time, "m_time")
        if tipo in TIPOS_MARCAJE_MVP:
            relevantes.append((idx, tipo, instante_utc))
    relevantes.sort(key=lambda item: (item[2], item[0]))
    return [(tipo, instante) for _, tipo, instante in relevantes]


def _normalizar_a_evento_jornada(
    evento: EventoMarcajeLike,
) -> EventoJornada:
    """Convierte Marcaje o EventoMarcajeLike en EventoJornada."""
    if isinstance(evento, EventoJornada):
        return evento
    if isinstance(evento, Marcaje):
        return evento_desde_marcaje(evento)
    return EventoJornada(
        m_type=evento.m_type,
        m_time=evento.m_time,
        origen="externo",
    )


def determinar_estado_dia(
    eventos: Sequence[EventoMarcajeLike],
) -> EstadoDiaMarcaje:
    """
    Determina el estado diario MVP ignorando tipos futuros (p. ej. comida).

    Regla estricta:
    - 0 eventos MVP -> SIN_INICIO.
    - 1 entrada, 0 salidas -> EN_JORNADA.
    - 1 entrada, 1 salida con salida >= entrada -> COMPLETO.
    - Cualquier otra combinación -> INCONSISTENTE.
    """
    relevantes = _extraer_eventos_mvp_ordenados(eventos)
    if not relevantes:
        return EstadoDiaMarcaje.SIN_INICIO

    entradas = [
        instante for tipo, instante in relevantes if tipo == TIPO_ENTRADA
    ]
    salidas = [
        instante for tipo, instante in relevantes if tipo == TIPO_SALIDA
    ]

    if len(entradas) == 1 and len(salidas) == 0:
        return EstadoDiaMarcaje.EN_JORNADA
    if (
        len(entradas) == 1
        and len(salidas) == 1
        and salidas[0] >= entradas[0]
    ):
        return EstadoDiaMarcaje.COMPLETO
    return EstadoDiaMarcaje.INCONSISTENTE


def validar_transicion_diaria(
    eventos: Sequence[EventoMarcajeLike],
    nuevo_m_type: str,
) -> ResultadoTransicionDiaria:
    """
    Evalúa si nuevo_m_type procede según la máquina de estados diaria MVP.

    No modifica ni autocierra días previos; los tipos futuros presentes en
    eventos se ignoran defensivamente.
    """
    tipo_norm = normalizar_m_type(nuevo_m_type)
    if tipo_norm not in TIPOS_MARCAJE_MVP:
        raise ValueError(
            f"El tipo de marcaje '{tipo_norm}' no está soportado en el MVP."
        )

    estado_actual = determinar_estado_dia(eventos)

    if estado_actual is EstadoDiaMarcaje.SIN_INICIO:
        if tipo_norm == TIPO_ENTRADA:
            return ResultadoTransicionDiaria(
                permitido=True,
                estado_actual=estado_actual,
                estado_resultante=EstadoDiaMarcaje.EN_JORNADA,
                motivo=None,
            )
        return ResultadoTransicionDiaria(
            permitido=False,
            estado_actual=estado_actual,
            estado_resultante=None,
            motivo=(
                "No es posible registrar una salida sin una entrada previa "
                "en el día."
            ),
        )

    if estado_actual is EstadoDiaMarcaje.EN_JORNADA:
        if tipo_norm == TIPO_SALIDA:
            return ResultadoTransicionDiaria(
                permitido=True,
                estado_actual=estado_actual,
                estado_resultante=EstadoDiaMarcaje.COMPLETO,
                motivo=None,
            )
        return ResultadoTransicionDiaria(
            permitido=False,
            estado_actual=estado_actual,
            estado_resultante=None,
            motivo="Ya existe una entrada registrada para este día.",
        )

    if estado_actual is EstadoDiaMarcaje.COMPLETO:
        return ResultadoTransicionDiaria(
            permitido=False,
            estado_actual=estado_actual,
            estado_resultante=None,
            motivo=(
                "La jornada del día ya está completa; no se permiten más "
                "marcajes."
            ),
        )

    return ResultadoTransicionDiaria(
        permitido=False,
        estado_actual=estado_actual,
        estado_resultante=None,
        motivo=(
            "La secuencia de marcajes del día es inconsistente y requiere "
            "revisión."
        ),
    )


def rango_utc_para_fecha(
    fecha_local: date,
    timezone_nombre: str,
) -> tuple[datetime, datetime]:
    """
    Devuelve el intervalo semiabierto [00:00 local, +1d 00:00 local) en UTC.
    """
    _validar_fecha_pura(fecha_local, "fecha_local")
    _, zona = _validar_zona_horaria(timezone_nombre)

    inicio_local = datetime.combine(fecha_local, time(0, 0), tzinfo=zona)
    fin_local = datetime.combine(
        fecha_local + timedelta(days=1),
        time(0, 0),
        tzinfo=zona,
    )
    return (
        inicio_local.astimezone(timezone.utc),
        fin_local.astimezone(timezone.utc),
    )


def rango_utc_para_fechas(
    desde: date,
    hasta: date,
    regla: ReglaJornada,
) -> tuple[datetime, datetime]:
    """
    Devuelve [desde 00:00 local, hasta+1d 00:00 local) en UTC para un rango.
    """
    _validar_fecha_pura(desde, "desde")
    _validar_fecha_pura(hasta, "hasta")
    if not isinstance(regla, ReglaJornada):
        raise TypeError("regla debe ser una instancia de ReglaJornada.")
    if desde > hasta:
        raise ValueError(
            "La fecha inicial (desde) no puede ser posterior a hasta."
        )

    inicio_utc, _ = rango_utc_para_fecha(desde, regla.timezone)
    _, fin_utc = rango_utc_para_fecha(hasta, regla.timezone)
    return inicio_utc, fin_utc


class CalculadorJornada:
    """
    Servicio puro de cálculo diario y por periodo a partir de eventos UTC.
    """

    def __init__(self, regla: ReglaJornada | None = None) -> None:
        if regla is None:
            self.regla = ReglaJornada()
        elif isinstance(regla, ReglaJornada):
            self.regla = regla
        else:
            raise TypeError(
                "regla debe ser una instancia de ReglaJornada o None."
            )
        self._zona = self.regla.zona

    def obtener_corte_quincenal(self, fecha: date) -> CorteQuincenal:
        """
        Determina el corte mensual que contiene a fecha.

        Resuelve None como el último día natural del mes mediante monthrange
        (incluye febrero 28/29 y meses de 30/31 días).
        """
        _validar_fecha_pura(fecha, "fecha")
        ultimo_dia_mes = calendar.monthrange(fecha.year, fecha.month)[1]

        for indice, (dia_inicio, dia_fin) in enumerate(
            self.regla.cortes_quincenales,
            start=1,
        ):
            if dia_inicio > ultimo_dia_mes:
                continue
            fin_efectivo = (
                ultimo_dia_mes
                if dia_fin is None
                else min(dia_fin, ultimo_dia_mes)
            )
            if dia_inicio <= fecha.day <= fin_efectivo:
                return CorteQuincenal(
                    inicio=date(fecha.year, fecha.month, dia_inicio),
                    fin=date(fecha.year, fecha.month, fin_efectivo),
                    indice=indice,
                )

        raise ValueError(
            "Ningún corte configurado en ReglaJornada cubre la fecha indicada."
        )

    def calcular_dia(
        self,
        fecha: date,
        eventos: Sequence[EventoMarcajeLike],
        *,
        fecha_referencia: date | None = None,
    ) -> JornadaDiaria:
        """
        Calcula el estado, clasificación y duración bruta de un día local.

        Ignora tipos futuros fuera de TIPOS_MARCAJE_MVP y filtra eventos que
        no correspondan a fecha en la zona horaria de ReglaJornada.
        """
        _validar_fecha_pura(fecha, "fecha")
        if fecha_referencia is not None:
            _validar_fecha_pura(fecha_referencia, "fecha_referencia")

        filtrados: list[tuple[datetime, int, int, EventoJornada]] = []
        for idx, crudo in enumerate(eventos):
            ev = _normalizar_a_evento_jornada(crudo)
            if ev.m_type not in TIPOS_MARCAJE_MVP:
                continue
            if ev.m_time.astimezone(self._zona).date() != fecha:
                continue
            filtrados.append((ev.m_time, ev.m_id or 0, idx, ev))

        filtrados.sort(key=lambda item: (item[0], item[1], item[2]))
        eventos_dia = tuple(item[3] for item in filtrados)

        es_dia_habil = fecha.weekday() in self.regla.dias_habiles
        estado_marcaje = determinar_estado_dia(eventos_dia)

        entradas = [
            ev.m_time for ev in eventos_dia if ev.m_type == TIPO_ENTRADA
        ]
        salidas = [
            ev.m_time for ev in eventos_dia if ev.m_type == TIPO_SALIDA
        ]

        primera_entrada = entradas[0] if entradas else None
        ultima_salida = salidas[-1] if salidas else None
        jornada_completa = estado_marcaje is EstadoDiaMarcaje.COMPLETO
        duracion_bruta = (
            ultima_salida - primera_entrada
            if (
                jornada_completa
                and primera_entrada is not None
                and ultima_salida is not None
                and ultima_salida >= primera_entrada
            )
            else None
        )
        requiere_revision = estado_marcaje in (
            EstadoDiaMarcaje.EN_JORNADA,
            EstadoDiaMarcaje.INCONSISTENTE,
        )

        if not es_dia_habil:
            clasificacion = EstadoAsistencia.NO_LABORABLE
        elif estado_marcaje is EstadoDiaMarcaje.SIN_INICIO:
            if fecha_referencia is not None and fecha >= fecha_referencia:
                clasificacion = EstadoAsistencia.PENDIENTE
            else:
                clasificacion = EstadoAsistencia.FALTA
        elif primera_entrada is None:
            clasificacion = EstadoAsistencia.SIN_ENTRADA
        else:
            limite_local = datetime.combine(
                fecha,
                self.regla.hora_entrada_base,
                tzinfo=self._zona,
            ) + timedelta(minutes=self.regla.tolerancia_minutos)
            entrada_local = primera_entrada.astimezone(self._zona)
            clasificacion = (
                EstadoAsistencia.PUNTUAL
                if entrada_local <= limite_local
                else EstadoAsistencia.RETARDO
            )

        return JornadaDiaria(
            fecha=fecha,
            es_dia_habil=es_dia_habil,
            estado_marcaje=estado_marcaje,
            clasificacion=clasificacion,
            primera_entrada=primera_entrada,
            ultima_salida=ultima_salida,
            duracion_bruta=duracion_bruta,
            jornada_completa=jornada_completa,
            requiere_revision=requiere_revision,
            eventos=eventos_dia,
        )

    def calcular_periodo(
        self,
        desde: date,
        hasta: date,
        eventos: Sequence[EventoMarcajeLike],
        *,
        fecha_referencia: date | None = None,
    ) -> ResumenPeriodo:
        """
        Agrupa eventos por fecha local en [desde, hasta] y resume totales.
        """
        _validar_fecha_pura(desde, "desde")
        _validar_fecha_pura(hasta, "hasta")
        if desde > hasta:
            raise ValueError(
                "La fecha inicial (desde) no puede ser posterior a hasta."
            )
        if fecha_referencia is not None:
            _validar_fecha_pura(fecha_referencia, "fecha_referencia")

        por_fecha: dict[date, list[EventoJornada]] = {}
        for crudo in eventos:
            ev = _normalizar_a_evento_jornada(crudo)
            if ev.m_type not in TIPOS_MARCAJE_MVP:
                continue
            fecha_local = ev.m_time.astimezone(self._zona).date()
            if desde <= fecha_local <= hasta:
                por_fecha.setdefault(fecha_local, []).append(ev)

        dias_calculados: list[JornadaDiaria] = []
        actual = desde
        while actual <= hasta:
            dias_calculados.append(
                self.calcular_dia(
                    actual,
                    por_fecha.get(actual, ()),
                    fecha_referencia=fecha_referencia,
                )
            )
            actual += timedelta(days=1)

        dias_tupla = tuple(dias_calculados)
        total_duracion = sum(
            (
                dia.duracion_bruta
                for dia in dias_tupla
                if dia.duracion_bruta is not None
            ),
            timedelta(),
        )

        return ResumenPeriodo(
            desde=desde,
            hasta=hasta,
            dias=dias_tupla,
            dias_habiles=sum(1 for dia in dias_tupla if dia.es_dia_habil),
            puntuales=sum(
                1
                for dia in dias_tupla
                if dia.clasificacion is EstadoAsistencia.PUNTUAL
            ),
            retardos=sum(
                1
                for dia in dias_tupla
                if dia.clasificacion is EstadoAsistencia.RETARDO
            ),
            faltas=sum(
                1
                for dia in dias_tupla
                if dia.clasificacion is EstadoAsistencia.FALTA
            ),
            sin_entrada=sum(
                1
                for dia in dias_tupla
                if dia.clasificacion is EstadoAsistencia.SIN_ENTRADA
            ),
            no_laborables=sum(
                1
                for dia in dias_tupla
                if dia.clasificacion is EstadoAsistencia.NO_LABORABLE
            ),
            pendientes=sum(
                1
                for dia in dias_tupla
                if dia.clasificacion is EstadoAsistencia.PENDIENTE
            ),
            incompletas=sum(
                1
                for dia in dias_tupla
                if dia.estado_marcaje is EstadoDiaMarcaje.EN_JORNADA
            ),
            requieren_revision=sum(
                1 for dia in dias_tupla if dia.requiere_revision
            ),
            total_duracion_bruta=total_duracion,
        )
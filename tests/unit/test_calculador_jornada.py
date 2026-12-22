"""
Pruebas unitarias puras de CalculadorJornada, ReglaJornada, cortes
quincenales, tolerancia exacta y helpers de transición diaria.
"""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from src.domain.jornada import (
    CalculadorJornada,
    CorteQuincenal,
    EstadoAsistencia,
    EstadoDiaMarcaje,
    EventoJornada,
    ReglaJornada,
    determinar_estado_dia,
    evento_desde_marcaje,
    rango_utc_para_fecha,
    rango_utc_para_fechas,
    validar_transicion_diaria,
)
from src.domain.marcaje import TIPO_ENTRADA, TIPO_SALIDA, Marcaje

ZONA_CDMX = ZoneInfo("America/Mexico_City")


def _utc(
    anio: int,
    mes: int,
    dia: int,
    hora: int,
    minuto: int = 0,
    segundo: int = 0,
    microsegundo: int = 0,
) -> datetime:
    return datetime(
        anio,
        mes,
        dia,
        hora,
        minuto,
        segundo,
        microsegundo,
        tzinfo=ZONA_CDMX,
    ).astimezone(timezone.utc)


def test_regla_jornada_defaults_y_validaciones() -> None:
    regla = ReglaJornada()
    assert regla.timezone == "America/Mexico_City"
    assert regla.hora_entrada_base == time(9, 0)
    assert regla.tolerancia_minutos == 15
    assert regla.dias_habiles == (0, 1, 2, 3, 4)
    assert regla.cortes_quincenales == ((1, 15), (16, None))

    with pytest.raises(ValueError):
        ReglaJornada(timezone="Invalida/Zona")
    with pytest.raises(ValueError):
        ReglaJornada(hora_entrada_base=time(9, 0, tzinfo=timezone.utc))
    with pytest.raises(ValueError):
        ReglaJornada(tolerancia_minutos=-1)
    with pytest.raises(ValueError):
        ReglaJornada(tolerancia_minutos=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ReglaJornada(dias_habiles=())
    with pytest.raises(ValueError):
        ReglaJornada(dias_habiles=(0, 0))
    with pytest.raises(ValueError):
        ReglaJornada(dias_habiles=(0, 7))
    with pytest.raises(ValueError):
        ReglaJornada(cortes_quincenales=((1, 15), (15, None)))
    with pytest.raises(ValueError):
        ReglaJornada(cortes_quincenales=((1, None), (16, 30)))
    with pytest.raises(ValueError):
        ReglaJornada(cortes_quincenales=((15, 10),))


@pytest.mark.parametrize(
    ("hora_tuple", "esperado"),
    [
        ((9, 0, 0, 0), EstadoAsistencia.PUNTUAL),
        ((9, 14, 59, 999999), EstadoAsistencia.PUNTUAL),
        ((9, 15, 0, 0), EstadoAsistencia.PUNTUAL),
        ((9, 15, 0, 1), EstadoAsistencia.RETARDO),
        ((9, 30, 0, 0), EstadoAsistencia.RETARDO),
    ],
)
def test_tolerancia_exacta_15_minutos(
    hora_tuple: tuple[int, int, int, int],
    esperado: EstadoAsistencia,
) -> None:
    calc = CalculadorJornada()
    fecha = date(2026, 12, 21)  # lunes
    ev = EventoJornada(
        m_type=TIPO_ENTRADA,
        m_time=_utc(2026, 12, 21, *hora_tuple),
    )
    jornada = calc.calcular_dia(fecha, [ev])
    assert jornada.clasificacion is esperado
    assert jornada.estado_marcaje is EstadoDiaMarcaje.EN_JORNADA
    assert jornada.jornada_completa is False
    assert jornada.requiere_revision is True
    assert jornada.duracion_bruta is None


def test_rango_utc_y_agrupacion_cruce_nocturno_cdmx() -> None:
    regla = ReglaJornada()
    inicio, fin = rango_utc_para_fecha(date(2026, 12, 20), regla.timezone)
    assert inicio == datetime(2026, 12, 20, 6, 0, 0, tzinfo=timezone.utc)
    assert fin == datetime(2026, 12, 21, 6, 0, 0, tzinfo=timezone.utc)

    r_ini, r_fin = rango_utc_para_fechas(
        date(2026, 12, 20),
        date(2026, 12, 21),
        regla,
    )
    assert r_ini == datetime(2026, 12, 20, 6, 0, 0, tzinfo=timezone.utc)
    assert r_fin == datetime(2026, 12, 22, 6, 0, 0, tzinfo=timezone.utc)

    with pytest.raises(TypeError):
        rango_utc_para_fecha(
            datetime(2026, 12, 20, 9, 0),  # type: ignore[arg-type]
            regla.timezone,
        )
    with pytest.raises(ValueError):
        rango_utc_para_fechas(date(2026, 12, 21), date(2026, 12, 20), regla)

    # 2026-12-20 23:30-06:00 equivale a 2026-12-21 05:30Z, pero es día 20 local.
    entrada_nocturna = Marcaje(
        m_emp="E003",
        m_by="E003",
        m_type=TIPO_ENTRADA,
        m_time=datetime(2026, 12, 21, 5, 30, 0, tzinfo=timezone.utc),
    )
    calc = CalculadorJornada(regla)
    resumen = calc.calcular_periodo(
        date(2026, 12, 20),
        date(2026, 12, 21),
        [entrada_nocturna],
    )
    dia_20, dia_21 = resumen.dias
    assert len(dia_20.eventos) == 1
    assert dia_20.estado_marcaje is EstadoDiaMarcaje.EN_JORNADA
    assert dia_20.clasificacion is EstadoAsistencia.NO_LABORABLE
    assert dia_20.requiere_revision is True
    assert len(dia_21.eventos) == 0
    assert dia_21.clasificacion is EstadoAsistencia.FALTA


@pytest.mark.parametrize(
    ("fecha", "esperado"),
    [
        (date(2026, 2, 10), CorteQuincenal(date(2026, 2, 1), date(2026, 2, 15), 1)),
        (date(2026, 2, 20), CorteQuincenal(date(2026, 2, 16), date(2026, 2, 28), 2)),
        (date(2024, 2, 29), CorteQuincenal(date(2024, 2, 16), date(2024, 2, 29), 2)),
        (date(2026, 4, 30), CorteQuincenal(date(2026, 4, 16), date(2026, 4, 30), 2)),
        (date(2026, 12, 31), CorteQuincenal(date(2026, 12, 16), date(2026, 12, 31), 2)),
    ],
)
def test_cortes_quincenales_febrero_28_29_y_meses_30_31(
    fecha: date,
    esperado: CorteQuincenal,
) -> None:
    calc = CalculadorJornada()
    assert calc.obtener_corte_quincenal(fecha) == esperado


def test_periodo_fecha_referencia_fin_semana_incompletas_y_anomalas() -> None:
    calc = CalculadorJornada()
    # Semana lun 2026-12-14 a dom 2026-12-20; fecha_referencia = jue 2026-12-17.
    eventos = [
        # Lunes 14: puntual completo (8 h).
        Marcaje(
            m_emp="E003",
            m_by="E003",
            m_type=TIPO_ENTRADA,
            m_time=_utc(2026, 12, 14, 9, 0),
        ),
        Marcaje(
            m_emp="E003",
            m_by="E003",
            m_type=TIPO_SALIDA,
            m_time=_utc(2026, 12, 14, 17, 0),
        ),
        # Martes 15: retardo, solo entrada (incompleta -> requiere revisión).
        Marcaje(
            m_emp="E003",
            m_by="E003",
            m_type=TIPO_ENTRADA,
            m_time=_utc(2026, 12, 15, 9, 20),
        ),
        # Miércoles 16: salida sin entrada (anómala -> SIN_ENTRADA).
        EventoJornada(
            m_type=TIPO_SALIDA,
            m_time=_utc(2026, 12, 16, 18, 0),
            origen="solicitud",
            solicitud_id=5,
        ),
        # Sábado 19: evento no laborable completo (2 h).
        Marcaje(
            m_emp="E003",
            m_by="E003",
            m_type=TIPO_ENTRADA,
            m_time=_utc(2026, 12, 19, 10, 0),
        ),
        Marcaje(
            m_emp="E003",
            m_by="E003",
            m_type=TIPO_SALIDA,
            m_time=_utc(2026, 12, 19, 12, 0),
        ),
        # Tipos futuros ignorados en cálculo y estado.
        EventoJornada(
            m_type="comida_inicio",
            m_time=_utc(2026, 12, 14, 14, 0),
        ),
    ]

    resumen = calc.calcular_periodo(
        date(2026, 12, 14),
        date(2026, 12, 20),
        eventos,
        fecha_referencia=date(2026, 12, 17),
    )

    assert resumen.dias_habiles == 5
    assert resumen.puntuales == 1
    assert resumen.retardos == 1
    assert resumen.sin_entrada == 1
    assert resumen.faltas == 0
    assert resumen.pendientes == 2  # jue 17 y vie 18 (>= fecha_referencia)
    assert resumen.no_laborables == 2  # sáb 19 y dom 20
    assert resumen.incompletas == 1
    assert resumen.requieren_revision == 2
    assert resumen.total_duracion_bruta == timedelta(hours=10)

    # Sin fecha_referencia, jue 17 y vie 18 pasan a FALTA.
    resumen_sin_ref = calc.calcular_periodo(
        date(2026, 12, 14),
        date(2026, 12, 20),
        eventos,
    )
    assert resumen_sin_ref.faltas == 2
    assert resumen_sin_ref.pendientes == 0

    # "salida" anterior a "entrada" queda INCONSISTENTE sin duración.
    dia_invertido = calc.calcular_dia(
        date(2026, 12, 21),
        [
            EventoJornada(m_type=TIPO_SALIDA, m_time=_utc(2026, 12, 21, 8, 0)),
            EventoJornada(m_type=TIPO_ENTRADA, m_time=_utc(2026, 12, 21, 9, 0)),
        ],
    )
    assert dia_invertido.estado_marcaje is EstadoDiaMarcaje.INCONSISTENTE
    assert dia_invertido.duracion_bruta is None
    assert dia_invertido.requiere_revision is True


def test_regla_custom_costura_evento_jornada_y_helpers_transicion() -> None:
    regla_custom = ReglaJornada(
        timezone="UTC",
        hora_entrada_base=time(8, 0),
        tolerancia_minutos=0,
        dias_habiles=(0, 1, 2, 3, 4, 5),
        cortes_quincenales=((1, 10), (11, 20), (21, None)),
    )
    calc = CalculadorJornada(regla_custom)
    assert calc.obtener_corte_quincenal(date(2026, 12, 25)) == CorteQuincenal(
        date(2026, 12, 21),
        date(2026, 12, 31),
        3,
    )

    m_entr = Marcaje(
        m_emp="E003",
        m_by="E003",
        m_type=TIPO_ENTRADA,
        m_time=datetime(2026, 12, 19, 8, 0, 1, tzinfo=timezone.utc),
        m_id=10,
    )
    ev_entr = evento_desde_marcaje(m_entr)
    ev_sal = EventoJornada(
        m_type=TIPO_SALIDA,
        m_time=datetime(2026, 12, 19, 16, 0, 1, tzinfo=timezone.utc),
        origen="solicitud",
        solicitud_id=3,
    )
    ev_comida = EventoJornada(
        m_type="comida_fin",
        m_time=datetime(2026, 12, 19, 14, 0, 0, tzinfo=timezone.utc),
    )

    assert determinar_estado_dia([ev_comida]) is EstadoDiaMarcaje.SIN_INICIO
    assert validar_transicion_diaria([ev_comida], TIPO_ENTRADA).permitido is True
    assert validar_transicion_diaria([ev_comida], TIPO_SALIDA).permitido is False
    assert (
        validar_transicion_diaria([ev_entr, ev_comida], TIPO_SALIDA).permitido
        is True
    )
    assert (
        validar_transicion_diaria(
            [ev_entr, ev_sal, ev_comida],
            TIPO_ENTRADA,
        ).permitido
        is False
    )
    with pytest.raises(ValueError):
        validar_transicion_diaria([], "comida_inicio")

    jornada = calc.calcular_dia(
        date(2026, 12, 19),
        [ev_entr, ev_comida, ev_sal],
    )
    assert jornada.es_dia_habil is True
    assert jornada.clasificacion is EstadoAsistencia.RETARDO
    assert jornada.jornada_completa is True
    assert jornada.duracion_bruta == timedelta(hours=8)
    assert len(jornada.eventos) == 2
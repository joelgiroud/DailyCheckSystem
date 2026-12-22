"""
Proyección pura combinada de Marcajes crudos + Solicitudes_marcaje aprobadas.

Genera secuencias de EventoJornada consumibles directamente por
CalculadorJornada y por la costura obtener_eventos_dia de RegistrarMarcaje,
sin alterar ni duplicar filas en Marcajes.
"""

from collections.abc import Sequence
from datetime import datetime, timezone

from src.application.ports.marcajes import RepositorioMarcajes
from src.application.ports.solicitudes_marcaje import (
    RepositorioSolicitudesMarcaje,
)
from src.domain.jornada import EventoJornada, evento_desde_marcaje
from src.domain.marcaje import TIPOS_MARCAJE_MVP, Marcaje
from src.domain.normalizadores import normalizar_emp_num
from src.domain.solicitud_marcaje import EstadoSolicitud, SolicitudMarcaje

ORIGEN_CORRECCION_APROBADA = "correccion_aprobada"
ORIGEN_OLVIDO_APROBADO = "olvido_aprobado"


def _normalizar_rango_utc(
    desde_utc: datetime,
    hasta_utc: datetime,
) -> tuple[datetime, datetime]:
    """Valida que [desde_utc, hasta_utc) sea aware con desde < hasta."""
    if not isinstance(desde_utc, datetime) or not isinstance(
        hasta_utc, datetime
    ):
        raise TypeError(
            "desde_utc y hasta_utc deben ser instancias de datetime."
        )
    if desde_utc.tzinfo is None or desde_utc.utcoffset() is None:
        raise ValueError("desde_utc debe tener zona horaria (aware).")
    if hasta_utc.tzinfo is None or hasta_utc.utcoffset() is None:
        raise ValueError("hasta_utc debe tener zona horaria (aware).")

    desde_norm = desde_utc.astimezone(timezone.utc)
    hasta_norm = hasta_utc.astimezone(timezone.utc)
    if desde_norm >= hasta_norm:
        raise ValueError(
            "desde_utc debe ser estrictamente anterior a hasta_utc."
        )
    return desde_norm, hasta_norm


def proyectar_eventos(
    marcajes: Sequence[Marcaje],
    solicitudes_aprobadas: Sequence[SolicitudMarcaje],
    desde_utc: datetime,
    hasta_utc: datetime,
) -> list[EventoJornada]:
    """
    Combina Marcajes crudos y Solicitudes_marcaje aprobadas de un mismo
    empleado en el intervalo semiabierto [desde_utc, hasta_utc).

    Reglas:
    - Solo se consideran solicitudes con sol_status == APROBADA (pending y
      refused se excluyen defensivamente).
    - Los tipos fuera de TIPOS_MARCAJE_MVP se ignoran defensivamente.
    - Una corrección aprobada suprime su marcaje crudo por sol_event_id
      (incluso si sol_newtime cayó fuera del rango, evitando duplicados en
      cruces de medianoche) y emite el evento ajustado solo si sol_newtime
      pertenece a [desde_utc, hasta_utc).
    - Un olvido aprobado emite un evento virtual cuando sol_newtime
      pertenece a [desde_utc, hasta_utc).
    """
    desde_norm, hasta_norm = _normalizar_rango_utc(desde_utc, hasta_utc)

    ids_reemplazados: set[int] = set()
    eventos: list[EventoJornada] = []

    for solicitud in solicitudes_aprobadas:
        if not isinstance(solicitud, SolicitudMarcaje):
            raise TypeError(
                "solicitudes_aprobadas debe contener instancias de "
                "SolicitudMarcaje."
            )
        if solicitud.sol_status is not EstadoSolicitud.APROBADA:
            continue
        if solicitud.sol_eventtype not in TIPOS_MARCAJE_MVP:
            continue

        if solicitud.sol_event_id is not None:
            ids_reemplazados.add(solicitud.sol_event_id)
            origen = ORIGEN_CORRECCION_APROBADA
        else:
            origen = ORIGEN_OLVIDO_APROBADO

        if desde_norm <= solicitud.sol_newtime < hasta_norm:
            eventos.append(
                EventoJornada(
                    m_type=solicitud.sol_eventtype,
                    m_time=solicitud.sol_newtime,
                    origen=origen,
                    m_id=solicitud.sol_event_id,
                    solicitud_id=solicitud.sol_ID,
                )
            )

    for marcaje in marcajes:
        if not isinstance(marcaje, Marcaje):
            raise TypeError(
                "marcajes debe contener instancias de Marcaje."
            )
        if marcaje.m_type not in TIPOS_MARCAJE_MVP:
            continue
        if marcaje.m_id is not None and marcaje.m_id in ids_reemplazados:
            continue
        if desde_norm <= marcaje.m_time < hasta_norm:
            eventos.append(evento_desde_marcaje(marcaje))

    eventos.sort(
        key=lambda ev: (
            ev.m_time,
            ev.m_id or 0,
            ev.solicitud_id or 0,
            ev.origen,
        )
    )
    return eventos


class ProyectorEventosJornada:
    """
    Servicio puro de lectura que alimenta CalculadorJornada y la costura
    obtener_eventos_dia de RegistrarMarcaje.
    """

    def __init__(
        self,
        repositorio_marcajes: RepositorioMarcajes,
        repositorio_solicitudes: RepositorioSolicitudesMarcaje,
    ) -> None:
        self.repositorio_marcajes = repositorio_marcajes
        self.repositorio_solicitudes = repositorio_solicitudes

    def obtener_eventos_dia(
        self,
        emp_num: str,
        desde_utc: datetime,
        hasta_utc: datetime,
    ) -> list[EventoJornada]:
        """
        Consulta Marcajes y solicitudes aprobadas (incluyendo sol_prevtime
        en el rango) y devuelve la proyección combinada en [desde, hasta).
        """
        emp_num_norm = normalizar_emp_num(emp_num)
        desde_norm, hasta_norm = _normalizar_rango_utc(desde_utc, hasta_utc)

        marcajes = self.repositorio_marcajes.listar_por_empleado_en_rango(
            emp_num_norm,
            desde_norm,
            hasta_norm,
        )
        aprobadas = self.repositorio_solicitudes.listar_aprobadas_en_rango(
            emp_num_norm,
            desde_norm,
            hasta_norm,
        )
        return proyectar_eventos(
            marcajes,
            aprobadas,
            desde_norm,
            hasta_norm,
        )
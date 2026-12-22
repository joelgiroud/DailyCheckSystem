"""
Puerto ABC de persistencia para la tabla operativa Solicitudes_marcaje.

No expone operaciones de borrado físico, reversión ni actualización
genérica: únicamente alta en estado pendiente, transición condicional
única a approved/refused y consultas necesarias para C9, C10 y C11.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import date, datetime

from src.domain.solicitud_marcaje import EstadoSolicitud, SolicitudMarcaje


class RepositorioSolicitudesMarcaje(ABC):
    """Contrato de persistencia para la tabla Solicitudes_marcaje."""

    @abstractmethod
    def crear(self, solicitud: SolicitudMarcaje) -> SolicitudMarcaje:
        """
        Inserta una solicitud pendiente nueva (sol_ID debe ser None) y
        devuelve la entidad persistida con sol_ID asignado.
        """
        raise NotImplementedError

    @abstractmethod
    def obtener_por_id(self, sol_ID: int) -> SolicitudMarcaje | None:
        """Devuelve una solicitud por sol_ID entero >= 1, o None."""
        raise NotImplementedError

    @abstractmethod
    def obtener_por_event_id(
        self,
        sol_event_id: int,
    ) -> SolicitudMarcaje | None:
        """
        Devuelve la solicitud única (en cualquier estado) asociada al
        marcaje sol_event_id, o None si no existe.
        """
        raise NotImplementedError

    @abstractmethod
    def obtener_olvido(
        self,
        sol_requester_id: str,
        sol_fecha_local: date,
        sol_eventtype: str,
    ) -> SolicitudMarcaje | None:
        """
        Devuelve la solicitud de olvido única (sol_event_id IS NULL, en
        cualquier estado) para (sol_requester_id, sol_fecha_local,
        sol_eventtype), o None si no existe.
        """
        raise NotImplementedError

    @abstractmethod
    def decidir(
        self,
        *,
        sol_ID: int,
        nuevo_estado: EstadoSolicitud,
        approver_emp_num: str,
        decided_at_utc: datetime,
    ) -> SolicitudMarcaje:
        """
        Transiciona atómicamente una solicitud de pending a approved o
        refused evitando doble decisión y autoaprobación/autorrechazo.
        """
        raise NotImplementedError

    @abstractmethod
    def listar_por_solicitante(
        self,
        requester_emp_num: str,
        *,
        estado: EstadoSolicitud | None = None,
        desde_utc: datetime | None = None,
        hasta_utc: datetime | None = None,
    ) -> list[SolicitudMarcaje]:
        """
        Lista solicitudes propias del empleado (C10: Mis solicitudes) en
        orden sol_created_at DESC, sol_ID DESC. Si se pasa rango UTC,
        deben proporcionarse ambos extremos (desde_utc < hasta_utc).
        """
        raise NotImplementedError

    @abstractmethod
    def listar_por_solicitantes(
        self,
        requester_emp_nums: Sequence[str],
        *,
        estado: EstadoSolicitud | None = None,
    ) -> list[SolicitudMarcaje]:
        """
        Lista solicitudes de reportes directos (C10). Una secuencia vacía
        devuelve []. Orden ASC si estado == PENDIENTE (cola FIFO) y DESC
        en otro caso.
        """
        raise NotImplementedError

    @abstractmethod
    def listar_aprobadas_en_rango(
        self,
        requester_emp_num: str,
        desde_utc: datetime,
        hasta_utc: datetime,
    ) -> list[SolicitudMarcaje]:
        """
        Lista solicitudes aprobadas del empleado donde sol_newtime o
        sol_prevtime caiga en [desde_utc, hasta_utc) (cubre cruces de
        medianoche local al proyectar C9). Orden sol_newtime ASC, sol_ID ASC.
        """
        raise NotImplementedError

    @abstractmethod
    def contar_aprobadas_en_rango(
        self,
        requester_emp_nums: Sequence[str],
        desde_utc: datetime,
        hasta_utc: datetime,
        *,
        solo_correcciones: bool | None = None,
    ) -> int:
        """
        Cuenta solicitudes aprobadas cuyo sol_newtime cae en
        [desde_utc, hasta_utc) para C11 (Dashboard). solo_correcciones=True
        filtra correcciones, False solo olvidos y None ambos.
        """
        raise NotImplementedError
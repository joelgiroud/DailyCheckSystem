"""
Entidad pura de dominio para la tabla operativa Solicitudes_marcaje.

No importa zoneinfo, settings.py ni dependencias de infraestructura.
Mantiene sol_eventtype extensible (alineado con normalizar_m_type) y
aplica la regla cruzada sol_event_id IS NULL <-> sol_prevtime IS NULL.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum

from src.domain.marcaje import normalizar_m_type
from src.domain.normalizadores import normalizar_emp_num

MAX_LONGITUD_SOL_DESCRIPTION = 500


class EstadoSolicitud(str, Enum):
    """Estados válidos del ciclo de vida de una solicitud de marcaje."""

    PENDIENTE = "pending"
    APROBADA = "approved"
    RECHAZADA = "refused"


def _validar_id_positivo(valor: int, campo: str) -> None:
    """Exige un entero mayor o igual a 1 descartando booleanos."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El campo ({campo}) debe ser un entero mayor o igual a 1."
        )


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


def _contiene_caracteres_control(texto: str) -> bool:
    """Detecta caracteres de control ASCII salvo tabulación y salto LF."""
    for caracter in texto:
        codigo = ord(caracter)
        if codigo in (9, 10):
            continue
        if codigo < 32 or codigo == 127:
            return True
    return False


def _normalizar_descripcion(valor: str) -> str:
    """Normaliza saltos CRLF, recorta extremos y valida longitud y chars."""
    if not isinstance(valor, str):
        raise ValueError("El motivo (sol_description) debe ser texto.")

    limpio = valor.replace("\r\n", "\n").strip()
    if not limpio:
        raise ValueError("El motivo (sol_description) es obligatorio.")
    if len(limpio) > MAX_LONGITUD_SOL_DESCRIPTION:
        raise ValueError(
            f"El motivo (sol_description) no puede exceder "
            f"{MAX_LONGITUD_SOL_DESCRIPTION} caracteres."
        )
    if _contiene_caracteres_control(limpio):
        raise ValueError(
            "El motivo (sol_description) contiene caracteres no permitidos."
        )
    return limpio


@dataclass(frozen=True)
class SolicitudMarcaje:
    """
    Solicitud de corrección de un marcaje existente o de alta por olvido.

    Reglas invariantes:
    - sol_event_id is None <-> sol_prevtime is None (olvido vs corrección).
    - sol_newtime != sol_prevtime cuando es corrección.
    - sol_status == PENDIENTE <-> sol_approver_id y sol_decided_at son None.
    - sol_approver_id != sol_requester_id (sin autoaprobación/autorrechazo).
    - sol_decided_at >= sol_created_at cuando la solicitud fue decidida.
    """

    sol_requester_id: str
    sol_description: str
    sol_newtime: datetime
    sol_fecha_local: date
    sol_eventtype: str
    sol_status: EstadoSolicitud = EstadoSolicitud.PENDIENTE
    sol_event_id: int | None = None
    sol_prevtime: datetime | None = None
    sol_approver_id: str | None = None
    sol_created_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    sol_decided_at: datetime | None = None
    sol_ID: int | None = None

    def __post_init__(self) -> None:
        """Valida invariantes y normaliza campos y marcas UTC."""
        requester_norm = normalizar_emp_num(self.sol_requester_id)
        object.__setattr__(self, "sol_requester_id", requester_norm)
        object.__setattr__(
            self,
            "sol_description",
            _normalizar_descripcion(self.sol_description),
        )
        newtime_utc = _normalizar_instante_utc(self.sol_newtime, "sol_newtime")
        object.__setattr__(self, "sol_newtime", newtime_utc)

        if isinstance(self.sol_fecha_local, datetime) or not isinstance(
            self.sol_fecha_local, date
        ):
            raise TypeError(
                "El campo (sol_fecha_local) debe ser una instancia de date."
            )

        object.__setattr__(
            self,
            "sol_eventtype",
            normalizar_m_type(self.sol_eventtype),
        )

        if not isinstance(self.sol_status, EstadoSolicitud):
            raise ValueError(
                "El estado (sol_status) debe ser una instancia de "
                "EstadoSolicitud."
            )

        if self.sol_event_id is not None:
            _validar_id_positivo(self.sol_event_id, "sol_event_id")

        prevtime_utc = (
            None
            if self.sol_prevtime is None
            else _normalizar_instante_utc(self.sol_prevtime, "sol_prevtime")
        )
        object.__setattr__(self, "sol_prevtime", prevtime_utc)

        if (self.sol_event_id is None) != (prevtime_utc is None):
            raise ValueError(
                "sol_event_id y sol_prevtime deben ser ambos nulos (olvido) "
                "o ambos definidos (corrección)."
            )

        if prevtime_utc is not None and newtime_utc == prevtime_utc:
            raise ValueError(
                "La hora propuesta (sol_newtime) debe ser distinta a "
                "sol_prevtime."
            )

        created_utc = _normalizar_instante_utc(
            self.sol_created_at,
            "sol_created_at",
        )
        object.__setattr__(self, "sol_created_at", created_utc)

        approver_norm = (
            None
            if self.sol_approver_id is None
            else normalizar_emp_num(self.sol_approver_id)
        )
        object.__setattr__(self, "sol_approver_id", approver_norm)

        if approver_norm is not None and approver_norm == requester_norm:
            raise ValueError(
                "El aprobador (sol_approver_id) no puede ser el mismo "
                "empleado solicitante."
            )

        decided_utc = (
            None
            if self.sol_decided_at is None
            else _normalizar_instante_utc(
                self.sol_decided_at,
                "sol_decided_at",
            )
        )
        object.__setattr__(self, "sol_decided_at", decided_utc)

        if decided_utc is not None and decided_utc < created_utc:
            raise ValueError(
                "La fecha de decisión (sol_decided_at) no puede ser anterior "
                "a sol_created_at."
            )

        if self.sol_status is EstadoSolicitud.PENDIENTE:
            if approver_norm is not None or decided_utc is not None:
                raise ValueError(
                    "Una solicitud pendiente no puede tener sol_approver_id "
                    "ni sol_decided_at."
                )
        elif approver_norm is None or decided_utc is None:
            raise ValueError(
                "Una solicitud decidida requiere sol_approver_id y "
                "sol_decided_at."
            )

        if self.sol_ID is not None:
            _validar_id_positivo(self.sol_ID, "sol_ID")

    @property
    def es_olvido(self) -> bool:
        """Indica si la solicitud corresponde a un alta por olvido."""
        return self.sol_event_id is None
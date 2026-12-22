"""
Entidades puras de dominio del núcleo de Auditoría: Acciones y Factos.

Factos es estrictamente de solo inserción (append-only) y exige marcas
de tiempo conscientes de zona horaria (aware), normalizadas a UTC.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone

from src.domain.normalizadores import normalizar_emp_num

MAX_LONGITUD_ACC_NAME = 50
MAX_LONGITUD_ACC_DESC = 150


def _normalizar_texto_obligatorio(
    valor: str,
    campo: str,
    max_longitud: int,
) -> str:
    """Valida tipo, obligatoriedad y longitud tras recortar extremos."""
    if not isinstance(valor, str):
        raise ValueError(f"El campo ({campo}) debe ser texto.")

    recortado = valor.strip()
    if not recortado:
        raise ValueError(f"El campo ({campo}) es obligatorio.")
    if len(recortado) > max_longitud:
        raise ValueError(
            f"El campo ({campo}) no puede exceder {max_longitud} caracteres."
        )
    return recortado


def _validar_id_positivo(valor: int, campo: str) -> None:
    """Exige un identificador entero estricto >= 1 (rechaza bool)."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El identificador ({campo}) debe ser un entero mayor o igual a 1."
        )


@dataclass(frozen=True)
class Accion:
    """
    Entrada inmutable del catálogo fijo de acciones auditables (1–11).

    Conserva exactamente mayúsculas y minúsculas de acc_name (por ejemplo
    Accept_corr y Login_attempt).
    """

    acc_ID: int
    acc_name: str
    acc_desc: str

    def __post_init__(self) -> None:
        _validar_id_positivo(self.acc_ID, "acc_ID")
        acc_name_norm = _normalizar_texto_obligatorio(
            self.acc_name,
            "acc_name",
            MAX_LONGITUD_ACC_NAME,
        )
        acc_desc_norm = _normalizar_texto_obligatorio(
            self.acc_desc,
            "acc_desc",
            MAX_LONGITUD_ACC_DESC,
        )

        object.__setattr__(self, "acc_name", acc_name_norm)
        object.__setattr__(self, "acc_desc", acc_desc_norm)


@dataclass(frozen=True)
class Facto:
    """
    Evento histórico inmutable (append-only) registrado en auditoría.

    f_by y f_affected son opcionales para cubrir eventos sin actor o sin
    afectado (como Login_attempt y Request_cont).
    """

    f_action: int
    f_time: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    f_by: str | None = None
    f_affected: str | None = None
    f_detail: str | None = None
    f_id: int | None = None

    def __post_init__(self) -> None:
        _validar_id_positivo(self.f_action, "f_action")

        if not isinstance(self.f_time, datetime):
            raise TypeError(
                "La marca de tiempo (f_time) debe ser una instancia de datetime."
            )
        if self.f_time.tzinfo is None or self.f_time.utcoffset() is None:
            raise ValueError(
                "La marca de tiempo (f_time) debe incluir zona horaria (aware)."
            )
        f_time_utc = self.f_time.astimezone(timezone.utc)

        f_by_norm = (
            None if self.f_by is None else normalizar_emp_num(self.f_by)
        )
        f_affected_norm = (
            None
            if self.f_affected is None
            else normalizar_emp_num(self.f_affected)
        )

        if self.f_detail is not None and not isinstance(self.f_detail, str):
            raise TypeError("El detalle (f_detail) debe ser texto o None.")

        if self.f_id is not None:
            _validar_id_positivo(self.f_id, "f_id")

        object.__setattr__(self, "f_time", f_time_utc)
        object.__setattr__(self, "f_by", f_by_norm)
        object.__setattr__(self, "f_affected", f_affected_norm)
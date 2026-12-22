"""
Entidad pura de dominio y normalizador para la tabla append-only Marcajes.

No importa zoneinfo ni dependencias de infraestructura: mantiene el tipo
m_type extensible en minúsculas (p. ej. futuros "comida_inicio" /
"comida_fin") sin restringir la entidad a los tipos operativos del MVP.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re

from src.domain.normalizadores import normalizar_emp_num

TIPO_ENTRADA = "entrada"
TIPO_SALIDA = "salida"
TIPOS_MARCAJE_MVP: frozenset[str] = frozenset({TIPO_ENTRADA, TIPO_SALIDA})
MAX_LONGITUD_M_TYPE = 50

_PATRON_M_TYPE = re.compile(
    rf"^[a-z][a-z0-9_]{{0,{MAX_LONGITUD_M_TYPE - 1}}}$",
    re.ASCII,
)


def _validar_id_positivo(valor: int, campo: str) -> None:
    """Exige un entero mayor o igual a 1 descartando booleanos."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El campo ({campo}) debe ser un entero mayor o igual a 1."
        )


def normalizar_m_type(valor: str) -> str:
    """
    Normaliza m_type a trim().lower() y valida formato ASCII extensible.

    Coincide con el CHECK SQLite de Marcajes: ^[a-z][a-z0-9_]{0,49}$.
    """
    if not isinstance(valor, str):
        raise ValueError("El tipo de marcaje (m_type) debe ser texto.")

    normalizado = valor.strip().lower()
    if not normalizado:
        raise ValueError("El tipo de marcaje (m_type) es obligatorio.")
    if len(normalizado) > MAX_LONGITUD_M_TYPE:
        raise ValueError(
            f"El tipo de marcaje (m_type) no puede exceder "
            f"{MAX_LONGITUD_M_TYPE} caracteres."
        )
    if _PATRON_M_TYPE.fullmatch(normalizado) is None:
        raise ValueError(
            "El tipo de marcaje (m_type) debe iniciar con letra minúscula "
            "ASCII y contener solo letras minúsculas, dígitos o guion bajo."
        )
    return normalizado


@dataclass(frozen=True)
class Marcaje:
    """Evento crudo inmutable (append-only) registrado en Marcajes."""

    m_emp: str
    m_by: str
    m_type: str
    m_time: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    m_id: int | None = None

    def __post_init__(self) -> None:
        """Valida invariantes y normaliza identificadores y marca UTC."""
        object.__setattr__(self, "m_emp", normalizar_emp_num(self.m_emp))
        object.__setattr__(self, "m_by", normalizar_emp_num(self.m_by))
        object.__setattr__(self, "m_type", normalizar_m_type(self.m_type))

        if not isinstance(self.m_time, datetime):
            raise TypeError(
                "La marca de tiempo (m_time) debe ser una instancia de "
                "datetime."
            )
        if self.m_time.tzinfo is None or self.m_time.utcoffset() is None:
            raise ValueError(
                "La marca de tiempo (m_time) debe tener zona horaria (aware)."
            )
        object.__setattr__(
            self,
            "m_time",
            self.m_time.astimezone(timezone.utc),
        )

        if self.m_id is not None:
            _validar_id_positivo(self.m_id, "m_id")
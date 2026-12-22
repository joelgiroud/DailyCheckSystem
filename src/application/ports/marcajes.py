"""
Puerto ABC de persistencia para la tabla append-only Marcajes.

Este contrato prohíbe operaciones de actualización o borrado para
preservar la inmutabilidad histórica de los marcajes crudos.
"""

from abc import ABC, abstractmethod
from datetime import datetime

from src.domain.marcaje import Marcaje


class RepositorioMarcajes(ABC):
    """Contrato estrictamente append-only sobre la tabla Marcajes."""

    @abstractmethod
    def registrar(self, marcaje: Marcaje) -> Marcaje:
        """
        Inserta un marcaje crudo nuevo (m_id debe ser None) y devuelve
        la entidad persistida con m_id asignado y m_time en UTC aware.
        """
        raise NotImplementedError

    @abstractmethod
    def obtener_por_id(self, m_id: int) -> Marcaje | None:
        """Devuelve un marcaje por m_id entero >= 1, o None si no existe."""
        raise NotImplementedError

    @abstractmethod
    def obtener_ultimo_por_empleado(
        self,
        emp_num: str,
        *,
        m_type: str | None = None,
    ) -> Marcaje | None:
        """
        Devuelve el marcaje más reciente del empleado en orden
        m_time DESC, m_id DESC (filtrando por m_type solo si se indica).
        """
        raise NotImplementedError

    @abstractmethod
    def listar_por_empleado_en_rango(
        self,
        emp_num: str,
        desde_utc: datetime,
        hasta_utc: datetime,
        *,
        m_type: str | None = None,
    ) -> list[Marcaje]:
        """
        Lista los marcajes del empleado dentro del intervalo semiabierto
        [desde_utc, hasta_utc) (ambos aware, desde_utc < hasta_utc) en
        orden determinista m_time ASC, m_id ASC.
        """
        raise NotImplementedError
"""
Puertos ABC de persistencia para el núcleo de Auditoría.

Acciones es un catálogo fijo de solo lectura (acc_ID 1–11 en el MVP).
Factos es estrictamente de solo inserción (append-only): este contrato
prohíbe métodos de actualización o borrado.
"""

from abc import ABC, abstractmethod

from src.domain.auditoria import Accion, Facto


class RepositorioAcciones(ABC):
    """Contrato de solo lectura sobre el catálogo Acciones."""

    @abstractmethod
    def obtener_por_id(self, acc_id: int) -> Accion | None:
        """Devuelve una acción por acc_ID entero >= 1, o None si no existe."""
        raise NotImplementedError

    @abstractmethod
    def obtener_por_nombre(self, acc_name: str) -> Accion | None:
        """Busca una acción por acc_name respetando mayúsculas/minúsculas."""
        raise NotImplementedError

    @abstractmethod
    def listar(self) -> list[Accion]:
        """Lista todas las acciones ordenadas por acc_ID ascendente."""
        raise NotImplementedError


class RepositorioFactos(ABC):
    """Contrato append-only sobre el registro histórico Factos."""

    @abstractmethod
    def registrar(self, facto: Facto) -> Facto:
        """Inserta un evento inmutable y devuelve la entidad con f_id y UTC."""
        raise NotImplementedError

    @abstractmethod
    def obtener_por_id(self, f_id: int) -> Facto | None:
        """Devuelve un facto por f_id entero >= 1, o None si no existe."""
        raise NotImplementedError

    @abstractmethod
    def listar(
        self,
        *,
        f_action: int | None = None,
        f_by: str | None = None,
        f_affected: str | None = None,
        limite: int | None = None,
    ) -> list[Facto]:
        """Lista factos filtrados en orden f_time DESC, f_id DESC."""
        raise NotImplementedError
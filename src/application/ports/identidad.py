"""
Puertos ABC de persistencia para el núcleo de Identidad.

Empleados es de solo lectura en tiempo de ejecución; Usuarios permite
alta 1:1 y consultas necesarias para autenticación y RBAC (C5).
"""

from abc import ABC, abstractmethod

from src.domain.identidad import EmpleadoRegistro, Usuario


class RepositorioEmpleadosRegistro(ABC):
    """Contrato de solo lectura sobre el registro definitivo Empleados."""

    @abstractmethod
    def obtener_por_emp_num(self, emp_num: str) -> EmpleadoRegistro | None:
        """Devuelve un empleado por emp_num normalizado, o None si no existe."""
        raise NotImplementedError

    @abstractmethod
    def listar(self, *, solo_activos: bool = False) -> list[EmpleadoRegistro]:
        """Lista empleados ordenados por emp_num ascendente."""
        raise NotImplementedError

    @abstractmethod
    def listar_reportes_directos(
        self,
        boss_emp_num: str,
        *,
        solo_activos: bool = False,
    ) -> list[EmpleadoRegistro]:
        """Lista los reportes directos cuyo boss_id coincide con boss_emp_num."""
        raise NotImplementedError

    @abstractmethod
    def tiene_reportes_directos(
        self,
        boss_emp_num: str,
        *,
        solo_activos: bool = False,
    ) -> bool:
        """Indica si el empleado posee al menos un reporte directo."""
        raise NotImplementedError


class RepositorioUsuarios(ABC):
    """Contrato de persistencia 1:1 para la tabla Usuarios."""

    @abstractmethod
    def guardar(self, usuario: Usuario) -> Usuario:
        """Persiste un nuevo usuario y devuelve la entidad con usr_ID asignado."""
        raise NotImplementedError

    @abstractmethod
    def obtener_por_usr_name(self, usr_name: str) -> Usuario | None:
        """Busca una cuenta por usr_name normalizado, o None si no existe."""
        raise NotImplementedError

    @abstractmethod
    def obtener_por_emp_num(self, emp_num: str) -> Usuario | None:
        """Busca la cuenta vinculada a un emp_num normalizado, o None."""
        raise NotImplementedError

    @abstractmethod
    def listar(self) -> list[Usuario]:
        """Lista las cuentas registradas ordenadas por usr_name ascendente."""
        raise NotImplementedError
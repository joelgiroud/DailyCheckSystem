"""
Lógica pura de rol derivado y autorización jerárquica por boss_id.

No introduce columnas de rol ni permisos (is_admin / usr_role). Toda
operación exige que el actor exista y esté activo, y prohíbe la
autogestión o autoaprobación.
"""

from src.application.exceptions import (
    EmpleadoNoEncontradoError,
    PermisoDenegadoError,
)
from src.application.ports.identidad import RepositorioEmpleadosRegistro
from src.domain.identidad import EmpleadoRegistro
from src.domain.normalizadores import normalizar_emp_num


def _validar_booleano(valor: bool, nombre: str) -> None:
    """Exige un valor estrictamente booleano."""
    if not isinstance(valor, bool):
        raise ValueError(f"El parámetro {nombre} debe ser booleano.")


def puede_gestionar_empleado(
    actor: EmpleadoRegistro,
    objetivo: EmpleadoRegistro,
) -> bool:
    """
    Evalúa en memoria si actor puede gestionar o aprobar a objetivo.

    Requiere actor activo, distintos folios (sin autogestión) y jefatura
    directa (objetivo.boss_id == actor.emp_num).
    """
    if not isinstance(actor, EmpleadoRegistro) or not isinstance(
        objetivo, EmpleadoRegistro
    ):
        raise TypeError("Se esperaban instancias de EmpleadoRegistro.")

    if actor.is_active is not True:
        return False
    if objetivo.emp_num == actor.emp_num:
        return False
    return objetivo.boss_id == actor.emp_num


def es_supervisor(
    emp_num: str,
    repositorio_empleados: RepositorioEmpleadosRegistro,
    *,
    solo_activos: bool = False,
) -> bool:
    """
    Indica si emp_num corresponde a un empleado activo con reportes directos.

    solo_activos usa False por defecto, alineado con el contrato C4 de
    RepositorioEmpleadosRegistro.
    """
    _validar_booleano(solo_activos, "solo_activos")
    emp_num_norm = normalizar_emp_num(emp_num)

    empleado = repositorio_empleados.obtener_por_emp_num(emp_num_norm)
    if empleado is None or empleado.is_active is not True:
        return False

    return bool(
        repositorio_empleados.tiene_reportes_directos(
            emp_num_norm,
            solo_activos=solo_activos,
        )
    )


class AutorizacionJerarquia:
    """Servicio puro de consultas y guardas RBAC basadas en boss_id."""

    def __init__(
        self,
        repositorio_empleados: RepositorioEmpleadosRegistro,
    ) -> None:
        self.repositorio_empleados = repositorio_empleados

    def es_supervisor(
        self,
        emp_num: str,
        *,
        solo_activos: bool = False,
    ) -> bool:
        """Indica si el empleado está activo y tiene reportes directos."""
        return es_supervisor(
            emp_num,
            self.repositorio_empleados,
            solo_activos=solo_activos,
        )

    def listar_reportes_directos(
        self,
        actor_emp_num: str,
        *,
        solo_activos: bool = False,
    ) -> list[EmpleadoRegistro]:
        """
        Lista los reportes directos de un actor activo sin autoinclusión.

        solo_activos usa False por defecto, alineado con C4.
        """
        _validar_booleano(solo_activos, "solo_activos")
        actor_norm = normalizar_emp_num(actor_emp_num)
        actor = self._obtener_actor_activo(actor_norm)

        reportes = self.repositorio_empleados.listar_reportes_directos(
            actor.emp_num,
            solo_activos=solo_activos,
        )
        return [emp for emp in reportes if emp.emp_num != actor.emp_num]

    def exigir_gestion_sobre_empleado(
        self,
        actor_emp_num: str,
        objetivo_emp_num: str,
    ) -> tuple[EmpleadoRegistro, EmpleadoRegistro]:
        """
        Valida que actor esté activo y sea jefe directo de objetivo.

        Orden de validación para evitar filtrar el estado de terceros:
        normalización -> sin autogestión -> actor activo -> objetivo existente
        -> jefatura directa por boss_id.
        """
        actor_norm = normalizar_emp_num(actor_emp_num)
        objetivo_norm = normalizar_emp_num(objetivo_emp_num)

        if objetivo_norm == actor_norm:
            raise PermisoDenegadoError(
                "Un empleado no puede gestionarse ni aprobarse a sí mismo."
            )

        actor = self._obtener_actor_activo(actor_norm)
        objetivo = self.repositorio_empleados.obtener_por_emp_num(
            objetivo_norm
        )
        if objetivo is None:
            raise EmpleadoNoEncontradoError(
                "El empleado objetivo no existe."
            )

        if not puede_gestionar_empleado(actor, objetivo):
            raise PermisoDenegadoError(
                "No tiene permisos para gestionar a este empleado."
            )

        return actor, objetivo

    def _obtener_actor_activo(self, actor_norm: str) -> EmpleadoRegistro:
        """Carga el actor y exige que exista y se encuentre activo."""
        actor = self.repositorio_empleados.obtener_por_emp_num(actor_norm)
        if actor is None or actor.is_active is not True:
            raise PermisoDenegadoError(
                "El actor no existe o no se encuentra activo."
            )
        return actor
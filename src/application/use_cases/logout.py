"""
Caso de uso de cierre de sesión auditable (acción 2: Logout).

No exige que el empleado esté activo para permitir cerrar sesiones ya
abiertas de empleados dados de baja y conservar trazabilidad en Factos.
"""

from src.application.exceptions import EmpleadoNoEncontradoError
from src.application.ports.auditoria import (
    RepositorioAcciones,
    RepositorioFactos,
)
from src.application.ports.identidad import (
    RepositorioEmpleadosRegistro,
    RepositorioUsuarios,
)
from src.application.use_cases.auditoria_helpers import (
    RelojUTC,
    obtener_instante_utc,
    reloj_utc_actual,
    resolver_accion,
    serializar_detalle_facto,
)
from src.application.use_cases.resultados import ResultadoLogout
from src.domain.acciones import AccionId
from src.domain.auditoria import Facto
from src.domain.normalizadores import normalizar_emp_num


class Logout:
    """Registra el cierre de sesión (acción 2) en Factos."""

    def __init__(
        self,
        repositorio_empleados: RepositorioEmpleadosRegistro,
        repositorio_usuarios: RepositorioUsuarios,
        repositorio_acciones: RepositorioAcciones,
        repositorio_factos: RepositorioFactos,
        *,
        reloj: RelojUTC = reloj_utc_actual,
    ) -> None:
        self.repositorio_empleados = repositorio_empleados
        self.repositorio_usuarios = repositorio_usuarios
        self.repositorio_acciones = repositorio_acciones
        self.repositorio_factos = repositorio_factos
        self._reloj = reloj

    def ejecutar(self, emp_num: str) -> ResultadoLogout:
        """
        Registra un evento Logout (acción 2) para el empleado indicado.

        Permite cerrar sesión incluso si is_active es False. Propaga
        ErrorPersistencia (fail-closed) si falla la escritura en Factos.
        """
        emp_num_norm = normalizar_emp_num(emp_num)
        empleado = self.repositorio_empleados.obtener_por_emp_num(emp_num_norm)
        if empleado is None:
            raise EmpleadoNoEncontradoError(
                "El empleado indicado no existe."
            )

        usuario = self.repositorio_usuarios.obtener_por_emp_num(
            empleado.emp_num
        )
        usr_name = usuario.usr_name if usuario is not None else None

        accion = resolver_accion(self.repositorio_acciones, AccionId.LOGOUT)
        ahora_utc = obtener_instante_utc(self._reloj)

        f_detail = serializar_detalle_facto(
            {
                "evento": "logout",
                "usr_name": usr_name,
            }
        )
        facto = Facto(
            f_action=accion.acc_ID,
            f_time=ahora_utc,
            f_by=empleado.emp_num,
            f_affected=empleado.emp_num,
            f_detail=f_detail,
        )
        registrado = self.repositorio_factos.registrar(facto)

        return ResultadoLogout(
            emp_num=empleado.emp_num,
            usr_name=usr_name,
            facto_id=registrado.f_id,
            ocurrio_en=registrado.f_time,
        )
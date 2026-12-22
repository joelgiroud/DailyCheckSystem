"""
Caso de uso para registrar intentos fallidos de inicio de sesión (acción 11).

Nunca recibe ni persiste contraseñas; registra f_by=None y sanitiza
usr_name antes de escribir el detalle JSON en Factos.
"""

from src.application.ports.auditoria import (
    RepositorioAcciones,
    RepositorioFactos,
)
from src.application.use_cases.auditoria_helpers import (
    RelojUTC,
    obtener_instante_utc,
    reloj_utc_actual,
    resolver_accion,
    sanitizar_usr_name_para_auditoria,
    serializar_detalle_facto,
)
from src.application.use_cases.resultados import ResultadoIntentoLogin
from src.domain.acciones import AccionId
from src.domain.auditoria import Facto
from src.domain.normalizadores import normalizar_emp_num

MOTIVOS_INTENTO_LOGIN: frozenset[str] = frozenset(
    {
        "entrada_invalida",
        "cuenta_no_encontrada",
        "credenciales_invalidas",
        "empleado_inactivo",
    }
)


class RegistrarIntentoLogin:
    """Registra eventos Login_attempt (acción 11) sin actor autenticado."""

    def __init__(
        self,
        repositorio_acciones: RepositorioAcciones,
        repositorio_factos: RepositorioFactos,
        *,
        reloj: RelojUTC = reloj_utc_actual,
    ) -> None:
        self.repositorio_acciones = repositorio_acciones
        self.repositorio_factos = repositorio_factos
        self._reloj = reloj

    def ejecutar(
        self,
        *,
        motivo: str,
        usr_name: object = None,
        f_affected: str | None = None,
        cuenta_existente: bool = False,
    ) -> ResultadoIntentoLogin:
        """
        Inserta un evento inmutable Login_attempt (f_by=None) en Factos.

        Raises:
            ValueError: Si el motivo, cuenta_existente o f_affected son
                inválidos.
            AccionNoDisponibleError: Si la acción 11 no coincide en catálogo.
        """
        if not isinstance(motivo, str) or motivo not in MOTIVOS_INTENTO_LOGIN:
            raise ValueError("El motivo del intento de login no es válido.")

        if not isinstance(cuenta_existente, bool):
            raise ValueError(
                "El indicador cuenta_existente debe ser booleano."
            )

        f_affected_norm = (
            None if f_affected is None else normalizar_emp_num(f_affected)
        )
        accion = resolver_accion(
            self.repositorio_acciones,
            AccionId.LOGIN_ATTEMPT,
        )
        ahora_utc = obtener_instante_utc(self._reloj)

        usr_name_seguro, usr_name_redactado = (
            sanitizar_usr_name_para_auditoria(
                usr_name,
                cuenta_existente=cuenta_existente,
            )
        )
        f_detail = serializar_detalle_facto(
            {
                "evento": "login_attempt",
                "motivo": motivo,
                "usr_name": usr_name_seguro,
                "usr_name_redactado": usr_name_redactado,
            }
        )

        facto = Facto(
            f_action=accion.acc_ID,
            f_time=ahora_utc,
            f_by=None,
            f_affected=f_affected_norm,
            f_detail=f_detail,
        )
        registrado = self.repositorio_factos.registrar(facto)

        return ResultadoIntentoLogin(
            facto_id=registrado.f_id,
            ocurrio_en=registrado.f_time,
            f_affected=registrado.f_affected,
            motivo=motivo,
        )
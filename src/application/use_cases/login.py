"""
Caso de uso de autenticación de usuarios (acción 1: Login).

Garantiza mensajes uniformes sin enumeración de usuarios, delega todo
intento fallido en RegistrarIntentoLogin (acción 11), evita aplicar
.strip() a la contraseña plana y nunca expone usr_pwd.
"""

from typing import NoReturn

from src.application.exceptions import CredencialesInvalidasError
from src.application.ports.auditoria import (
    RepositorioAcciones,
    RepositorioFactos,
)
from src.application.ports.identidad import (
    RepositorioEmpleadosRegistro,
    RepositorioUsuarios,
)
from src.application.ports.seguridad import HasherContrasenas
from src.application.use_cases.auditoria_helpers import (
    RelojUTC,
    obtener_instante_utc,
    reloj_utc_actual,
    resolver_accion,
    serializar_detalle_facto,
)
from src.application.use_cases.autorizacion import es_supervisor
from src.application.use_cases.registrar_intento_login import (
    RegistrarIntentoLogin,
)
from src.application.use_cases.resultados import (
    MAX_LONGITUD_PASSWORD_LOGIN,
    MENSAJE_CREDENCIALES_INVALIDAS,
    ResultadoLogin,
)
from src.domain.acciones import AccionId
from src.domain.auditoria import Facto
from src.domain.normalizadores import normalizar_usr_name


class Login:
    """Autentica credenciales y registra Login (1) o Login_attempt (11)."""

    def __init__(
        self,
        repositorio_empleados: RepositorioEmpleadosRegistro,
        repositorio_usuarios: RepositorioUsuarios,
        repositorio_acciones: RepositorioAcciones,
        repositorio_factos: RepositorioFactos,
        hasher: HasherContrasenas,
        registrar_intento_login: RegistrarIntentoLogin,
        *,
        reloj: RelojUTC = reloj_utc_actual,
    ) -> None:
        self.repositorio_empleados = repositorio_empleados
        self.repositorio_usuarios = repositorio_usuarios
        self.repositorio_acciones = repositorio_acciones
        self.repositorio_factos = repositorio_factos
        self.hasher = hasher
        self.registrar_intento_login = registrar_intento_login
        self._reloj = reloj

    def ejecutar(
        self,
        usr_name: str,
        password_plano: str,
    ) -> ResultadoLogin:
        """
        Verifica usuario, contraseña (sin .strip()) y vigencia del empleado.

        En cualquier fallo delega el registro a RegistrarIntentoLogin y lanza
        CredencialesInvalidasError con mensaje uniforme (fail-closed si falla
        la auditoría).
        """
        try:
            usr_name_norm = normalizar_usr_name(usr_name)
        except ValueError:
            self._fallar(
                motivo="entrada_invalida",
                usr_name=usr_name,
                f_affected=None,
                cuenta_existente=False,
            )

        if (
            not isinstance(password_plano, str)
            or not password_plano.strip()
            or len(password_plano) > MAX_LONGITUD_PASSWORD_LOGIN
        ):
            self._fallar(
                motivo="entrada_invalida",
                usr_name=usr_name_norm,
                f_affected=None,
                cuenta_existente=False,
            )

        usuario = self.repositorio_usuarios.obtener_por_usr_name(usr_name_norm)
        if usuario is None:
            self._fallar(
                motivo="cuenta_no_encontrada",
                usr_name=usr_name_norm,
                f_affected=None,
                cuenta_existente=False,
            )

        password_valida = self.hasher.verificar(usuario.usr_pwd, password_plano)
        empleado = self.repositorio_empleados.obtener_por_emp_num(
            usuario.usr_empnum
        )
        f_affected = empleado.emp_num if empleado is not None else None

        if not password_valida:
            self._fallar(
                motivo="credenciales_invalidas",
                usr_name=usuario.usr_name,
                f_affected=f_affected,
                cuenta_existente=True,
            )

        if empleado is None:
            self._fallar(
                motivo="cuenta_no_encontrada",
                usr_name=usuario.usr_name,
                f_affected=None,
                cuenta_existente=True,
            )

        if empleado.is_active is not True:
            self._fallar(
                motivo="empleado_inactivo",
                usr_name=usuario.usr_name,
                f_affected=empleado.emp_num,
                cuenta_existente=True,
            )

        accion = resolver_accion(self.repositorio_acciones, AccionId.LOGIN)
        ahora_utc = obtener_instante_utc(self._reloj)
        supervisor = es_supervisor(
            empleado.emp_num,
            self.repositorio_empleados,
        )

        f_detail = serializar_detalle_facto(
            {
                "evento": "login",
                "usr_name": usuario.usr_name,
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

        return ResultadoLogin(
            usr_ID=usuario.usr_ID,
            usr_name=usuario.usr_name,
            emp_num=empleado.emp_num,
            emp_fname=empleado.emp_fname,
            emp_lname=empleado.emp_lname,
            emp_pos=empleado.emp_pos,
            emp_reg=empleado.emp_reg,
            boss_id=empleado.boss_id,
            es_supervisor=supervisor,
            facto_id=registrado.f_id,
            ocurrio_en=registrado.f_time,
        )

    def _fallar(
        self,
        *,
        motivo: str,
        usr_name: object,
        f_affected: str | None,
        cuenta_existente: bool,
    ) -> NoReturn:
        """Audita el intento fallido y lanza el error uniforme de login."""
        self.registrar_intento_login.ejecutar(
            motivo=motivo,
            usr_name=usr_name,
            f_affected=f_affected,
            cuenta_existente=cuenta_existente,
        )
        raise CredencialesInvalidasError(MENSAJE_CREDENCIALES_INVALIDAS)
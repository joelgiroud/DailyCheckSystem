"""
Caso de uso de alta de cuenta de usuario 1:1 (acción 5: Create_acc).

Aplica autorización estricta por boss_id (actor activo, sin autogestión
y objetivo activo), política de contraseña MVP (8–32 caracteres sin
.strip(), al menos letras y números ASCII) y manejo explícito de fallo
de auditoría posterior al commit independiente de guardar(usuario).
"""

import logging

from src.application.exceptions import (
    AuditoriaIncompletaError,
    CuentaNoPermitidaError,
    EmpleadoNoEncontradoError,
    ErrorAplicacion,
    ReferenciaInexistenteError,
    UsuarioEmpleadoDuplicadoError,
    UsuarioNombreDuplicadoError,
)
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
from src.application.use_cases.autorizacion import AutorizacionJerarquia
from src.application.use_cases.resultados import (
    MAX_LONGITUD_PASSWORD_PLANA,
    MIN_LONGITUD_PASSWORD_PLANA,
    ResultadoCreacionCuenta,
)
from src.domain.acciones import AccionId
from src.domain.auditoria import Facto
from src.domain.identidad import Usuario
from src.domain.normalizadores import (
    normalizar_emp_num,
    normalizar_usr_name,
)

logger = logging.getLogger(__name__)


def _validar_password_plana(password_plano: str) -> str:
    """
    Valida la contraseña plana sin aplicar .strip().

    Regla MVP: longitud 8–32 y al menos una letra ASCII (A–Z/a–z) más
    al menos un dígito ASCII (0–9).
    """
    if not isinstance(password_plano, str):
        raise ValueError("La contraseña debe ser texto.")
    if not password_plano.strip():
        raise ValueError("La contraseña es obligatoria.")
    if len(password_plano) < MIN_LONGITUD_PASSWORD_PLANA:
        raise ValueError(
            f"La contraseña debe tener al menos "
            f"{MIN_LONGITUD_PASSWORD_PLANA} caracteres."
        )
    if len(password_plano) > MAX_LONGITUD_PASSWORD_PLANA:
        raise ValueError(
            f"La contraseña no puede exceder "
            f"{MAX_LONGITUD_PASSWORD_PLANA} caracteres."
        )

    tiene_letra = any(
        caracter.isascii() and caracter.isalpha()
        for caracter in password_plano
    )
    tiene_numero = any(
        caracter.isascii() and caracter.isdigit()
        for caracter in password_plano
    )
    if not (tiene_letra and tiene_numero):
        raise ValueError(
            "La contraseña debe incluir al menos letras y números."
        )

    return password_plano


class CrearCuenta:
    """Crea una cuenta 1:1 para un reporte directo activo y audita acción 5."""

    def __init__(
        self,
        repositorio_empleados: RepositorioEmpleadosRegistro,
        repositorio_usuarios: RepositorioUsuarios,
        repositorio_acciones: RepositorioAcciones,
        repositorio_factos: RepositorioFactos,
        hasher: HasherContrasenas,
        *,
        reloj: RelojUTC = reloj_utc_actual,
    ) -> None:
        self.repositorio_empleados = repositorio_empleados
        self.repositorio_usuarios = repositorio_usuarios
        self.repositorio_acciones = repositorio_acciones
        self.repositorio_factos = repositorio_factos
        self.hasher = hasher
        self._autorizacion = AutorizacionJerarquia(repositorio_empleados)
        self._reloj = reloj

    def ejecutar(
        self,
        actor_emp_num: str,
        target_emp_num: str,
        usr_name: str,
        password_plano: str,
    ) -> ResultadoCreacionCuenta:
        """
        Valida RBAC/estado, persiste la cuenta y registra Create_acc (5).

        Si guardar(usuario) se confirma y luego falla Factos.registrar(),
        registra metadatos no sensibles en logs y lanza
        AuditoriaIncompletaError sin ocultar que la cuenta ya existe.
        """
        actor_norm = normalizar_emp_num(actor_emp_num)
        target_norm = normalizar_emp_num(target_emp_num)
        usr_name_norm = normalizar_usr_name(usr_name)
        password_valida = _validar_password_plana(password_plano)

        actor, objetivo = self._autorizacion.exigir_gestion_sobre_empleado(
            actor_norm,
            target_norm,
        )
        if objetivo.is_active is not True:
            raise CuentaNoPermitidaError(
                "No se puede crear una cuenta para un empleado inactivo."
            )

        accion = resolver_accion(
            self.repositorio_acciones,
            AccionId.CREATE_ACC,
        )

        if self.repositorio_usuarios.obtener_por_emp_num(
            objetivo.emp_num
        ) is not None:
            raise UsuarioEmpleadoDuplicadoError(
                "El empleado ya posee una cuenta registrada."
            )

        if self.repositorio_usuarios.obtener_por_usr_name(
            usr_name_norm
        ) is not None:
            raise UsuarioNombreDuplicadoError(
                "El nombre de usuario ya está registrado."
            )

        ahora_utc = obtener_instante_utc(self._reloj)
        password_hash = self.hasher.hashear(password_valida)
        usuario = Usuario(
            usr_name=usr_name_norm,
            usr_pwd=password_hash,
            usr_empnum=objetivo.emp_num,
        )

        try:
            usuario_creado = self.repositorio_usuarios.guardar(usuario)
        except UsuarioNombreDuplicadoError:
            raise UsuarioNombreDuplicadoError(
                "El nombre de usuario ya está registrado."
            ) from None
        except UsuarioEmpleadoDuplicadoError:
            raise UsuarioEmpleadoDuplicadoError(
                "El empleado ya posee una cuenta registrada."
            ) from None
        except ReferenciaInexistenteError:
            raise EmpleadoNoEncontradoError(
                "El empleado indicado no existe."
            ) from None

        f_detail = serializar_detalle_facto(
            {
                "evento": "create_acc",
                "usr_ID": usuario_creado.usr_ID,
                "usr_empnum": usuario_creado.usr_empnum,
                "usr_name": usuario_creado.usr_name,
            }
        )
        facto = Facto(
            f_action=accion.acc_ID,
            f_time=ahora_utc,
            f_by=actor.emp_num,
            f_affected=objetivo.emp_num,
            f_detail=f_detail,
        )

        try:
            facto_registrado = self.repositorio_factos.registrar(facto)
        except ErrorAplicacion:
            logger.error(
                "Fallo al registrar auditoría Create_acc tras confirmar "
                "cuenta (usr_ID=%s, usr_empnum=%s, usr_name=%s, creada_por=%s).",
                usuario_creado.usr_ID,
                usuario_creado.usr_empnum,
                usuario_creado.usr_name,
                actor.emp_num,
            )
            raise AuditoriaIncompletaError(
                "La cuenta fue creada, pero falló el registro de auditoría.",
                operacion="Create_acc",
                usr_empnum=usuario_creado.usr_empnum,
                usr_name=usuario_creado.usr_name,
                usr_ID=usuario_creado.usr_ID,
            ) from None

        return ResultadoCreacionCuenta(
            usr_ID=usuario_creado.usr_ID,
            usr_name=usuario_creado.usr_name,
            usr_empnum=usuario_creado.usr_empnum,
            creada_por=actor.emp_num,
            facto_id=facto_registrado.f_id,
            ocurrio_en=facto_registrado.f_time,
        )
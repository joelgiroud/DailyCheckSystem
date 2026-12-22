"""
Fakes en memoria y utilidades deterministas para pruebas unitarias de C5.

No importa flask, sqlalchemy, sqlite3 ni werkzeug para preservar la
pureza hexagonal de tests/unit/.
"""

from collections.abc import Iterable
from datetime import datetime, timezone
import hashlib
import hmac
import secrets

from src.application.exceptions import (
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
from src.domain.acciones import NOMBRES_ACCIONES, AccionId
from src.domain.auditoria import Accion, Facto
from src.domain.identidad import MAX_LONGITUD_USR_PWD, EmpleadoRegistro, Usuario
from src.domain.normalizadores import (
    normalizar_emp_num,
    normalizar_usr_name,
)

INSTANTE_UTC_FIJO = datetime(2026, 12, 20, 18, 30, 0, tzinfo=timezone.utc)


def _validar_booleano(valor: bool, nombre: str) -> None:
    if not isinstance(valor, bool):
        raise ValueError(f"El filtro {nombre} debe ser booleano.")


def _validar_entero_positivo(valor: int, campo: str) -> None:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El campo ({campo}) debe ser un entero mayor o igual a 1."
        )


class RelojDeterminista:
    """Reloj inyectable que devuelve siempre el instante configurado."""

    def __init__(self, instante: datetime = INSTANTE_UTC_FIJO) -> None:
        self.instante = instante

    def __call__(self) -> datetime:
        return self.instante


class HasherFalso(HasherContrasenas):
    """
    Hasher puro basado en librería estándar (SHA-256 con sal).

    Respeta la contraseña cruda (sin .strip()) y evita incluir el texto
    plano dentro del hash resultante.
    """

    def __init__(self, *, prefijo: str = "fake-sha256") -> None:
        self._prefijo = prefijo
        self.llamadas_hashear = 0
        self.llamadas_verificar = 0

    def hashear(self, password_plano: str) -> str:
        if not isinstance(password_plano, str):
            raise ValueError("La contraseña debe ser texto.")
        if not password_plano.strip():
            raise ValueError("La contraseña es obligatoria.")

        self.llamadas_hashear += 1
        salt = secrets.token_hex(8)
        digest = hashlib.sha256(
            f"{salt}:{password_plano}".encode("utf-8")
        ).hexdigest()
        password_hash = f"{self._prefijo}${salt}${digest}"
        if len(password_hash) > MAX_LONGITUD_USR_PWD:
            raise ValueError("El hash generado excede MAX_LONGITUD_USR_PWD.")
        return password_hash

    def verificar(
        self,
        password_hash: str,
        password_plano: str,
    ) -> bool:
        self.llamadas_verificar += 1
        if not isinstance(password_hash, str) or not isinstance(
            password_plano, str
        ):
            return False
        if not password_hash.strip() or not password_plano.strip():
            return False

        partes = password_hash.split("$")
        if len(partes) != 3 or partes[0] != self._prefijo or not partes[1]:
            return False

        digest_esperado = hashlib.sha256(
            f"{partes[1]}:{password_plano}".encode("utf-8")
        ).hexdigest()
        return hmac.compare_digest(partes[2], digest_esperado)


class RepositorioEmpleadosRegistroEnMemoria(RepositorioEmpleadosRegistro):
    """Fake en memoria del puerto de solo lectura Empleados."""

    def __init__(
        self,
        empleados: Iterable[EmpleadoRegistro] = (),
    ) -> None:
        self._por_emp_num: dict[str, EmpleadoRegistro] = {}
        self._siguiente_id = 1
        for empleado in empleados:
            emp_id = (
                empleado.emp_ID
                if empleado.emp_ID is not None
                else self._siguiente_id
            )
            self._siguiente_id = max(self._siguiente_id, emp_id + 1)
            self._por_emp_num[empleado.emp_num] = EmpleadoRegistro(
                emp_ID=emp_id,
                emp_num=empleado.emp_num,
                emp_reg=empleado.emp_reg,
                emp_fname=empleado.emp_fname,
                emp_lname=empleado.emp_lname,
                emp_pos=empleado.emp_pos,
                is_active=empleado.is_active,
                boss_id=empleado.boss_id,
            )

    def obtener_por_emp_num(self, emp_num: str) -> EmpleadoRegistro | None:
        emp_num_norm = normalizar_emp_num(emp_num)
        return self._por_emp_num.get(emp_num_norm)

    def listar(self, *, solo_activos: bool = False) -> list[EmpleadoRegistro]:
        _validar_booleano(solo_activos, "solo_activos")
        empleados = [
            emp
            for emp in self._por_emp_num.values()
            if not solo_activos or emp.is_active is True
        ]
        return sorted(empleados, key=lambda emp: emp.emp_num)

    def listar_reportes_directos(
        self,
        boss_emp_num: str,
        *,
        solo_activos: bool = False,
    ) -> list[EmpleadoRegistro]:
        boss_norm = normalizar_emp_num(boss_emp_num)
        _validar_booleano(solo_activos, "solo_activos")
        reportes = [
            emp
            for emp in self._por_emp_num.values()
            if emp.boss_id == boss_norm
            and (not solo_activos or emp.is_active is True)
        ]
        return sorted(reportes, key=lambda emp: emp.emp_num)

    def tiene_reportes_directos(
        self,
        boss_emp_num: str,
        *,
        solo_activos: bool = False,
    ) -> bool:
        return bool(
            self.listar_reportes_directos(
                boss_emp_num,
                solo_activos=solo_activos,
            )
        )


class RepositorioUsuariosEnMemoria(RepositorioUsuarios):
    """Fake en memoria del puerto Usuarios con soporte de fallos inyectados."""

    def __init__(self, usuarios: Iterable[Usuario] = ()) -> None:
        self._por_usr_name: dict[str, Usuario] = {}
        self._por_emp_num: dict[str, Usuario] = {}
        self._siguiente_id = 1
        self.error_en_guardar: Exception | None = None
        self.llamadas_guardar = 0
        for usuario in usuarios:
            self.guardar(usuario)
        self.llamadas_guardar = 0

    def guardar(self, usuario: Usuario) -> Usuario:
        self.llamadas_guardar += 1
        if not isinstance(usuario, Usuario):
            raise TypeError("Se esperaba una instancia de Usuario.")
        if self.error_en_guardar is not None:
            raise self.error_en_guardar
        if usuario.usr_name in self._por_usr_name:
            raise UsuarioNombreDuplicadoError(
                "Ya existe una cuenta registrada con ese nombre."
            )
        if usuario.usr_empnum in self._por_emp_num:
            raise UsuarioEmpleadoDuplicadoError(
                "El empleado ya posee una cuenta registrada."
            )

        usr_id = (
            usuario.usr_ID
            if usuario.usr_ID is not None
            else self._siguiente_id
        )
        self._siguiente_id = max(self._siguiente_id, usr_id + 1)
        guardado = Usuario(
            usr_ID=usr_id,
            usr_name=usuario.usr_name,
            usr_pwd=usuario.usr_pwd,
            usr_empnum=usuario.usr_empnum,
        )
        self._por_usr_name[guardado.usr_name] = guardado
        self._por_emp_num[guardado.usr_empnum] = guardado
        return guardado

    def obtener_por_usr_name(self, usr_name: str) -> Usuario | None:
        usr_name_norm = normalizar_usr_name(usr_name)
        return self._por_usr_name.get(usr_name_norm)

    def obtener_por_emp_num(self, emp_num: str) -> Usuario | None:
        emp_num_norm = normalizar_emp_num(emp_num)
        return self._por_emp_num.get(emp_num_norm)

    def listar(self) -> list[Usuario]:
        return sorted(
            self._por_usr_name.values(),
            key=lambda usr: usr.usr_name,
        )


class RepositorioAccionesEnMemoria(RepositorioAcciones):
    """Fake en memoria de solo lectura para el catálogo Acciones."""

    def __init__(self, acciones: Iterable[Accion] = ()) -> None:
        self._por_id: dict[int, Accion] = {
            accion.acc_ID: accion for accion in acciones
        }

    def obtener_por_id(self, acc_id: int) -> Accion | None:
        _validar_entero_positivo(acc_id, "acc_id")
        return self._por_id.get(acc_id)

    def obtener_por_nombre(self, acc_name: str) -> Accion | None:
        if not isinstance(acc_name, str) or not acc_name.strip():
            raise ValueError("El nombre de acción debe ser texto no vacío.")
        nombre = acc_name.strip()
        for accion in self._por_id.values():
            if accion.acc_name == nombre:
                return accion
        return None

    def listar(self) -> list[Accion]:
        return sorted(self._por_id.values(), key=lambda acc: acc.acc_ID)


class RepositorioFactosEnMemoria(RepositorioFactos):
    """Fake en memoria estrictamente append-only para la tabla Factos."""

    def __init__(self) -> None:
        self._factos: list[Facto] = []
        self._siguiente_id = 1
        self.error_en_registrar: Exception | None = None

    def registrar(self, facto: Facto) -> Facto:
        if not isinstance(facto, Facto):
            raise TypeError("Se esperaba una instancia de Facto.")
        if self.error_en_registrar is not None:
            raise self.error_en_registrar

        registrado = Facto(
            f_id=self._siguiente_id,
            f_action=facto.f_action,
            f_time=facto.f_time,
            f_by=facto.f_by,
            f_affected=facto.f_affected,
            f_detail=facto.f_detail,
        )
        self._siguiente_id += 1
        self._factos.append(registrado)
        return registrado

    def obtener_por_id(self, f_id: int) -> Facto | None:
        _validar_entero_positivo(f_id, "f_id")
        for facto in self._factos:
            if facto.f_id == f_id:
                return facto
        return None

    def listar(
        self,
        *,
        f_action: int | None = None,
        f_by: str | None = None,
        f_affected: str | None = None,
        limite: int | None = None,
    ) -> list[Facto]:
        if f_action is not None:
            _validar_entero_positivo(f_action, "f_action")
        f_by_norm = None if f_by is None else normalizar_emp_num(f_by)
        f_affected_norm = (
            None if f_affected is None else normalizar_emp_num(f_affected)
        )
        if limite is not None:
            _validar_entero_positivo(limite, "limite")

        filtrados = [
            facto
            for facto in self._factos
            if (f_action is None or facto.f_action == f_action)
            and (f_by_norm is None or facto.f_by == f_by_norm)
            and (
                f_affected_norm is None or facto.f_affected == f_affected_norm
            )
        ]
        ordenados = sorted(
            filtrados,
            key=lambda facto: (facto.f_time, facto.f_id or 0),
            reverse=True,
        )
        return ordenados if limite is None else ordenados[:limite]


def crear_catalogo_acciones_fake() -> RepositorioAccionesEnMemoria:
    """Construye el catálogo completo (1–11) sin depender de seed.py."""
    acciones = [
        Accion(
            acc_ID=int(accion_id),
            acc_name=nombre,
            acc_desc=f"Acción {nombre}",
        )
        for accion_id, nombre in NOMBRES_ACCIONES.items()
    ]
    return RepositorioAccionesEnMemoria(acciones)


def crear_empleados_base() -> list[EmpleadoRegistro]:
    """Jerarquía espejo de seed_desarrollo (E001–E005) en memoria."""
    return [
        EmpleadoRegistro(
            emp_num="E001",
            emp_reg="MX",
            emp_fname="Laura",
            emp_lname="Mendoza",
            emp_pos="Directora de Operaciones",
            is_active=True,
            boss_id=None,
        ),
        EmpleadoRegistro(
            emp_num="E002",
            emp_reg="MX",
            emp_fname="Carlos",
            emp_lname="Rivera",
            emp_pos="Gerente de Asistencia",
            is_active=True,
            boss_id="E001",
        ),
        EmpleadoRegistro(
            emp_num="E003",
            emp_reg="MX",
            emp_fname="Ana",
            emp_lname="López",
            emp_pos="Analista",
            is_active=True,
            boss_id="E002",
        ),
        EmpleadoRegistro(
            emp_num="E004",
            emp_reg="MX",
            emp_fname="Diego",
            emp_lname="Torres",
            emp_pos="Analista",
            is_active=True,
            boss_id="E002",
        ),
        EmpleadoRegistro(
            emp_num="E005",
            emp_reg="MX",
            emp_fname="Sofía",
            emp_lname="Vega",
            emp_pos="Ex-analista",
            is_active=False,
            boss_id="E001",
        ),
    ]


def crear_usuarios_base(
    hasher: HasherContrasenas,
    password_plano: str = "ClaveDev2026!",
) -> list[Usuario]:
    """Cuentas espejo de seed_desarrollo (E001, E002, E003)."""
    return [
        Usuario(
            usr_name="laura.mendoza",
            usr_pwd=hasher.hashear(password_plano),
            usr_empnum="E001",
        ),
        Usuario(
            usr_name="carlos.rivera",
            usr_pwd=hasher.hashear(password_plano),
            usr_empnum="E002",
        ),
        Usuario(
            usr_name="ana.lopez",
            usr_pwd=hasher.hashear(password_plano),
            usr_empnum="E003",
        ),
    ]
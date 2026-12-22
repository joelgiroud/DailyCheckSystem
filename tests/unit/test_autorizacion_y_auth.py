"""
Pruebas unitarias puras de AccionId, autorización por boss_id,
RegistrarIntentoLogin (11), Login (1) y Logout (2).
"""

from datetime import datetime, timezone
import json
from zoneinfo import ZoneInfo

import pytest

from src.application.exceptions import (
    AccionNoDisponibleError,
    CredencialesInvalidasError,
    EmpleadoNoEncontradoError,
    ErrorPersistencia,
    PermisoDenegadoError,
)
from src.application.use_cases.autorizacion import (
    AutorizacionJerarquia,
    es_supervisor,
    puede_gestionar_empleado,
)
from src.application.use_cases.login import Login
from src.application.use_cases.logout import Logout
from src.application.use_cases.registrar_intento_login import (
    RegistrarIntentoLogin,
)
from src.application.use_cases.resultados import (
    MAX_LONGITUD_PASSWORD_LOGIN,
    MENSAJE_CREDENCIALES_INVALIDAS,
)
from src.domain.acciones import NOMBRES_ACCIONES, AccionId
from src.domain.auditoria import Accion
from src.domain.identidad import EmpleadoRegistro, Usuario
from tests.unit.fakes_identidad_auditoria import (
    HasherFalso,
    RelojDeterminista,
    RepositorioAccionesEnMemoria,
    RepositorioEmpleadosRegistroEnMemoria,
    RepositorioFactosEnMemoria,
    RepositorioUsuariosEnMemoria,
    crear_catalogo_acciones_fake,
    crear_empleados_base,
    crear_usuarios_base,
)

ZONA_CDMX = ZoneInfo("America/Mexico_City")
INSTANTE_CDMX = datetime(2026, 12, 20, 12, 30, 0, tzinfo=ZONA_CDMX)
INSTANTE_UTC_ESPERADO = datetime(2026, 12, 20, 18, 30, 0, tzinfo=timezone.utc)


def _construir_entorno_auth(
    *,
    empleados_extra: list[EmpleadoRegistro] | None = None,
    usuarios_extra: list[Usuario] | None = None,
    acciones: RepositorioAccionesEnMemoria | None = None,
    reloj: RelojDeterminista | None = None,
    password_base: str = "ClaveDev2026!",
) -> tuple[
    RepositorioEmpleadosRegistroEnMemoria,
    RepositorioUsuariosEnMemoria,
    RepositorioAccionesEnMemoria,
    RepositorioFactosEnMemoria,
    HasherFalso,
    RegistrarIntentoLogin,
    Login,
    Logout,
]:
    hasher = HasherFalso()
    empleados = crear_empleados_base() + (empleados_extra or [])
    usuarios = crear_usuarios_base(hasher, password_base) + (
        usuarios_extra or []
    )
    repo_emp = RepositorioEmpleadosRegistroEnMemoria(empleados)
    repo_usr = RepositorioUsuariosEnMemoria(usuarios)
    repo_acc = acciones if acciones is not None else crear_catalogo_acciones_fake()
    repo_fac = RepositorioFactosEnMemoria()
    reloj_uso = reloj if reloj is not None else RelojDeterminista(INSTANTE_CDMX)

    intento_uc = RegistrarIntentoLogin(
        repo_acc,
        repo_fac,
        reloj=reloj_uso,
    )
    login_uc = Login(
        repo_emp,
        repo_usr,
        repo_acc,
        repo_fac,
        hasher,
        intento_uc,
        reloj=reloj_uso,
    )
    logout_uc = Logout(
        repo_emp,
        repo_usr,
        repo_acc,
        repo_fac,
        reloj=reloj_uso,
    )
    return (
        repo_emp,
        repo_usr,
        repo_acc,
        repo_fac,
        hasher,
        intento_uc,
        login_uc,
        logout_uc,
    )


def test_catalogo_acciones_dominio_inmutable() -> None:
    """Verifica IDs 1–11 exactos e inmutabilidad del mapeo de dominio."""
    assert len(AccionId) == 11
    assert AccionId.LOGIN == 1
    assert AccionId.LOGOUT == 2
    assert AccionId.CREATE_ACC == 5
    assert AccionId.REQUEST_CONT == 9
    assert AccionId.LOGIN_ATTEMPT == 11
    assert NOMBRES_ACCIONES[AccionId.ACCEPT_CORR] == "Accept_corr"
    assert NOMBRES_ACCIONES[AccionId.LOGIN_ATTEMPT] == "Login_attempt"

    with pytest.raises(TypeError):
        NOMBRES_ACCIONES[AccionId.LOGIN] = "Otro"  # type: ignore[index]


def test_es_supervisor_y_rbac_alineado_con_c4() -> None:
    """solo_activos=False por defecto; exige actor activo y sin autogestión."""
    extras = [
        EmpleadoRegistro("E010", "MX", "Héctor", "Salas", "Líder", True, None),
        EmpleadoRegistro("E011", "MX", "Marta", "Ríos", "Ex", False, "E010"),
        EmpleadoRegistro("E020", "MX", "Iván", "Paz", "Ex-jefe", False, None),
        EmpleadoRegistro("E021", "MX", "Nora", "Gil", "Analista", True, "E020"),
    ]
    repo_emp = RepositorioEmpleadosRegistroEnMemoria(
        crear_empleados_base() + extras
    )
    auth = AutorizacionJerarquia(repo_emp)

    assert es_supervisor(" e001 ", repo_emp) is True
    assert es_supervisor("E001", repo_emp, solo_activos=True) is True
    assert es_supervisor("E002", repo_emp) is True
    assert es_supervisor("E003", repo_emp) is False
    assert es_supervisor("E010", repo_emp) is True
    assert es_supervisor("E010", repo_emp, solo_activos=True) is False
    # Actor inactivo o inexistente nunca es supervisor.
    assert es_supervisor("E020", repo_emp) is False
    assert es_supervisor("E020", repo_emp, solo_activos=True) is False
    assert es_supervisor("E999", repo_emp) is False

    assert [e.emp_num for e in auth.listar_reportes_directos("E001")] == [
        "E002",
        "E005",
    ]
    assert [
        e.emp_num
        for e in auth.listar_reportes_directos("E001", solo_activos=True)
    ] == ["E002"]

    e001 = repo_emp.obtener_por_emp_num("E001")
    e002 = repo_emp.obtener_por_emp_num("E002")
    e003 = repo_emp.obtener_por_emp_num("E003")
    e020 = repo_emp.obtener_por_emp_num("E020")
    e021 = repo_emp.obtener_por_emp_num("E021")
    assert e001 and e002 and e003 and e020 and e021

    assert puede_gestionar_empleado(e001, e002) is True
    assert puede_gestionar_empleado(e001, e001) is False
    assert puede_gestionar_empleado(e001, e003) is False
    assert puede_gestionar_empleado(e020, e021) is False

    with pytest.raises(TypeError):
        puede_gestionar_empleado(e001, "E002")  # type: ignore[arg-type]

    actor, objetivo = auth.exigir_gestion_sobre_empleado(" e001 ", " e002 ")
    assert actor.emp_num == "E001" and objetivo.emp_num == "E002"

    with pytest.raises(PermisoDenegadoError):
        auth.exigir_gestion_sobre_empleado("E001", "e001")
    with pytest.raises(PermisoDenegadoError):
        auth.exigir_gestion_sobre_empleado("E999", "E999")
    with pytest.raises(PermisoDenegadoError):
        auth.exigir_gestion_sobre_empleado("E020", "E021")
    with pytest.raises(PermisoDenegadoError):
        auth.listar_reportes_directos("E020")
    with pytest.raises(PermisoDenegadoError):
        auth.exigir_gestion_sobre_empleado("E001", "E003")
    with pytest.raises(EmpleadoNoEncontradoError):
        auth.exigir_gestion_sobre_empleado("E001", "E999")


def test_listar_reportes_excluye_autoinclusion_defensiva() -> None:
    """Incluso si un repo anómalo devuelve al actor, se excluye del listado."""

    class _RepoConAutoinclusion(RepositorioEmpleadosRegistroEnMemoria):
        def listar_reportes_directos(
            self,
            boss_emp_num: str,
            *,
            solo_activos: bool = False,
        ) -> list[EmpleadoRegistro]:
            propio = self.obtener_por_emp_num(boss_emp_num)
            lista = super().listar_reportes_directos(
                boss_emp_num,
                solo_activos=solo_activos,
            )
            return ([propio] if propio else []) + lista

    repo_emp = _RepoConAutoinclusion(crear_empleados_base())
    auth = AutorizacionJerarquia(repo_emp)
    assert [e.emp_num for e in auth.listar_reportes_directos("E001")] == [
        "E002",
        "E005",
    ]


def test_registrar_intento_login_sanitiza_y_valida() -> None:
    """Redacta posibles contraseñas en usr_name y convierte CDMX a UTC."""
    _, _, repo_acc, repo_fac, _, intento_uc, _, _ = _construir_entorno_auth()

    res = intento_uc.ejecutar(
        motivo="entrada_invalida",
        usr_name="MiClaveSecreta99!",
        f_affected=None,
        cuenta_existente=False,
    )
    assert res.f_affected is None
    assert res.ocurrio_en == INSTANTE_UTC_ESPERADO

    facto = repo_fac.obtener_por_id(res.facto_id or 0)
    assert facto is not None
    assert facto.f_action == int(AccionId.LOGIN_ATTEMPT)
    assert facto.f_by is None
    assert facto.f_affected is None
    detalle = json.loads(facto.f_detail or "{}")
    assert detalle == {
        "evento": "login_attempt",
        "motivo": "entrada_invalida",
        "usr_name": None,
        "usr_name_redactado": True,
    }
    assert "MiClaveSecreta99!" not in (facto.f_detail or "")

    with pytest.raises(ValueError):
        intento_uc.ejecutar(motivo="desconocido")
    with pytest.raises(ValueError):
        intento_uc.ejecutar(
            motivo="credenciales_invalidas",
            cuenta_existente=1,  # type: ignore[arg-type]
        )

    reloj_naive = RelojDeterminista(datetime(2026, 12, 20, 12, 30, 0))
    intento_naive = RegistrarIntentoLogin(
        repo_acc,
        repo_fac,
        reloj=reloj_naive,
    )
    with pytest.raises(ValueError):
        intento_naive.ejecutar(motivo="cuenta_no_encontrada", usr_name="nadie")
    assert len(repo_fac.listar()) == 1


def test_login_exitoso_supervisor_regular_y_sin_usr_pwd() -> None:
    """Devuelve DTO seguro, rol derivado y registra Facto acción 1 en UTC."""
    _, _, _, repo_fac, _, _, login_uc, _ = _construir_entorno_auth()

    res_laura = login_uc.ejecutar("  LAURA.MENDOZA ", "ClaveDev2026!")
    assert res_laura.emp_num == "E001"
    assert res_laura.usr_name == "laura.mendoza"
    assert res_laura.es_supervisor is True
    assert res_laura.ocurrio_en == INSTANTE_UTC_ESPERADO
    assert not hasattr(res_laura, "usr_pwd")
    assert "ClaveDev2026!" not in repr(res_laura)

    res_ana = login_uc.ejecutar("ana.lopez", "ClaveDev2026!")
    assert res_ana.emp_num == "E003"
    assert res_ana.es_supervisor is False

    facto = repo_fac.obtener_por_id(res_laura.facto_id or 0)
    assert facto is not None
    assert facto.f_action == int(AccionId.LOGIN)
    assert facto.f_by == "E001"
    assert facto.f_affected == "E001"
    assert json.loads(facto.f_detail or "{}") == {
        "evento": "login",
        "usr_name": "laura.mendoza",
    }


def test_login_preserva_espacios_y_admite_password_larga_hasta_128() -> None:
    """No aplica .strip() a la contraseña y permite claves > 32 hasta 128."""
    password_espacios = " ClaveEsp1 "
    password_larga = "A" * 39 + "1"
    hasher_tmp = HasherFalso()
    extras = [
        EmpleadoRegistro("E010", "MX", "H", "S", "Líder", True, None),
        EmpleadoRegistro("E011", "MX", "M", "R", "Ex", False, "E010"),
        EmpleadoRegistro("E012", "MX", "L", "M", "Analista", True, "E001"),
    ]
    usuarios_extra = [
        Usuario("hector.salas", hasher_tmp.hashear(password_espacios), "E010"),
        Usuario("luis.mora", hasher_tmp.hashear(password_larga), "E012"),
    ]
    _, _, _, repo_fac, _, _, login_uc, _ = _construir_entorno_auth(
        empleados_extra=extras,
        usuarios_extra=usuarios_extra,
    )

    res_hector = login_uc.ejecutar("hector.salas", password_espacios)
    # Solo reporte inactivo, pero solo_activos=False alineado con C4.
    assert res_hector.es_supervisor is True

    with pytest.raises(CredencialesInvalidasError) as exc_trim:
        login_uc.ejecutar("hector.salas", password_espacios.strip())
    assert str(exc_trim.value) == MENSAJE_CREDENCIALES_INVALIDAS

    res_luis = login_uc.ejecutar("luis.mora", password_larga)
    assert res_luis.emp_num == "E012"

    intentos = repo_fac.listar(f_action=int(AccionId.LOGIN_ATTEMPT))
    assert len(intentos) == 1
    assert intentos[0].f_affected == "E010"


@pytest.mark.parametrize(
    ("usr_name", "password_plano", "motivo_esperado", "afectado_esperado"),
    [
        ("", "ClaveDev2026!", "entrada_invalida", None),
        ("   ", "ClaveDev2026!", "entrada_invalida", None),
        ("a" * 81, "ClaveDev2026!", "entrada_invalida", None),
        ("laura.mendoza", "", "entrada_invalida", None),
        ("laura.mendoza", "   ", "entrada_invalida", None),
        (
            "laura.mendoza",
            "x" * (MAX_LONGITUD_PASSWORD_LOGIN + 1),
            "entrada_invalida",
            None,
        ),
        ("no.existe", "ClaveDev2026!", "cuenta_no_encontrada", None),
        (
            "laura.mendoza",
            "Incorrecta99!",
            "credenciales_invalidas",
            "E001",
        ),
        (
            "laura.mendoza",
            " ClaveDev2026!",
            "credenciales_invalidas",
            "E001",
        ),
        ("sofia.vega", "ClaveDev2026!", "empleado_inactivo", "E005"),
    ],
)
def test_login_fallos_uniformes_delegan_en_login_attempt(
    usr_name: str,
    password_plano: str,
    motivo_esperado: str,
    afectado_esperado: str | None,
) -> None:
    """Todos los fallos lanzan el mismo mensaje y delegan en acción 11."""
    hasher_tmp = HasherFalso()
    sofia_usr = Usuario(
        usr_name="sofia.vega",
        usr_pwd=hasher_tmp.hashear("ClaveDev2026!"),
        usr_empnum="E005",
    )
    _, _, _, repo_fac, _, _, login_uc, _ = _construir_entorno_auth(
        usuarios_extra=[sofia_usr],
    )

    with pytest.raises(CredencialesInvalidasError) as exc_info:
        login_uc.ejecutar(usr_name, password_plano)

    assert str(exc_info.value) == MENSAJE_CREDENCIALES_INVALIDAS
    factos = repo_fac.listar()
    assert len(factos) == 1
    assert factos[0].f_action == int(AccionId.LOGIN_ATTEMPT)
    assert factos[0].f_by is None
    assert factos[0].f_affected == afectado_esperado
    detalle = json.loads(factos[0].f_detail or "{}")
    assert detalle["motivo"] == motivo_esperado
    if password_plano.strip():
        assert password_plano not in (factos[0].f_detail or "")


def test_login_usuario_huerfano_y_fallos_auditoria_fail_closed() -> None:
    """Usuario sin empleado no rompe FK; fallo en Factos aborta Login."""
    hasher_tmp = HasherFalso()
    huerfano = Usuario("fantasma", hasher_tmp.hashear("ClaveDev2026!"), "E999")
    _, _, _, repo_fac, _, _, login_uc, _ = _construir_entorno_auth(
        usuarios_extra=[huerfano],
    )

    with pytest.raises(CredencialesInvalidasError) as exc_info:
        login_uc.ejecutar("fantasma", "ClaveDev2026!")
    assert str(exc_info.value) == MENSAJE_CREDENCIALES_INVALIDAS
    assert repo_fac.listar()[0].f_affected is None

    repo_fac.error_en_registrar = ErrorPersistencia("DB caída")
    with pytest.raises(ErrorPersistencia):
        login_uc.ejecutar("laura.mendoza", "ClaveDev2026!")
    with pytest.raises(ErrorPersistencia):
        login_uc.ejecutar("laura.mendoza", "ClaveMala99!")


def test_login_y_logout_validan_catalogo_acciones() -> None:
    """Falla explícitamente si falta o no coincide el nombre de la acción."""
    acciones_rotas = RepositorioAccionesEnMemoria(
        [
            Accion(acc_ID=1, acc_name="login", acc_desc="Mayúsculas alteradas"),
        ]
    )
    _, _, _, _, _, _, login_uc, logout_uc = _construir_entorno_auth(
        acciones=acciones_rotas,
    )

    with pytest.raises(AccionNoDisponibleError):
        login_uc.ejecutar("laura.mendoza", "ClaveDev2026!")
    with pytest.raises(AccionNoDisponibleError):
        logout_uc.ejecutar("E001")


def test_logout_activo_inactivo_sin_cuenta_y_errores() -> None:
    """Permite cerrar sesión a inactivos/sin cuenta y propaga errores."""
    hasher_tmp = HasherFalso()
    sofia_usr = Usuario("sofia.vega", hasher_tmp.hashear("ClaveDev2026!"), "E005")
    _, _, _, repo_fac, _, _, _, logout_uc = _construir_entorno_auth(
        usuarios_extra=[sofia_usr],
    )

    res_laura = logout_uc.ejecutar(" e001 ")
    assert res_laura.emp_num == "E001"
    assert res_laura.usr_name == "laura.mendoza"
    assert res_laura.ocurrio_en == INSTANTE_UTC_ESPERADO

    res_sofia = logout_uc.ejecutar("E005")
    assert res_sofia.emp_num == "E005"
    assert res_sofia.usr_name == "sofia.vega"

    res_diego = logout_uc.ejecutar("E004")
    assert res_diego.emp_num == "E004"
    assert res_diego.usr_name is None
    facto_diego = repo_fac.obtener_por_id(res_diego.facto_id or 0)
    assert facto_diego is not None
    assert facto_diego.f_action == int(AccionId.LOGOUT)
    assert facto_diego.f_by == "E004"
    assert facto_diego.f_affected == "E004"
    assert json.loads(facto_diego.f_detail or "{}") == {
        "evento": "logout",
        "usr_name": None,
    }

    with pytest.raises(EmpleadoNoEncontradoError):
        logout_uc.ejecutar("E999")
    with pytest.raises(ValueError):
        logout_uc.ejecutar("   ")

    repo_fac.error_en_registrar = ErrorPersistencia("Sin escritura")
    with pytest.raises(ErrorPersistencia):
        logout_uc.ejecutar("E001")
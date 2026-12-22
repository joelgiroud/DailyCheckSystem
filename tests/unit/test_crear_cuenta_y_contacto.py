"""
Pruebas unitarias puras de CrearCuenta (acción 5: Create_acc) y
SolicitarContactoTI (acción 9: Request_cont).
"""

from datetime import datetime, timezone
import json
import logging
from zoneinfo import ZoneInfo

import pytest

from src.application.exceptions import (
    AccionNoDisponibleError,
    AuditoriaIncompletaError,
    CredencialesInvalidasError,
    CuentaNoPermitidaError,
    EmpleadoNoEncontradoError,
    ErrorPersistencia,
    PermisoDenegadoError,
    ReferenciaInexistenteError,
    UsuarioEmpleadoDuplicadoError,
    UsuarioNombreDuplicadoError,
)
from src.application.use_cases.crear_cuenta import CrearCuenta
from src.application.use_cases.login import Login
from src.application.use_cases.registrar_intento_login import (
    RegistrarIntentoLogin,
)
from src.application.use_cases.resultados import (
    MAX_LONGITUD_CONTACTO_TI,
    MAX_LONGITUD_MENSAJE_TI,
    MAX_LONGITUD_PASSWORD_PLANA,
    MIN_LONGITUD_PASSWORD_PLANA,
)
from src.application.use_cases.solicitar_contacto import SolicitarContactoTI
from src.domain.acciones import AccionId
from src.domain.auditoria import Accion
from src.domain.identidad import EmpleadoRegistro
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


def _construir_entorno_c5(
    *,
    empleados_extra: list[EmpleadoRegistro] | None = None,
    acciones: RepositorioAccionesEnMemoria | None = None,
    reloj: RelojDeterminista | None = None,
) -> tuple[
    RepositorioEmpleadosRegistroEnMemoria,
    RepositorioUsuariosEnMemoria,
    RepositorioAccionesEnMemoria,
    RepositorioFactosEnMemoria,
    HasherFalso,
    CrearCuenta,
    Login,
    SolicitarContactoTI,
]:
    hasher = HasherFalso()
    repo_emp = RepositorioEmpleadosRegistroEnMemoria(
        crear_empleados_base() + (empleados_extra or [])
    )
    repo_usr = RepositorioUsuariosEnMemoria(crear_usuarios_base(hasher))
    hasher.llamadas_hashear = 0
    repo_acc = (
        acciones if acciones is not None else crear_catalogo_acciones_fake()
    )
    repo_fac = RepositorioFactosEnMemoria()
    reloj_uso = reloj if reloj is not None else RelojDeterminista(INSTANTE_CDMX)

    crear_cuenta_uc = CrearCuenta(
        repo_emp,
        repo_usr,
        repo_acc,
        repo_fac,
        hasher,
        reloj=reloj_uso,
    )
    intento_uc = RegistrarIntentoLogin(repo_acc, repo_fac, reloj=reloj_uso)
    login_uc = Login(
        repo_emp,
        repo_usr,
        repo_acc,
        repo_fac,
        hasher,
        intento_uc,
        reloj=reloj_uso,
    )
    contacto_uc = SolicitarContactoTI(
        repo_emp,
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
        crear_cuenta_uc,
        login_uc,
        contacto_uc,
    )


def test_crear_cuenta_exitoso_preserva_espacios_y_permite_login() -> None:
    """Crea cuenta para E004 bajo E002, audita acción 5 y no expone usr_pwd."""
    (
        _,
        repo_usr,
        _,
        repo_fac,
        hasher,
        crear_cuenta_uc,
        login_uc,
        _,
    ) = _construir_entorno_c5()
    password_con_espacios = " Clave12 "

    res = crear_cuenta_uc.ejecutar(
        " e002 ",
        " e004 ",
        "  Diego.Torres ",
        password_con_espacios,
    )

    assert res.usr_ID is not None and res.usr_ID >= 1
    assert res.usr_name == "diego.torres"
    assert res.usr_empnum == "E004"
    assert res.creada_por == "E002"
    assert res.ocurrio_en == INSTANTE_UTC_ESPERADO
    assert not hasattr(res, "usr_pwd")
    assert password_con_espacios not in repr(res)

    guardado = repo_usr.obtener_por_emp_num("E004")
    assert guardado is not None
    assert guardado.usr_pwd != password_con_espacios
    assert hasher.verificar(guardado.usr_pwd, password_con_espacios) is True
    assert hasher.verificar(guardado.usr_pwd, password_con_espacios.strip()) is False

    facto = repo_fac.obtener_por_id(res.facto_id or 0)
    assert facto is not None
    assert facto.f_action == int(AccionId.CREATE_ACC)
    assert facto.f_by == "E002"
    assert facto.f_affected == "E004"
    assert facto.f_time == INSTANTE_UTC_ESPERADO
    assert json.loads(facto.f_detail or "{}") == {
        "evento": "create_acc",
        "usr_ID": guardado.usr_ID,
        "usr_empnum": "E004",
        "usr_name": "diego.torres",
    }
    assert password_con_espacios not in (facto.f_detail or "")
    assert guardado.usr_pwd not in (facto.f_detail or "")

    # Login funciona con los espacios exactos y falla si se recortan.
    res_login = login_uc.ejecutar("diego.torres", password_con_espacios)
    assert res_login.emp_num == "E004"
    with pytest.raises(CredencialesInvalidasError):
        login_uc.ejecutar("diego.torres", password_con_espacios.strip())


@pytest.mark.parametrize(
    "password_valida",
    [
        "Abcdef12",
        "A" * (MAX_LONGITUD_PASSWORD_PLANA - 1) + "1",
        " Clave12 ",
    ],
)
def test_crear_cuenta_limites_exactos_password_mvp(
    password_valida: str,
) -> None:
    """Acepta contraseñas entre 8 y 32 caracteres con letras y números ASCII."""
    assert MIN_LONGITUD_PASSWORD_PLANA == 8
    assert MAX_LONGITUD_PASSWORD_PLANA == 32
    _, _, _, _, _, crear_cuenta_uc, _, _ = _construir_entorno_c5()

    res = crear_cuenta_uc.ejecutar(
        "E002",
        "E004",
        "diego.torres",
        password_valida,
    )
    assert res.usr_empnum == "E004"


@pytest.mark.parametrize(
    "password_invalida",
    [
        None,
        12345678,
        "",
        "        ",
        "Abc1234",
        "A" * MAX_LONGITUD_PASSWORD_PLANA + "1",
        "SoloLetras",
        "123456789",
        "!@#$%^&*()",
        "áéíóú123",
    ],
)
def test_crear_cuenta_rechaza_password_fuera_de_politica(
    password_invalida: object,
) -> None:
    """Rechaza contraseñas inválidas sin hashear, persistir ni auditar."""
    _, repo_usr, _, repo_fac, hasher, crear_cuenta_uc, _, _ = (
        _construir_entorno_c5()
    )

    with pytest.raises(ValueError):
        crear_cuenta_uc.ejecutar(
            "E002",
            "E004",
            "diego.torres",
            password_invalida,  # type: ignore[arg-type]
        )

    assert hasher.llamadas_hashear == 0
    assert repo_usr.llamadas_guardar == 0
    assert repo_fac.listar() == []


def test_crear_cuenta_orden_rbac_estado_catalogo_y_duplicados() -> None:
    """Valida autogestión, actor activo, jerarquía, objetivo, acción y 1:1."""
    extras = [
        EmpleadoRegistro("E020", "MX", "Iván", "Paz", "Ex-jefe", False, None),
        EmpleadoRegistro("E021", "MX", "Nora", "Gil", "Analista", True, "E020"),
    ]
    _, repo_usr, _, repo_fac, hasher, crear_cuenta_uc, _, _ = (
        _construir_entorno_c5(empleados_extra=extras)
    )

    casos_error: list[tuple[str, str, str, type[Exception]]] = [
        ("E002", "e002", "diego.torres", PermisoDenegadoError),
        ("E999", "E004", "diego.torres", PermisoDenegadoError),
        ("E020", "E021", "nora.gil", PermisoDenegadoError),
        ("E002", "E999", "nadie", EmpleadoNoEncontradoError),
        ("E001", "E004", "diego.torres", PermisoDenegadoError),
        ("E001", "E005", "sofia.vega", CuentaNoPermitidaError),
        ("E002", "E003", "ana.nueva", UsuarioEmpleadoDuplicadoError),
        ("E002", "E004", "LAURA.MENDOZA", UsuarioNombreDuplicadoError),
    ]
    for actor, objetivo, usr_name, exc_esperada in casos_error:
        with pytest.raises(exc_esperada):
            crear_cuenta_uc.ejecutar(actor, objetivo, usr_name, "Clave1234")

    assert hasher.llamadas_hashear == 0
    assert repo_usr.llamadas_guardar == 0
    assert repo_fac.listar() == []

    # Catálogo sin acción 5 falla antes de hashear o guardar.
    acciones_incompletas = RepositorioAccionesEnMemoria(
        [Accion(acc_ID=1, acc_name="Login", acc_desc="Inicio sesión")]
    )
    _, repo_usr_2, _, repo_fac_2, hasher_2, crear_sin_acc, _, _ = (
        _construir_entorno_c5(acciones=acciones_incompletas)
    )
    with pytest.raises(AccionNoDisponibleError):
        crear_sin_acc.ejecutar("E002", "E004", "diego.torres", "Clave1234")
    assert hasher_2.llamadas_hashear == 0
    assert repo_usr_2.llamadas_guardar == 0
    assert repo_fac_2.listar() == []

    # Reloj naive falla antes de hashear o guardar.
    _, repo_usr_3, _, repo_fac_3, hasher_3, crear_naive, _, _ = (
        _construir_entorno_c5(
            reloj=RelojDeterminista(datetime(2026, 12, 20, 12, 30, 0))
        )
    )
    with pytest.raises(ValueError):
        crear_naive.ejecutar("E002", "E004", "diego.torres", "Clave1234")
    assert hasher_3.llamadas_hashear == 0
    assert repo_usr_3.llamadas_guardar == 0
    assert repo_fac_3.listar() == []


@pytest.mark.parametrize(
    ("error_inyectado", "error_esperado"),
    [
        (
            UsuarioNombreDuplicadoError("UNIQUE constraint: usr_name"),
            UsuarioNombreDuplicadoError,
        ),
        (
            UsuarioEmpleadoDuplicadoError("UNIQUE constraint: usr_empnum"),
            UsuarioEmpleadoDuplicadoError,
        ),
        (
            ReferenciaInexistenteError("FOREIGN KEY failed: usr_empnum"),
            EmpleadoNoEncontradoError,
        ),
    ],
)
def test_crear_cuenta_traduce_errores_carrera_en_guardar(
    error_inyectado: Exception,
    error_esperado: type[Exception],
) -> None:
    """Traduce errores de carrera sin filtrar texto interno ni registrar Facto."""
    _, repo_usr, _, repo_fac, _, crear_cuenta_uc, _, _ = (
        _construir_entorno_c5()
    )
    repo_usr.error_en_guardar = error_inyectado

    with pytest.raises(error_esperado) as exc_info:
        crear_cuenta_uc.ejecutar("E002", "E004", "diego.torres", "Clave1234")

    assert exc_info.value.__suppress_context__ is True
    assert "unique constraint" not in str(exc_info.value).lower()
    assert "foreign key" not in str(exc_info.value).lower()
    assert repo_fac.listar() == []


def test_crear_cuenta_fallo_auditoria_tras_commit_lanza_excepcion_segura(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Si Factos falla tras guardar(), expone AuditoriaIncompletaError sin secretos."""
    _, repo_usr, _, repo_fac, _, crear_cuenta_uc, _, _ = (
        _construir_entorno_c5()
    )
    password_plana = "ClaveSecreta9"
    repo_fac.error_en_registrar = ErrorPersistencia("SQLite disk full secret")

    with caplog.at_level(logging.ERROR):
        with pytest.raises(AuditoriaIncompletaError) as exc_info:
            crear_cuenta_uc.ejecutar(
                "E002",
                "E004",
                "diego.torres",
                password_plana,
            )

    creada = repo_usr.obtener_por_emp_num("E004")
    assert creada is not None
    error = exc_info.value
    assert error.__suppress_context__ is True
    assert error.operacion == "Create_acc"
    assert error.usr_empnum == "E004"
    assert error.usr_name == "diego.torres"
    assert error.usr_ID == creada.usr_ID

    texto_combinado = f"{error!s} {error!r} {caplog.text}"
    assert password_plana not in texto_combinado
    assert creada.usr_pwd not in texto_combinado
    assert "disk full secret" not in texto_combinado.lower()
    assert "diego.torres" in caplog.text
    assert "E004" in caplog.text


def test_request_cont_anonimo_y_autenticado_sin_smtp() -> None:
    """Registra Request_cont (acción 9) con f_affected=None y texto saneado."""
    _, _, _, repo_fac, _, _, _, contacto_uc = _construir_entorno_c5()

    res_anon = contacto_uc.ejecutar("  Hola\x00 soporte\r\nNecesito\tayuda\x07\x7f  ")
    assert res_anon.f_by is None
    assert res_anon.ocurrio_en == INSTANTE_UTC_ESPERADO
    assert res_anon.contacto_proporcionado is False
    esperado_anon = "Hola soporte\nNecesito\tayuda"
    assert res_anon.mensaje_longitud == len(esperado_anon)

    facto_anon = repo_fac.obtener_por_id(res_anon.facto_id or 0)
    assert facto_anon is not None
    assert facto_anon.f_action == int(AccionId.REQUEST_CONT)
    assert facto_anon.f_by is None
    assert facto_anon.f_affected is None
    assert json.loads(facto_anon.f_detail or "{}") == {
        "contacto": None,
        "evento": "request_cont",
        "mensaje": esperado_anon,
    }

    res_auth = contacto_uc.ejecutar(
        "m" * MAX_LONGITUD_MENSAJE_TI,
        actor_emp_num=" e003 ",
        contacto=" " + "c" * MAX_LONGITUD_CONTACTO_TI + " ",
    )
    assert res_auth.f_by == "E003"
    assert res_auth.contacto_proporcionado is True
    assert res_auth.mensaje_longitud == MAX_LONGITUD_MENSAJE_TI

    facto_auth = repo_fac.obtener_por_id(res_auth.facto_id or 0)
    assert facto_auth is not None
    assert facto_auth.f_by == "E003"
    assert facto_auth.f_affected is None
    detalle_auth = json.loads(facto_auth.f_detail or "{}")
    assert detalle_auth["contacto"] == "c" * MAX_LONGITUD_CONTACTO_TI

    res_contacto_vacio = contacto_uc.ejecutar(
        "Requiero apoyo",
        contacto="   ",
    )
    assert res_contacto_vacio.contacto_proporcionado is False


@pytest.mark.parametrize(
    ("mensaje", "actor_emp_num", "contacto", "exc_esperada"),
    [
        ("", None, None, ValueError),
        ("   ", None, None, ValueError),
        ("\x00\x07\x7f \t\n", None, None, ValueError),
        (123, None, None, ValueError),
        ("m" * (MAX_LONGITUD_MENSAJE_TI + 1), None, None, ValueError),
        ("Ayuda", None, "correo@ej\r\n.com", ValueError),
        ("Ayuda", None, "correo\t@ej.com", ValueError),
        ("Ayuda", None, "correo\x00@ej.com", ValueError),
        ("Ayuda", None, "c" * (MAX_LONGITUD_CONTACTO_TI + 1), ValueError),
        ("Ayuda", None, 42, ValueError),
        ("Ayuda", "", None, ValueError),
        ("Ayuda", "   ", None, ValueError),
        ("Ayuda", "E999", None, EmpleadoNoEncontradoError),
    ],
)
def test_request_cont_validaciones_y_errores(
    mensaje: object,
    actor_emp_num: str | None,
    contacto: object,
    exc_esperada: type[Exception],
) -> None:
    """Rechaza entradas inválidas, actor vacío y empleado inexistente."""
    _, _, _, repo_fac, _, _, _, contacto_uc = _construir_entorno_c5()

    with pytest.raises(exc_esperada):
        contacto_uc.ejecutar(
            mensaje,  # type: ignore[arg-type]
            actor_emp_num=actor_emp_num,
            contacto=contacto,  # type: ignore[arg-type]
        )
    assert repo_fac.listar() == []


def test_request_cont_catalogo_reloj_naive_y_fail_closed() -> None:
    """Verifica catálogo acción 9, reloj aware y propagación de error DB."""
    acciones_sin_9 = RepositorioAccionesEnMemoria(
        [Accion(acc_ID=1, acc_name="Login", acc_desc="Inicio sesión")]
    )
    _, _, _, _, _, _, _, contacto_sin_9 = _construir_entorno_c5(
        acciones=acciones_sin_9
    )
    with pytest.raises(AccionNoDisponibleError):
        contacto_sin_9.ejecutar("Necesito acceso")

    _, _, _, _, _, _, _, contacto_naive = _construir_entorno_c5(
        reloj=RelojDeterminista(datetime(2026, 12, 20, 12, 30, 0))
    )
    with pytest.raises(ValueError):
        contacto_naive.ejecutar("Necesito acceso")

    _, _, _, repo_fac, _, _, _, contacto_uc = _construir_entorno_c5()
    repo_fac.error_en_registrar = ErrorPersistencia("Sin conexión")
    with pytest.raises(ErrorPersistencia):
        contacto_uc.ejecutar("Necesito acceso")
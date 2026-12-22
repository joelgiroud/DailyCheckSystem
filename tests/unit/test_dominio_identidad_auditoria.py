"""
Pruebas unitarias puras del dominio de Identidad, Auditoría y normalizadores.

No importa Flask, SQLAlchemy, SQLite ni Werkzeug.
"""

from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from src.domain.auditoria import (
    MAX_LONGITUD_ACC_DESC,
    MAX_LONGITUD_ACC_NAME,
    Accion,
    Facto,
)
from src.domain.identidad import (
    MAX_LONGITUD_EMP_FNAME,
    MAX_LONGITUD_EMP_LNAME,
    MAX_LONGITUD_EMP_POS,
    MAX_LONGITUD_EMP_REG,
    MAX_LONGITUD_USR_PWD,
    EmpleadoRegistro,
    Usuario,
)
from src.domain.normalizadores import (
    MAX_LONGITUD_EMP_NUM,
    MAX_LONGITUD_USR_NAME,
    normalizar_emp_num,
    normalizar_usr_name,
)


def test_normalizar_emp_num_valido_y_limite() -> None:
    """Recorta, convierte a mayúsculas y permite el límite exacto de 50."""
    assert normalizar_emp_num("  e001 \t\n") == "E001"
    limite = "e" * MAX_LONGITUD_EMP_NUM
    assert normalizar_emp_num(f"  {limite}\t") == limite.upper()


@pytest.mark.parametrize(
    "valor",
    ["", "   ", "\t\r\n", "E" * (MAX_LONGITUD_EMP_NUM + 1), 123, None],
)
def test_normalizar_emp_num_invalido(valor: object) -> None:
    """Rechaza vacíos, whitespace, excesos de longitud y tipos no str."""
    with pytest.raises(ValueError):
        normalizar_emp_num(valor)  # type: ignore[arg-type]


def test_normalizar_usr_name_valido_y_limite() -> None:
    """Recorta, convierte a minúsculas y permite el límite exacto de 80."""
    assert normalizar_usr_name("  Laura.Mendoza \t\n") == "laura.mendoza"
    limite = "U" * MAX_LONGITUD_USR_NAME
    assert normalizar_usr_name(f"\t{limite}  ") == limite.lower()


@pytest.mark.parametrize(
    "valor",
    ["", "   ", "\t\n", "u" * (MAX_LONGITUD_USR_NAME + 1), 123, None],
)
def test_normalizar_usr_name_invalido(valor: object) -> None:
    """Rechaza vacíos, whitespace, excesos de longitud y tipos no str."""
    with pytest.raises(ValueError):
        normalizar_usr_name(valor)  # type: ignore[arg-type]


def test_empleado_registro_normaliza_y_es_inmutable() -> None:
    """Normaliza identificadores/textos e impide mutar atributos."""
    empleado = EmpleadoRegistro(
        emp_num=" e002 ",
        emp_reg=" MX ",
        emp_fname=" Carlos ",
        emp_lname=" Rivera\t",
        emp_pos=" Gerente ",
        boss_id=" e001\n",
        emp_ID=2,
    )

    assert empleado.emp_num == "E002"
    assert empleado.emp_reg == "MX"
    assert empleado.emp_fname == "Carlos"
    assert empleado.emp_lname == "Rivera"
    assert empleado.emp_pos == "Gerente"
    assert empleado.is_active is True
    assert empleado.boss_id == "E001"
    assert empleado.emp_ID == 2

    with pytest.raises(FrozenInstanceError):
        empleado.emp_pos = "Director"  # type: ignore[misc]


def test_empleado_registro_longitudes_limite_exactas() -> None:
    """Admite longitudes máximas exactas tras recortar espacios externos."""
    empleado = EmpleadoRegistro(
        emp_num=" " + "e" * MAX_LONGITUD_EMP_NUM + " ",
        emp_reg=" " + "R" * MAX_LONGITUD_EMP_REG + " ",
        emp_fname=" " + "N" * MAX_LONGITUD_EMP_FNAME + " ",
        emp_lname=" " + "A" * MAX_LONGITUD_EMP_LNAME + " ",
        emp_pos=" " + "P" * MAX_LONGITUD_EMP_POS + " ",
    )

    assert len(empleado.emp_num) == MAX_LONGITUD_EMP_NUM
    assert len(empleado.emp_reg) == MAX_LONGITUD_EMP_REG
    assert len(empleado.emp_fname) == MAX_LONGITUD_EMP_FNAME
    assert len(empleado.emp_lname) == MAX_LONGITUD_EMP_LNAME
    assert len(empleado.emp_pos) == MAX_LONGITUD_EMP_POS


@pytest.mark.parametrize(
    "overrides",
    [
        {"boss_id": " e001 "},
        {"emp_reg": " \t\n "},
        {"emp_reg": "R" * (MAX_LONGITUD_EMP_REG + 1)},
        {"emp_fname": ""},
        {"emp_fname": "N" * (MAX_LONGITUD_EMP_FNAME + 1)},
        {"emp_lname": "   "},
        {"emp_lname": "A" * (MAX_LONGITUD_EMP_LNAME + 1)},
        {"emp_pos": 42},
        {"emp_pos": "P" * (MAX_LONGITUD_EMP_POS + 1)},
        {"is_active": 1},
        {"emp_ID": 0},
        {"emp_ID": True},
    ],
)
def test_empleado_registro_rechaza_valores_invalidos(
    overrides: dict[str, object],
) -> None:
    """Valida autojefe, vacíos, longitudes, tipo de is_active y emp_ID."""
    datos: dict[str, object] = {
        "emp_num": "E001",
        "emp_reg": "MX",
        "emp_fname": "Laura",
        "emp_lname": "Mendoza",
        "emp_pos": "Directora",
        "is_active": True,
        "boss_id": None,
        "emp_ID": None,
    }
    datos.update(overrides)

    with pytest.raises(ValueError):
        EmpleadoRegistro(**datos)  # type: ignore[arg-type]


def test_usuario_preserva_usr_pwd_opaco_y_oculta_en_repr() -> None:
    """No recorta usr_pwd, normaliza nombres/folios y oculta hash en repr."""
    hash_opaco = "  hash-opaco-no-recortable  "
    usuario = Usuario(
        usr_name="  Laura.Mendoza\t",
        usr_pwd=hash_opaco,
        usr_empnum=" e001 ",
        usr_ID=1,
    )

    assert usuario.usr_name == "laura.mendoza"
    assert usuario.usr_empnum == "E001"
    assert usuario.usr_pwd == hash_opaco
    assert usuario.usr_ID == 1
    assert "hash-opaco-no-recortable" not in repr(usuario)
    assert "usr_pwd='***'" in repr(usuario)

    with pytest.raises(FrozenInstanceError):
        usuario.usr_name = "otra"  # type: ignore[misc]


@pytest.mark.parametrize(
    "overrides",
    [
        {"usr_name": "   "},
        {"usr_pwd": ""},
        {"usr_pwd": " \t\n "},
        {"usr_pwd": 12345},
        {"usr_pwd": "h" * (MAX_LONGITUD_USR_PWD + 1)},
        {"usr_empnum": ""},
        {"usr_ID": 0},
        {"usr_ID": -3},
        {"usr_ID": True},
    ],
)
def test_usuario_rechaza_valores_invalidos(
    overrides: dict[str, object],
) -> None:
    """Rechaza credenciales vacías/excedidas, folios inválidos y usr_ID mal."""
    datos: dict[str, object] = {
        "usr_name": "laura.mendoza",
        "usr_pwd": "scrypt:hash-valido",
        "usr_empnum": "E001",
        "usr_ID": None,
    }
    datos.update(overrides)

    with pytest.raises(ValueError):
        Usuario(**datos)  # type: ignore[arg-type]


def test_accion_conserva_mayusculas_y_es_inmutable() -> None:
    """Recorta extremos sin alterar el casing exacto de acc_name."""
    accion = Accion(
        acc_ID=6,
        acc_name="  Accept_corr\t",
        acc_desc="  Aceptar corrección ",
    )

    assert accion.acc_ID == 6
    assert accion.acc_name == "Accept_corr"
    assert accion.acc_desc == "Aceptar corrección"

    with pytest.raises(FrozenInstanceError):
        accion.acc_name = "Otra"  # type: ignore[misc]


@pytest.mark.parametrize(
    "overrides",
    [
        {"acc_ID": 0},
        {"acc_ID": -1},
        {"acc_ID": True},
        {"acc_name": " \t "},
        {"acc_name": "A" * (MAX_LONGITUD_ACC_NAME + 1)},
        {"acc_name": 10},
        {"acc_desc": ""},
        {"acc_desc": "D" * (MAX_LONGITUD_ACC_DESC + 1)},
        {"acc_desc": None},
    ],
)
def test_accion_rechaza_valores_invalidos(
    overrides: dict[str, object],
) -> None:
    """Valida acc_ID positivo estricto y textos obligatorios con límite."""
    datos: dict[str, object] = {
        "acc_ID": 1,
        "acc_name": "Login",
        "acc_desc": "Inicio sesión",
    }
    datos.update(overrides)

    with pytest.raises(ValueError):
        Accion(**datos)  # type: ignore[arg-type]


def test_facto_default_utc_y_conversion_cdmx() -> None:
    """Asigna UTC aware por defecto y normaliza zonas locales a UTC."""
    facto_default = Facto(f_action=11)
    assert facto_default.f_time.tzinfo == timezone.utc
    assert facto_default.f_time.utcoffset() == timedelta(0)
    assert facto_default.f_by is None
    assert facto_default.f_affected is None

    hora_cdmx = datetime(
        2026,
        12,
        20,
        10,
        0,
        tzinfo=ZoneInfo("America/Mexico_City"),
    )
    facto_cdmx = Facto(
        f_action=5,
        f_time=hora_cdmx,
        f_by=" e001 ",
        f_affected=" e002\t",
        f_detail="",
        f_id=1,
    )
    assert facto_cdmx.f_time == datetime(2026, 12, 20, 16, 0, tzinfo=timezone.utc)
    assert facto_cdmx.f_time.tzinfo == timezone.utc
    assert facto_cdmx.f_by == "E001"
    assert facto_cdmx.f_affected == "E002"
    assert facto_cdmx.f_detail == ""

    with pytest.raises(FrozenInstanceError):
        facto_cdmx.f_detail = "modificado"  # type: ignore[misc]


def test_facto_rechaza_naive_y_tipo_invalido() -> None:
    """Exige datetime aware para f_time y str|None para f_detail."""
    with pytest.raises(ValueError, match="aware"):
        Facto(f_action=11, f_time=datetime(2026, 12, 20, 10, 0))

    with pytest.raises(TypeError):
        Facto(
            f_action=11,
            f_time="2026-12-20T10:00:00+00:00",  # type: ignore[arg-type]
        )

    with pytest.raises(TypeError):
        Facto(f_action=11, f_detail=123)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "overrides",
    [
        {"f_action": 0},
        {"f_action": False},
        {"f_by": "   "},
        {"f_affected": "   "},
        {"f_id": 0},
        {"f_id": True},
    ],
)
def test_facto_rechaza_campos_invalidos(
    overrides: dict[str, object],
) -> None:
    """Valida f_action, f_id positivos y folios normalizables cuando existen."""
    datos: dict[str, object] = {
        "f_action": 11,
        "f_time": datetime(2026, 12, 20, 16, 0, tzinfo=timezone.utc),
        "f_by": None,
        "f_affected": None,
        "f_detail": None,
        "f_id": None,
    }
    datos.update(overrides)

    with pytest.raises(ValueError):
        Facto(**datos)  # type: ignore[arg-type]
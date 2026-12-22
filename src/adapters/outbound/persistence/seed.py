"""
Seeds idempotentes de catálogo y desarrollo para el esquema SQLite.

En C4, normalizar_emp_num(), normalizar_usr_name() y sus constantes de
longitud se promovieron a src/domain/normalizadores.py y se re-exportan
aquí sin duplicar lógica para conservar compatibilidad con las pruebas
de C3.
"""

from dataclasses import dataclass

from sqlalchemy import select
from werkzeug.security import generate_password_hash

from src.adapters.outbound.persistence.auditoria_models import AccionModel
from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,
    UsuarioModel,
)
from src.domain.normalizadores import (
    MAX_LONGITUD_EMP_NUM,
    MAX_LONGITUD_USR_NAME,
    normalizar_emp_num,
    normalizar_usr_name,
)

__all__ = [
    "CATALOGO_ACCIONES",
    "EMPLEADOS_DEV",
    "MAX_LONGITUD_EMP_NUM",
    "MAX_LONGITUD_USR_NAME",
    "USUARIOS_DEV",
    "normalizar_emp_num",
    "normalizar_usr_name",
    "seed_acciones",
    "seed_desarrollo",
]

CATALOGO_ACCIONES: tuple[tuple[int, str, str], ...] = (
    (1, "Login", "Inicio sesión"),
    (2, "Logout", "Cierre sesión"),
    (3, "Reg_entr", "Registrar entrada"),
    (4, "Reg_exit", "Registrar salida"),
    (5, "Create_acc", "Crear cuenta de usuario"),
    (6, "Accept_corr", "Aceptar corrección"),
    (7, "Decline_corr", "Rechazar corrección"),
    (8, "Request_corr", "Solicitar corrección"),
    (9, "Request_cont", "Solicitar contacto TI (enviar mensaje)"),
    (10, "Data_export", "Exportar datos"),
    (11, "Login_attempt", "Intento de login (sin actor)"),
)


@dataclass(frozen=True)
class _EmpleadoSeed:
    emp_num: str
    emp_reg: str
    emp_fname: str
    emp_lname: str
    emp_pos: str
    is_active: bool
    boss_id: str | None


@dataclass(frozen=True)
class _UsuarioSeed:
    usr_name: str
    usr_empnum: str


# Orden topológico: cada jefe precede a sus reportes para satisfacer
# PRAGMA foreign_keys = ON desde la primera inserción.
EMPLEADOS_DEV: tuple[_EmpleadoSeed, ...] = (
    _EmpleadoSeed(
        emp_num="E001",
        emp_reg="MX",
        emp_fname="Laura",
        emp_lname="Mendoza",
        emp_pos="Directora de Operaciones",
        is_active=True,
        boss_id=None,
    ),
    _EmpleadoSeed(
        emp_num="E002",
        emp_reg="MX",
        emp_fname="Carlos",
        emp_lname="Rivera",
        emp_pos="Gerente de Asistencia",
        is_active=True,
        boss_id="E001",
    ),
    _EmpleadoSeed(
        emp_num="E003",
        emp_reg="MX",
        emp_fname="Ana",
        emp_lname="López",
        emp_pos="Analista",
        is_active=True,
        boss_id="E002",
    ),
    _EmpleadoSeed(
        emp_num="E004",
        emp_reg="MX",
        emp_fname="Diego",
        emp_lname="Torres",
        emp_pos="Analista",
        is_active=True,
        boss_id="E002",
    ),
    _EmpleadoSeed(
        emp_num="E005",
        emp_reg="MX",
        emp_fname="Sofía",
        emp_lname="Vega",
        emp_pos="Ex-analista",
        is_active=False,
        boss_id="E001",
    ),
)

# E004 (activo) y E005 (inactivo) quedan deliberadamente sin cuenta.
USUARIOS_DEV: tuple[_UsuarioSeed, ...] = (
    _UsuarioSeed(usr_name="laura.mendoza", usr_empnum="E001"),
    _UsuarioSeed(usr_name="carlos.rivera", usr_empnum="E002"),
    _UsuarioSeed(usr_name="ana.lopez", usr_empnum="E003"),
)


def seed_acciones() -> int:
    """
    Inserta de forma idempotente las acciones faltantes del catálogo (1–11).

    Devuelve la cantidad de filas insertadas. No altera registros existentes.
    """
    existentes = set(
        db.session.execute(select(AccionModel.acc_ID)).scalars().all()
    )

    insertados = 0
    try:
        for acc_id, acc_name, acc_desc in CATALOGO_ACCIONES:
            if acc_id in existentes:
                continue
            db.session.add(
                AccionModel(
                    acc_ID=acc_id,
                    acc_name=acc_name,
                    acc_desc=acc_desc,
                )
            )
            insertados += 1

        if insertados > 0:
            db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return insertados


def seed_desarrollo(password_plano: str) -> tuple[int, int]:
    """
    Inserta de forma idempotente Empleados (jerarquía boss_id) y Usuarios
    ficticios de desarrollo con hash Werkzeug.

    No duplica filas ni sobrescribe hashes de contraseña existentes.
    Devuelve (empleados_insertados, usuarios_insertados).
    """
    if not isinstance(password_plano, str) or not password_plano.strip():
        raise ValueError(
            "DEV_SEED_PASSWORD no puede estar vacía cuando "
            "SEED_DEV_ENABLED está activo."
        )

    emp_existentes = set(
        db.session.execute(
            select(EmpleadoRegistroModel.emp_num)
        ).scalars().all()
    )
    usr_filas = db.session.execute(
        select(UsuarioModel.usr_empnum, UsuarioModel.usr_name)
    ).all()
    usr_empnums_existentes = {fila.usr_empnum for fila in usr_filas}
    usr_names_existentes = {fila.usr_name for fila in usr_filas}

    emp_insertados = 0
    usr_insertados = 0
    try:
        for datos in EMPLEADOS_DEV:
            emp_num = normalizar_emp_num(datos.emp_num)
            if emp_num in emp_existentes:
                continue

            boss_id = (
                None
                if datos.boss_id is None
                else normalizar_emp_num(datos.boss_id)
            )
            db.session.add(
                EmpleadoRegistroModel(
                    emp_num=emp_num,
                    emp_reg=datos.emp_reg,
                    emp_fname=datos.emp_fname,
                    emp_lname=datos.emp_lname,
                    emp_pos=datos.emp_pos,
                    is_active=datos.is_active,
                    boss_id=boss_id,
                )
            )
            # Flush por fila para respetar la jerarquía boss_id en SQLite.
            db.session.flush()
            emp_existentes.add(emp_num)
            emp_insertados += 1

        for cuenta in USUARIOS_DEV:
            usr_empnum = normalizar_emp_num(cuenta.usr_empnum)
            usr_name = normalizar_usr_name(cuenta.usr_name)
            if (
                usr_empnum in usr_empnums_existentes
                or usr_name in usr_names_existentes
            ):
                continue

            db.session.add(
                UsuarioModel(
                    usr_name=usr_name,
                    usr_pwd=generate_password_hash(password_plano),
                    usr_empnum=usr_empnum,
                )
            )
            usr_empnums_existentes.add(usr_empnum)
            usr_names_existentes.add(usr_name)
            usr_insertados += 1

        if emp_insertados > 0 or usr_insertados > 0:
            db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return emp_insertados, usr_insertados
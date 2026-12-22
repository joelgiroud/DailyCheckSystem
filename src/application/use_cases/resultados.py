"""
DTOs inmutables de salida y constantes de política para los casos de uso C5.

Ningún DTO expone usr_pwd ni contraseñas en texto plano.
"""

from dataclasses import dataclass
from datetime import datetime

MENSAJE_CREDENCIALES_INVALIDAS = "Usuario o contraseña inválidos."

MIN_LONGITUD_PASSWORD_PLANA = 8
MAX_LONGITUD_PASSWORD_PLANA = 32
MAX_LONGITUD_PASSWORD_LOGIN = 128

MAX_LONGITUD_MENSAJE_TI = 500
MAX_LONGITUD_CONTACTO_TI = 120


@dataclass(frozen=True)
class ResultadoLogin:
    """Datos seguros de sesión devueltos tras un Login exitoso."""

    usr_ID: int | None
    usr_name: str
    emp_num: str
    emp_fname: str
    emp_lname: str
    emp_pos: str
    emp_reg: str
    boss_id: str | None
    es_supervisor: bool
    facto_id: int | None
    ocurrio_en: datetime


@dataclass(frozen=True)
class ResultadoLogout:
    """Confirmación auditable del cierre de sesión (acción 2)."""

    emp_num: str
    usr_name: str | None
    facto_id: int | None
    ocurrio_en: datetime


@dataclass(frozen=True)
class ResultadoIntentoLogin:
    """Resumen del evento Login_attempt registrado en Factos (acción 11)."""

    facto_id: int | None
    ocurrio_en: datetime
    f_affected: str | None
    motivo: str


@dataclass(frozen=True)
class ResultadoCreacionCuenta:
    """Resumen seguro del alta de cuenta en Usuarios (acción 5)."""

    usr_ID: int | None
    usr_name: str
    usr_empnum: str
    creada_por: str
    facto_id: int | None
    ocurrio_en: datetime


@dataclass(frozen=True)
class ResultadoSolicitudContacto:
    """Confirmación del registro de solicitud de contacto TI (acción 9)."""

    facto_id: int | None
    f_by: str | None
    ocurrio_en: datetime
    mensaje_longitud: int
    contacto_proporcionado: bool
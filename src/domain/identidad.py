"""
Entidades puras de dominio del núcleo de Identidad: Empleados y Usuarios.

No dependen de Flask, SQLAlchemy, SQLite ni Werkzeug. El campo usr_pwd
se trata como una cadena opaca (hash ya generado en una capa superior).
"""

from dataclasses import dataclass, field

from src.domain.normalizadores import (
    normalizar_emp_num,
    normalizar_usr_name,
)

MAX_LONGITUD_EMP_REG = 50
MAX_LONGITUD_EMP_FNAME = 100
MAX_LONGITUD_EMP_LNAME = 100
MAX_LONGITUD_EMP_POS = 100
MAX_LONGITUD_USR_PWD = 255


def _normalizar_texto_obligatorio(
    valor: str,
    campo: str,
    max_longitud: int,
) -> str:
    """Valida tipo, obligatoriedad y longitud tras recortar extremos."""
    if not isinstance(valor, str):
        raise ValueError(f"El campo ({campo}) debe ser texto.")

    recortado = valor.strip()
    if not recortado:
        raise ValueError(f"El campo ({campo}) es obligatorio.")
    if len(recortado) > max_longitud:
        raise ValueError(
            f"El campo ({campo}) no puede exceder {max_longitud} caracteres."
        )
    return recortado


def _validar_id_positivo(valor: int, campo: str) -> None:
    """Exige un identificador entero estricto >= 1 (rechaza bool)."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El identificador ({campo}) debe ser un entero mayor o igual a 1."
        )


@dataclass(frozen=True)
class EmpleadoRegistro:
    """
    Representación inmutable de un empleado definitivo (tabla Empleados).

    Se nombra EmpleadoRegistro para evitar colisión con la entidad
    provisional src/domain/empleado.py mientras empleados_legacy coexiste.
    """

    emp_num: str
    emp_reg: str
    emp_fname: str
    emp_lname: str
    emp_pos: str
    is_active: bool = True
    boss_id: str | None = None
    emp_ID: int | None = None

    def __post_init__(self) -> None:
        emp_num_norm = normalizar_emp_num(self.emp_num)
        emp_reg_norm = _normalizar_texto_obligatorio(
            self.emp_reg,
            "emp_reg",
            MAX_LONGITUD_EMP_REG,
        )
        emp_fname_norm = _normalizar_texto_obligatorio(
            self.emp_fname,
            "emp_fname",
            MAX_LONGITUD_EMP_FNAME,
        )
        emp_lname_norm = _normalizar_texto_obligatorio(
            self.emp_lname,
            "emp_lname",
            MAX_LONGITUD_EMP_LNAME,
        )
        emp_pos_norm = _normalizar_texto_obligatorio(
            self.emp_pos,
            "emp_pos",
            MAX_LONGITUD_EMP_POS,
        )

        if not isinstance(self.is_active, bool):
            raise ValueError("El indicador is_active debe ser booleano.")

        boss_id_norm = (
            None if self.boss_id is None else normalizar_emp_num(self.boss_id)
        )
        if boss_id_norm is not None and boss_id_norm == emp_num_norm:
            raise ValueError(
                "Un empleado no puede ser su propio jefe (boss_id)."
            )

        if self.emp_ID is not None:
            _validar_id_positivo(self.emp_ID, "emp_ID")

        object.__setattr__(self, "emp_num", emp_num_norm)
        object.__setattr__(self, "emp_reg", emp_reg_norm)
        object.__setattr__(self, "emp_fname", emp_fname_norm)
        object.__setattr__(self, "emp_lname", emp_lname_norm)
        object.__setattr__(self, "emp_pos", emp_pos_norm)
        object.__setattr__(self, "boss_id", boss_id_norm)


@dataclass(frozen=True)
class Usuario:
    """
    Representación inmutable de una cuenta del sistema (relación 1:1).

    usr_pwd almacena un hash opaco sin recortar sus caracteres originales
    y se oculta siempre en __repr__ para evitar exposición en registros.
    """

    usr_name: str
    usr_pwd: str = field(repr=False)
    usr_empnum: str
    usr_ID: int | None = None

    def __post_init__(self) -> None:
        usr_name_norm = normalizar_usr_name(self.usr_name)

        if not isinstance(self.usr_pwd, str):
            raise ValueError(
                "El hash de contraseña (usr_pwd) debe ser texto."
            )
        if not self.usr_pwd.strip():
            raise ValueError(
                "El hash de contraseña (usr_pwd) es obligatorio."
            )
        if len(self.usr_pwd) > MAX_LONGITUD_USR_PWD:
            raise ValueError(
                f"El hash de contraseña (usr_pwd) no puede exceder "
                f"{MAX_LONGITUD_USR_PWD} caracteres."
            )

        usr_empnum_norm = normalizar_emp_num(self.usr_empnum)

        if self.usr_ID is not None:
            _validar_id_positivo(self.usr_ID, "usr_ID")

        object.__setattr__(self, "usr_name", usr_name_norm)
        object.__setattr__(self, "usr_empnum", usr_empnum_norm)

    def __repr__(self) -> str:
        return (
            f"Usuario(usr_name={self.usr_name!r}, usr_pwd='***', "
            f"usr_empnum={self.usr_empnum!r}, usr_ID={self.usr_ID!r})"
        )
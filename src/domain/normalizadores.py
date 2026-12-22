"""
Normalizadores puros del dominio para identificadores de negocio.

Promovidos desde src/adapters/outbound/persistence/seed.py en C4 para
evitar duplicación de reglas entre dominio, aplicación y seeds.

Nota: Python aplica upper()/lower() con reglas Unicode completas,
mientras que SQLite los aplica de forma predeterminada sobre ASCII.
"""

MAX_LONGITUD_EMP_NUM = 50
MAX_LONGITUD_USR_NAME = 80


def normalizar_emp_num(valor: str) -> str:
    """Normaliza emp_num a trim().upper() validando obligatoriedad y largo."""
    if not isinstance(valor, str):
        raise ValueError("El número de empleado (emp_num) debe ser texto.")

    normalizado = valor.strip().upper()
    if not normalizado:
        raise ValueError("El número de empleado (emp_num) es obligatorio.")
    if len(normalizado) > MAX_LONGITUD_EMP_NUM:
        raise ValueError(
            f"El número de empleado (emp_num) no puede exceder "
            f"{MAX_LONGITUD_EMP_NUM} caracteres."
        )
    return normalizado


def normalizar_usr_name(valor: str) -> str:
    """Normaliza usr_name a trim().lower() validando obligatoriedad y largo."""
    if not isinstance(valor, str):
        raise ValueError("El nombre de usuario (usr_name) debe ser texto.")

    normalizado = valor.strip().lower()
    if not normalizado:
        raise ValueError("El nombre de usuario (usr_name) es obligatorio.")
    if len(normalizado) > MAX_LONGITUD_USR_NAME:
        raise ValueError(
            f"El nombre de usuario (usr_name) no puede exceder "
            f"{MAX_LONGITUD_USR_NAME} caracteres."
        )
    return normalizado
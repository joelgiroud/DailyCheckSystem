"""
Constantes puras del catálogo fijo de acciones auditables (acc_ID 1–11).

Se mantienen alineadas con CATALOGO_ACCIONES en seed.py sin acoplar
src/domain/ ni src/application/ a la capa de persistencia.
"""

from collections.abc import Mapping
from enum import IntEnum
from types import MappingProxyType


class AccionId(IntEnum):
    """Identificadores estables de la tabla Acciones en el MVP."""

    LOGIN = 1
    LOGOUT = 2
    REG_ENTR = 3
    REG_EXIT = 4
    CREATE_ACC = 5
    ACCEPT_CORR = 6
    DECLINE_CORR = 7
    REQUEST_CORR = 8
    REQUEST_CONT = 9
    DATA_EXPORT = 10
    LOGIN_ATTEMPT = 11


NOMBRES_ACCIONES: Mapping[AccionId, str] = MappingProxyType(
    {
        AccionId.LOGIN: "Login",
        AccionId.LOGOUT: "Logout",
        AccionId.REG_ENTR: "Reg_entr",
        AccionId.REG_EXIT: "Reg_exit",
        AccionId.CREATE_ACC: "Create_acc",
        AccionId.ACCEPT_CORR: "Accept_corr",
        AccionId.DECLINE_CORR: "Decline_corr",
        AccionId.REQUEST_CORR: "Request_corr",
        AccionId.REQUEST_CONT: "Request_cont",
        AccionId.DATA_EXPORT: "Data_export",
        AccionId.LOGIN_ATTEMPT: "Login_attempt",
    }
)
"""
Caso de uso de solicitud de contacto con TI (acción 9: Request_cont).

En el MVP registra únicamente el mensaje y el contacto opcional en
Factos.f_detail (JSON), sin envío real de correo ni dependencias SMTP.
"""

from src.application.exceptions import EmpleadoNoEncontradoError
from src.application.ports.auditoria import (
    RepositorioAcciones,
    RepositorioFactos,
)
from src.application.ports.identidad import RepositorioEmpleadosRegistro
from src.application.use_cases.auditoria_helpers import (
    RelojUTC,
    contiene_caracteres_control,
    obtener_instante_utc,
    reloj_utc_actual,
    resolver_accion,
    serializar_detalle_facto,
)
from src.application.use_cases.resultados import (
    MAX_LONGITUD_CONTACTO_TI,
    MAX_LONGITUD_MENSAJE_TI,
    ResultadoSolicitudContacto,
)
from src.domain.acciones import AccionId
from src.domain.auditoria import Facto
from src.domain.normalizadores import normalizar_emp_num


def _limpiar_mensaje(mensaje: str) -> str:
    """
    Normaliza CRLF/CR a LF, elimina caracteres de control (salvo \\n y \\t)
    y valida obligatoriedad y longitud máxima.
    """
    if not isinstance(mensaje, str):
        raise ValueError("El mensaje de contacto debe ser texto.")

    normalizado = mensaje.replace("\r\n", "\n").replace("\r", "\n")
    sin_controles = "".join(
        caracter
        for caracter in normalizado
        if ord(caracter) in (9, 10) or (32 <= ord(caracter) != 127)
    )
    recortado = sin_controles.strip()
    if not recortado:
        raise ValueError("El mensaje de contacto es obligatorio.")
    if len(recortado) > MAX_LONGITUD_MENSAJE_TI:
        raise ValueError(
            f"El mensaje de contacto no puede exceder "
            f"{MAX_LONGITUD_MENSAJE_TI} caracteres."
        )
    return recortado


def _validar_contacto_opcional(contacto: str | None) -> str | None:
    """Valida el medio de contacto opcional rechazando caracteres de control."""
    if contacto is None:
        return None
    if not isinstance(contacto, str):
        raise ValueError("El dato de contacto debe ser texto o None.")
    if contiene_caracteres_control(contacto):
        raise ValueError(
            "El dato de contacto contiene caracteres no permitidos."
        )

    recortado = contacto.strip()
    if not recortado:
        return None
    if len(recortado) > MAX_LONGITUD_CONTACTO_TI:
        raise ValueError(
            f"El dato de contacto no puede exceder "
            f"{MAX_LONGITUD_CONTACTO_TI} caracteres."
        )
    return recortado


class SolicitarContactoTI:
    """Registra eventos Request_cont (acción 9) en modo anónimo o autenticado."""

    def __init__(
        self,
        repositorio_empleados: RepositorioEmpleadosRegistro,
        repositorio_acciones: RepositorioAcciones,
        repositorio_factos: RepositorioFactos,
        *,
        reloj: RelojUTC = reloj_utc_actual,
    ) -> None:
        self.repositorio_empleados = repositorio_empleados
        self.repositorio_acciones = repositorio_acciones
        self.repositorio_factos = repositorio_factos
        self._reloj = reloj

    def ejecutar(
        self,
        mensaje: str,
        *,
        actor_emp_num: str | None = None,
        contacto: str | None = None,
    ) -> ResultadoSolicitudContacto:
        """
        Registra la solicitud en Factos con f_affected=None.

        Si actor_emp_num es None se registra de forma anónima (f_by=None);
        si se informa, se normaliza y verifica su existencia en Empleados
        (no se interpreta cadena vacía como None).
        """
        mensaje_limpio = _limpiar_mensaje(mensaje)
        contacto_limpio = _validar_contacto_opcional(contacto)

        if actor_emp_num is None:
            f_by: str | None = None
        else:
            actor_norm = normalizar_emp_num(actor_emp_num)
            actor = self.repositorio_empleados.obtener_por_emp_num(actor_norm)
            if actor is None:
                raise EmpleadoNoEncontradoError(
                    "El empleado solicitante no existe."
                )
            f_by = actor.emp_num

        accion = resolver_accion(
            self.repositorio_acciones,
            AccionId.REQUEST_CONT,
        )
        ahora_utc = obtener_instante_utc(self._reloj)

        f_detail = serializar_detalle_facto(
            {
                "contacto": contacto_limpio,
                "evento": "request_cont",
                "mensaje": mensaje_limpio,
            }
        )
        facto = Facto(
            f_action=accion.acc_ID,
            f_time=ahora_utc,
            f_by=f_by,
            f_affected=None,
            f_detail=f_detail,
        )
        registrado = self.repositorio_factos.registrar(facto)

        return ResultadoSolicitudContacto(
            facto_id=registrado.f_id,
            f_by=registrado.f_by,
            ocurrio_en=registrado.f_time,
            mensaje_longitud=len(mensaje_limpio),
            contacto_proporcionado=contacto_limpio is not None,
        )
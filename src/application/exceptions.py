"""
Excepciones tipadas de la capa de aplicación.

Permiten que los casos de uso y adaptadores de entrada manejen errores
de negocio e integridad sin depender de excepciones de SQLAlchemy ni
de detalles internos de SQLite.
"""

from datetime import date, datetime


class ErrorAplicacion(Exception):
    """Base para errores controlados de la capa de aplicación."""


class ErrorPersistencia(ErrorAplicacion):
    """Error genérico al interactuar con el mecanismo de persistencia."""


class ErrorIntegridadDatos(ErrorPersistencia):
    """Violación de una restricción de integridad en almacenamiento."""


class RegistroDuplicadoError(ErrorIntegridadDatos):
    """Intento de persistir un registro que infringe una unicidad."""


class UsuarioNombreDuplicadoError(RegistroDuplicadoError):
    """Ya existe una cuenta registrada con el mismo usr_name."""


class UsuarioEmpleadoDuplicadoError(RegistroDuplicadoError):
    """El empleado indicado ya posee una cuenta vinculada (relación 1:1)."""


class ReferenciaInexistenteError(ErrorIntegridadDatos):
    """Una llave foránea apunta a una entidad que no existe."""


class OperacionNoPermitidaError(ErrorIntegridadDatos):
    """La operación viola una regla de inmutabilidad o restricción RESTRICT."""


class ErrorAutenticacion(ErrorAplicacion):
    """Base para errores controlados durante autenticación."""


class CredencialesInvalidasError(ErrorAutenticacion):
    """Fallo uniforme de autenticación sin enumeración de usuarios."""


class ErrorAutorizacion(ErrorAplicacion):
    """Base para errores controlados de autorización (RBAC por boss_id)."""


class PermisoDenegadoError(ErrorAutorizacion):
    """El actor carece de permisos activos o jerárquicos para la operación."""


class EmpleadoNoEncontradoError(ErrorAplicacion):
    """El empleado referenciado no existe en el registro definitivo."""


class CuentaNoPermitidaError(ErrorAplicacion):
    """No es posible operar sobre la cuenta por el estado del empleado."""


class AccionNoDisponibleError(ErrorAplicacion):
    """La acción requerida no existe o no coincide en el catálogo Acciones."""


class AuditoriaIncompletaError(ErrorAplicacion):
    """
    La operación principal ya se confirmó en persistencia, pero falló
    el registro posterior del evento correspondiente en Factos.
    """

    def __init__(
        self,
        mensaje: str,
        *,
        operacion: str,
        usr_empnum: str,
        usr_name: str,
        usr_ID: int | None,
    ) -> None:
        super().__init__(mensaje)
        self.operacion = operacion
        self.usr_empnum = usr_empnum
        self.usr_name = usr_name
        self.usr_ID = usr_ID


class MarcajeDuplicadoRecienteError(ErrorAplicacion):
    """
    Se intentó registrar un marcaje dentro de la ventana global de
    antirrebote (debounce) del empleado.
    """

    def __init__(
        self,
        mensaje: str,
        *,
        emp_num: str,
        m_type: str,
        debounce_segundos: int,
        segundos_restantes: int,
        ultimo_m_type: str,
    ) -> None:
        super().__init__(mensaje)
        self.emp_num = emp_num
        self.m_type = m_type
        self.debounce_segundos = debounce_segundos
        self.segundos_restantes = segundos_restantes
        self.ultimo_m_type = ultimo_m_type


class MarcajeNoPermitidoError(ErrorAplicacion):
    """No es posible registrar marcajes por el estado del empleado objetivo."""


class SecuenciaMarcajeInvalidaError(ErrorAplicacion):
    """
    El marcaje solicitado infringe la máquina de estados diaria
    (entrada -> salida) o encuentra una secuencia inconsistente.
    """

    def __init__(
        self,
        mensaje: str,
        *,
        emp_num: str,
        m_type: str,
        estado_actual: str,
        fecha_local: date,
    ) -> None:
        super().__init__(mensaje)
        self.emp_num = emp_num
        self.m_type = m_type
        self.estado_actual = estado_actual
        self.fecha_local = fecha_local


class AuditoriaMarcajeIncompletaError(ErrorAplicacion):
    """
    El marcaje crudo ya se confirmó en persistencia, pero falló el
    registro posterior del evento correspondiente en Factos.
    """

    def __init__(
        self,
        mensaje: str,
        *,
        operacion: str,
        m_id: int | None,
        m_emp: str,
        m_by: str,
        m_type: str,
        m_time: datetime,
    ) -> None:
        super().__init__(mensaje)
        self.operacion = operacion
        self.m_id = m_id
        self.m_emp = m_emp
        self.m_by = m_by
        self.m_type = m_type
        self.m_time = m_time


class SolicitudDuplicadaError(RegistroDuplicadoError):
    """
    Ya existe una solicitud registrada para el mismo marcaje o para la
    misma combinación (solicitante, fecha local, tipo) en olvidos,
    incluyendo solicitudes previas rechazadas (sin reintentos).
    """


class SolicitudNoEncontradaError(ErrorAplicacion):
    """La solicitud de marcaje indicada no existe."""


class SolicitudNoPermitidaError(ErrorAplicacion):
    """La solicitud infringe reglas de elegibilidad, propiedad o tiempo."""


class SolicitudYaDecididaError(ErrorAplicacion):
    """Se intentó aprobar o rechazar una solicitud que ya no está pendiente."""

    def __init__(
        self,
        mensaje: str,
        *,
        sol_ID: int,
        estado_actual: str,
    ) -> None:
        super().__init__(mensaje)
        self.sol_ID = sol_ID
        self.estado_actual = estado_actual


class ConflictoSecuenciaSolicitudError(ErrorAplicacion):
    """
    Aprobar la solicitud dejaría una o más fechas locales afectadas con
    una secuencia diaria inconsistente.
    """

    def __init__(
        self,
        mensaje: str,
        *,
        sol_ID: int,
        emp_num: str,
        fecha_local: date,
        estado_resultante: str,
    ) -> None:
        super().__init__(mensaje)
        self.sol_ID = sol_ID
        self.emp_num = emp_num
        self.fecha_local = fecha_local
        self.estado_resultante = estado_resultante


class AuditoriaSolicitudIncompletaError(ErrorAplicacion):
    """
    La solicitud o su decisión ya se confirmó en persistencia, pero falló
    el registro posterior del evento correspondiente en Factos.
    """

    def __init__(
        self,
        mensaje: str,
        *,
        operacion: str,
        sol_ID: int | None,
        sol_requester_id: str,
        sol_approver_id: str | None,
        sol_status: str,
        sol_event_id: int | None,
        sol_eventtype: str,
        sol_newtime: datetime,
    ) -> None:
        super().__init__(mensaje)
        self.operacion = operacion
        self.sol_ID = sol_ID
        self.sol_requester_id = sol_requester_id
        self.sol_approver_id = sol_approver_id
        self.sol_status = sol_status
        self.sol_event_id = sol_event_id
        self.sol_eventtype = sol_eventtype
        self.sol_newtime = sol_newtime
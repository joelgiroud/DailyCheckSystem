"""
Casos de uso puros para solicitudes de corrección y olvido de marcaje:
- SolicitarCorreccion (AccionId.REQUEST_CORR = 8)
- AprobarSolicitud (AccionId.ACCEPT_CORR = 6)
- RechazarSolicitud (AccionId.DECLINE_CORR = 7)

Respeta RBAC dinámico por boss_id (sin autoaprobación ni autorrechazo),
no reintentos tras refused, auditoría en Factos y cero UPDATE/DELETE
sobre Marcajes ni Factos. No importa settings.py ni infraestructura.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.application.exceptions import (
    AuditoriaSolicitudIncompletaError,
    ConflictoSecuenciaSolicitudError,
    ErrorAplicacion,
    PermisoDenegadoError,
    SolicitudDuplicadaError,
    SolicitudNoEncontradaError,
    SolicitudNoPermitidaError,
    SolicitudYaDecididaError,
)
from src.application.ports.auditoria import (
    RepositorioAcciones,
    RepositorioFactos,
)
from src.application.ports.identidad import RepositorioEmpleadosRegistro
from src.application.ports.marcajes import RepositorioMarcajes
from src.application.ports.solicitudes_marcaje import (
    RepositorioSolicitudesMarcaje,
)
from src.application.use_cases.auditoria_helpers import (
    RelojUTC,
    contiene_caracteres_control,
    obtener_instante_utc,
    reloj_utc_actual,
    resolver_accion,
    serializar_detalle_facto,
)
from src.application.use_cases.autorizacion import AutorizacionJerarquia
from src.application.use_cases.proyeccion_marcajes import proyectar_eventos
from src.domain.acciones import AccionId
from src.domain.auditoria import Accion, Facto
from src.domain.jornada import (
    EstadoDiaMarcaje,
    determinar_estado_dia,
    rango_utc_para_fecha,
)
from src.domain.marcaje import TIPOS_MARCAJE_MVP, normalizar_m_type
from src.domain.normalizadores import normalizar_emp_num
from src.domain.solicitud_marcaje import (
    MAX_LONGITUD_SOL_DESCRIPTION,
    EstadoSolicitud,
    SolicitudMarcaje,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResultadoSolicitudCorreccion:
    """Resumen seguro de una solicitud recién registrada (acción 8)."""

    sol_ID: int | None
    sol_event_id: int | None
    sol_requester_id: str
    sol_status: EstadoSolicitud
    sol_prevtime: datetime | None
    sol_newtime: datetime
    sol_fecha_local: date
    sol_eventtype: str
    sol_created_at: datetime
    es_olvido: bool
    accion_id: int
    facto_id: int | None


@dataclass(frozen=True)
class ResultadoDecisionSolicitud:
    """Resumen seguro de una aprobación (6) o rechazo (7)."""

    sol_ID: int | None
    sol_event_id: int | None
    sol_requester_id: str
    sol_approver_id: str | None
    sol_status: EstadoSolicitud
    sol_prevtime: datetime | None
    sol_newtime: datetime
    sol_fecha_local: date
    sol_eventtype: str
    sol_decided_at: datetime | None
    es_olvido: bool
    accion_id: int
    facto_id: int | None


def _validar_id_positivo(valor: int, campo: str) -> int:
    """Exige un entero mayor o igual a 1 descartando booleanos."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El campo ({campo}) debe ser un entero mayor o igual a 1."
        )
    return valor


def _normalizar_instante_utc(valor: datetime, campo: str) -> datetime:
    """Exige datetime aware y lo normaliza a UTC."""
    if not isinstance(valor, datetime):
        raise TypeError(
            f"El campo ({campo}) debe ser una instancia de datetime."
        )
    if valor.tzinfo is None or valor.utcoffset() is None:
        raise ValueError(
            f"El campo ({campo}) debe tener zona horaria (aware)."
        )
    return valor.astimezone(timezone.utc)


def _validar_timezone(timezone_nombre: str) -> tuple[str, ZoneInfo]:
    """Valida que timezone exista en zoneinfo/tzdata."""
    if not isinstance(timezone_nombre, str) or not timezone_nombre.strip():
        raise ValueError("timezone debe ser texto no vacío.")

    nombre_limpio = timezone_nombre.strip()
    try:
        return nombre_limpio, ZoneInfo(nombre_limpio)
    except ZoneInfoNotFoundError:
        raise ValueError(
            f"Zona horaria inválida o no disponible: {nombre_limpio}."
        ) from None


def _limpiar_descripcion(sol_description: str) -> str:
    """Normaliza CRLF, valida obligatoriedad, longitud y caracteres seguros."""
    if not isinstance(sol_description, str):
        raise ValueError("El motivo de la solicitud debe ser texto.")

    limpio = sol_description.replace("\r\n", "\n").strip()
    if not limpio:
        raise ValueError("El motivo de la solicitud es obligatorio.")
    if len(limpio) > MAX_LONGITUD_SOL_DESCRIPTION:
        raise ValueError(
            f"El motivo de la solicitud no puede exceder "
            f"{MAX_LONGITUD_SOL_DESCRIPTION} caracteres."
        )
    if contiene_caracteres_control(limpio, permitir_saltos_y_tab=True):
        raise ValueError(
            "El motivo de la solicitud contiene caracteres no permitidos."
        )
    return limpio


def _auditar_facto_solicitud(
    *,
    repositorio_factos: RepositorioFactos,
    accion: Accion,
    f_by: str,
    f_time: datetime,
    persistida: SolicitudMarcaje,
    incluir_motivo_longitud: bool,
) -> int | None:
    """
    Registra el evento en Factos sin duplicar texto libre ni filtrar
    detalles internos si falla la auditoría tras confirmar la solicitud.
    """
    payload: dict[str, object] = {
        "es_olvido": persistida.es_olvido,
        "sol_ID": persistida.sol_ID,
        "sol_event_id": persistida.sol_event_id,
        "sol_eventtype": persistida.sol_eventtype,
        "sol_fecha_local": persistida.sol_fecha_local.isoformat(),
        "sol_newtime": persistida.sol_newtime.isoformat(
            timespec="microseconds"
        ),
        "sol_prevtime": (
            None
            if persistida.sol_prevtime is None
            else persistida.sol_prevtime.isoformat(timespec="microseconds")
        ),
        "sol_requester_id": persistida.sol_requester_id,
        "sol_status": persistida.sol_status.value,
    }
    if persistida.sol_approver_id is not None:
        payload["sol_approver_id"] = persistida.sol_approver_id
    if incluir_motivo_longitud:
        payload["motivo_longitud"] = len(persistida.sol_description)

    facto = Facto(
        f_action=accion.acc_ID,
        f_time=f_time,
        f_by=f_by,
        f_affected=persistida.sol_requester_id,
        f_detail=serializar_detalle_facto(payload),
    )

    try:
        registrado = repositorio_factos.registrar(facto)
        return registrado.f_id
    except ErrorAplicacion as error:
        logger.error(
            "Solicitud sol_ID=%s persistida (requester=%s, approver=%s, "
            "status=%s, event_id=%s, type=%s), pero falló la auditoría en "
            "Factos (%s: %s).",
            persistida.sol_ID,
            persistida.sol_requester_id,
            persistida.sol_approver_id,
            persistida.sol_status.value,
            persistida.sol_event_id,
            persistida.sol_eventtype,
            accion.acc_name,
            type(error).__name__,
        )
        raise AuditoriaSolicitudIncompletaError(
            "La operación sobre la solicitud se confirmó, pero no fue "
            "posible completar el registro de auditoría.",
            operacion=accion.acc_name,
            sol_ID=persistida.sol_ID,
            sol_requester_id=persistida.sol_requester_id,
            sol_approver_id=persistida.sol_approver_id,
            sol_status=persistida.sol_status.value,
            sol_event_id=persistida.sol_event_id,
            sol_eventtype=persistida.sol_eventtype,
            sol_newtime=persistida.sol_newtime,
        ) from None


class SolicitarCorreccion:
    """
    Registra una solicitud pendiente de corrección u olvido (acción 8).

    Bloquea empleados inactivos, empleados raíz sin supervisor directo
    (boss_id=None), horas futuras, correcciones sin cambio y cualquier
    reintento sobre el mismo marcaje u olvido (incluso tras refused).
    """

    def __init__(
        self,
        repositorio_empleados: RepositorioEmpleadosRegistro,
        repositorio_marcajes: RepositorioMarcajes,
        repositorio_solicitudes: RepositorioSolicitudesMarcaje,
        repositorio_acciones: RepositorioAcciones,
        repositorio_factos: RepositorioFactos,
        *,
        timezone: str = "America/Mexico_City",
        reloj: RelojUTC = reloj_utc_actual,
    ) -> None:
        self.repositorio_empleados = repositorio_empleados
        self.repositorio_marcajes = repositorio_marcajes
        self.repositorio_solicitudes = repositorio_solicitudes
        self.repositorio_acciones = repositorio_acciones
        self.repositorio_factos = repositorio_factos
        self._timezone_nombre, self._zona = _validar_timezone(timezone)
        self._reloj = reloj

    def ejecutar(
        self,
        *,
        actor_emp_num: str,
        sol_newtime: datetime,
        sol_description: str,
        sol_event_id: int | None = None,
        sol_eventtype: str | None = None,
        sol_prevtime: datetime | None = None,
    ) -> ResultadoSolicitudCorreccion:
        """Valida, persiste la solicitud pendiente y audita Request_corr."""
        actor_norm = normalizar_emp_num(actor_emp_num)
        descripcion_limpia = _limpiar_descripcion(sol_description)
        newtime_utc = _normalizar_instante_utc(sol_newtime, "sol_newtime")

        eventtype_param_norm: str | None = None
        prevtime_param_utc: datetime | None = None
        if sol_event_id is None:
            if sol_prevtime is not None:
                raise ValueError(
                    "Una solicitud de olvido no debe incluir sol_prevtime."
                )
            if sol_eventtype is None:
                raise ValueError(
                    "sol_eventtype es obligatorio en solicitudes de olvido."
                )
            eventtype_param_norm = normalizar_m_type(sol_eventtype)
            if eventtype_param_norm not in TIPOS_MARCAJE_MVP:
                raise ValueError(
                    f"El tipo de marcaje '{eventtype_param_norm}' no está "
                    f"soportado en el MVP."
                )
        else:
            sol_event_id = _validar_id_positivo(sol_event_id, "sol_event_id")
            if sol_eventtype is not None:
                eventtype_param_norm = normalizar_m_type(sol_eventtype)
                if eventtype_param_norm not in TIPOS_MARCAJE_MVP:
                    raise ValueError(
                        f"El tipo de marcaje '{eventtype_param_norm}' no "
                        f"está soportado en el MVP."
                    )
            if sol_prevtime is not None:
                prevtime_param_utc = _normalizar_instante_utc(
                    sol_prevtime,
                    "sol_prevtime",
                )

        requester = self.repositorio_empleados.obtener_por_emp_num(actor_norm)
        if requester is None:
            raise PermisoDenegadoError(
                "El actor no existe en el registro definitivo."
            )
        if requester.is_active is not True:
            raise SolicitudNoPermitidaError(
                "No se pueden crear solicitudes para un empleado inactivo."
            )
        if requester.boss_id is None:
            raise SolicitudNoPermitidaError(
                "No cuentas con un supervisor directo asignado para "
                "resolver solicitudes."
            )

        accion = resolver_accion(
            self.repositorio_acciones,
            AccionId.REQUEST_CORR,
        )
        ahora_utc = obtener_instante_utc(self._reloj)
        if newtime_utc > ahora_utc:
            raise SolicitudNoPermitidaError(
                "La hora propuesta no puede estar en el futuro."
            )

        sol_fecha_local = newtime_utc.astimezone(self._zona).date()

        if sol_event_id is not None:
            marcaje = self.repositorio_marcajes.obtener_por_id(sol_event_id)
            if marcaje is None or marcaje.m_emp != requester.emp_num:
                raise SolicitudNoPermitidaError(
                    "No es posible solicitar una corrección para el marcaje "
                    "indicado."
                )
            if marcaje.m_type not in TIPOS_MARCAJE_MVP:
                raise ValueError(
                    f"El tipo de marcaje '{marcaje.m_type}' no está "
                    f"soportado en el MVP."
                )
            if (
                eventtype_param_norm is not None
                and eventtype_param_norm != marcaje.m_type
            ):
                raise SolicitudNoPermitidaError(
                    "El tipo de marcaje no coincide con el marcaje original."
                )
            if (
                prevtime_param_utc is not None
                and prevtime_param_utc != marcaje.m_time
            ):
                raise SolicitudNoPermitidaError(
                    "La hora previa no coincide con el marcaje original."
                )
            if newtime_utc == marcaje.m_time:
                raise SolicitudNoPermitidaError(
                    "La hora propuesta debe ser distinta a la hora original "
                    "del marcaje."
                )
            if (
                self.repositorio_solicitudes.obtener_por_event_id(sol_event_id)
                is not None
            ):
                raise SolicitudDuplicadaError(
                    "Ya existe una solicitud registrada para este marcaje."
                )
            eventtype_final = marcaje.m_type
            prevtime_final: datetime | None = marcaje.m_time
        else:
            assert eventtype_param_norm is not None
            if (
                self.repositorio_solicitudes.obtener_olvido(
                    requester.emp_num,
                    sol_fecha_local,
                    eventtype_param_norm,
                )
                is not None
            ):
                raise SolicitudDuplicadaError(
                    "Ya existe una solicitud de olvido para esta fecha y tipo "
                    "de marcaje."
                )
            eventtype_final = eventtype_param_norm
            prevtime_final = None

        persistida = self.repositorio_solicitudes.crear(
            SolicitudMarcaje(
                sol_requester_id=requester.emp_num,
                sol_description=descripcion_limpia,
                sol_newtime=newtime_utc,
                sol_fecha_local=sol_fecha_local,
                sol_eventtype=eventtype_final,
                sol_status=EstadoSolicitud.PENDIENTE,
                sol_event_id=sol_event_id,
                sol_prevtime=prevtime_final,
                sol_created_at=ahora_utc,
            )
        )

        facto_id = _auditar_facto_solicitud(
            repositorio_factos=self.repositorio_factos,
            accion=accion,
            f_by=requester.emp_num,
            f_time=persistida.sol_created_at,
            persistida=persistida,
            incluir_motivo_longitud=True,
        )

        return ResultadoSolicitudCorreccion(
            sol_ID=persistida.sol_ID,
            sol_event_id=persistida.sol_event_id,
            sol_requester_id=persistida.sol_requester_id,
            sol_status=persistida.sol_status,
            sol_prevtime=persistida.sol_prevtime,
            sol_newtime=persistida.sol_newtime,
            sol_fecha_local=persistida.sol_fecha_local,
            sol_eventtype=persistida.sol_eventtype,
            sol_created_at=persistida.sol_created_at,
            es_olvido=persistida.es_olvido,
            accion_id=accion.acc_ID,
            facto_id=facto_id,
        )


class AprobarSolicitud:
    """
    Aprueba una solicitud pendiente (acción 6) como supervisor directo activo.

    Bloquea la aprobación si deja cualquier fecha local afectada en estado
    INCONSISTENTE y realiza transición condicional atómica sin tocar Marcajes.
    """

    def __init__(
        self,
        repositorio_empleados: RepositorioEmpleadosRegistro,
        repositorio_marcajes: RepositorioMarcajes,
        repositorio_solicitudes: RepositorioSolicitudesMarcaje,
        repositorio_acciones: RepositorioAcciones,
        repositorio_factos: RepositorioFactos,
        *,
        timezone: str = "America/Mexico_City",
        reloj: RelojUTC = reloj_utc_actual,
    ) -> None:
        self.repositorio_empleados = repositorio_empleados
        self.repositorio_marcajes = repositorio_marcajes
        self.repositorio_solicitudes = repositorio_solicitudes
        self.repositorio_acciones = repositorio_acciones
        self.repositorio_factos = repositorio_factos
        self._autorizacion = AutorizacionJerarquia(repositorio_empleados)
        self._timezone_nombre, self._zona = _validar_timezone(timezone)
        self._reloj = reloj

    def ejecutar(
        self,
        *,
        actor_emp_num: str,
        sol_ID: int,
    ) -> ResultadoDecisionSolicitud:
        """Valida RBAC/secuencia, aprueba atómicamente y audita acción 6."""
        actor_norm = normalizar_emp_num(actor_emp_num)
        sol_id_validado = _validar_id_positivo(sol_ID, "sol_ID")

        solicitud = self.repositorio_solicitudes.obtener_por_id(
            sol_id_validado
        )
        if solicitud is None:
            raise SolicitudNoEncontradaError(
                "La solicitud indicada no existe."
            )

        actor, _requester = self._autorizacion.exigir_gestion_sobre_empleado(
            actor_norm,
            solicitud.sol_requester_id,
        )

        if solicitud.sol_status is not EstadoSolicitud.PENDIENTE:
            raise SolicitudYaDecididaError(
                "La solicitud ya fue resuelta anteriormente.",
                sol_ID=sol_id_validado,
                estado_actual=solicitud.sol_status.value,
            )

        accion = resolver_accion(
            self.repositorio_acciones,
            AccionId.ACCEPT_CORR,
        )
        ahora_utc = obtener_instante_utc(self._reloj)
        if ahora_utc < solicitud.sol_created_at:
            raise ValueError(
                "La fecha de decisión no puede ser anterior a la creación "
                "de la solicitud."
            )

        if solicitud.sol_eventtype not in TIPOS_MARCAJE_MVP:
            raise ValueError(
                f"El tipo de marcaje '{solicitud.sol_eventtype}' no está "
                f"soportado en el MVP."
            )

        if solicitud.sol_event_id is not None:
            marcaje = self.repositorio_marcajes.obtener_por_id(
                solicitud.sol_event_id
            )
            if (
                marcaje is None
                or marcaje.m_emp != solicitud.sol_requester_id
                or marcaje.m_type != solicitud.sol_eventtype
                or marcaje.m_time != solicitud.sol_prevtime
            ):
                raise SolicitudNoPermitidaError(
                    "El marcaje original no coincide con la solicitud "
                    "registrada."
                )

        candidata = SolicitudMarcaje(
            sol_ID=sol_id_validado,
            sol_requester_id=solicitud.sol_requester_id,
            sol_description=solicitud.sol_description,
            sol_newtime=solicitud.sol_newtime,
            sol_fecha_local=solicitud.sol_fecha_local,
            sol_eventtype=solicitud.sol_eventtype,
            sol_status=EstadoSolicitud.APROBADA,
            sol_event_id=solicitud.sol_event_id,
            sol_prevtime=solicitud.sol_prevtime,
            sol_approver_id=actor.emp_num,
            sol_created_at=solicitud.sol_created_at,
            sol_decided_at=ahora_utc,
        )

        fechas_afectadas: set[date] = {
            solicitud.sol_fecha_local,
            solicitud.sol_newtime.astimezone(self._zona).date(),
        }
        if solicitud.sol_prevtime is not None:
            fechas_afectadas.add(
                solicitud.sol_prevtime.astimezone(self._zona).date()
            )

        for fecha in sorted(fechas_afectadas):
            inicio_utc, fin_utc = rango_utc_para_fecha(
                fecha,
                self._timezone_nombre,
            )
            marcajes_dia = (
                self.repositorio_marcajes.listar_por_empleado_en_rango(
                    solicitud.sol_requester_id,
                    inicio_utc,
                    fin_utc,
                )
            )
            aprobadas_dia = (
                self.repositorio_solicitudes.listar_aprobadas_en_rango(
                    solicitud.sol_requester_id,
                    inicio_utc,
                    fin_utc,
                )
            )
            eventos_resultantes = proyectar_eventos(
                marcajes_dia,
                [*aprobadas_dia, candidata],
                inicio_utc,
                fin_utc,
            )
            estado_resultante = determinar_estado_dia(eventos_resultantes)
            if estado_resultante is EstadoDiaMarcaje.INCONSISTENTE:
                raise ConflictoSecuenciaSolicitudError(
                    "No es posible aprobar la solicitud porque dejaría la "
                    "secuencia diaria inconsistente.",
                    sol_ID=sol_id_validado,
                    emp_num=solicitud.sol_requester_id,
                    fecha_local=fecha,
                    estado_resultante=estado_resultante.value,
                )

        persistida = self.repositorio_solicitudes.decidir(
            sol_ID=sol_id_validado,
            nuevo_estado=EstadoSolicitud.APROBADA,
            approver_emp_num=actor.emp_num,
            decided_at_utc=ahora_utc,
        )

        facto_id = _auditar_facto_solicitud(
            repositorio_factos=self.repositorio_factos,
            accion=accion,
            f_by=actor.emp_num,
            f_time=persistida.sol_decided_at or ahora_utc,
            persistida=persistida,
            incluir_motivo_longitud=False,
        )

        return ResultadoDecisionSolicitud(
            sol_ID=persistida.sol_ID,
            sol_event_id=persistida.sol_event_id,
            sol_requester_id=persistida.sol_requester_id,
            sol_approver_id=persistida.sol_approver_id,
            sol_status=persistida.sol_status,
            sol_prevtime=persistida.sol_prevtime,
            sol_newtime=persistida.sol_newtime,
            sol_fecha_local=persistida.sol_fecha_local,
            sol_eventtype=persistida.sol_eventtype,
            sol_decided_at=persistida.sol_decided_at,
            es_olvido=persistida.es_olvido,
            accion_id=accion.acc_ID,
            facto_id=facto_id,
        )


class RechazarSolicitud:
    """
    Rechaza una solicitud pendiente (acción 7) como supervisor directo activo.

    Una solicitud rechazada queda cerrada definitivamente (sin reintentos
    para ese mismo marcaje u olvido).
    """

    def __init__(
        self,
        repositorio_empleados: RepositorioEmpleadosRegistro,
        repositorio_solicitudes: RepositorioSolicitudesMarcaje,
        repositorio_acciones: RepositorioAcciones,
        repositorio_factos: RepositorioFactos,
        *,
        reloj: RelojUTC = reloj_utc_actual,
    ) -> None:
        self.repositorio_empleados = repositorio_empleados
        self.repositorio_solicitudes = repositorio_solicitudes
        self.repositorio_acciones = repositorio_acciones
        self.repositorio_factos = repositorio_factos
        self._autorizacion = AutorizacionJerarquia(repositorio_empleados)
        self._reloj = reloj

    def ejecutar(
        self,
        *,
        actor_emp_num: str,
        sol_ID: int,
    ) -> ResultadoDecisionSolicitud:
        """Valida RBAC, rechaza atómicamente y audita Decline_corr (7)."""
        actor_norm = normalizar_emp_num(actor_emp_num)
        sol_id_validado = _validar_id_positivo(sol_ID, "sol_ID")

        solicitud = self.repositorio_solicitudes.obtener_por_id(
            sol_id_validado
        )
        if solicitud is None:
            raise SolicitudNoEncontradaError(
                "La solicitud indicada no existe."
            )

        actor, _requester = self._autorizacion.exigir_gestion_sobre_empleado(
            actor_norm,
            solicitud.sol_requester_id,
        )

        if solicitud.sol_status is not EstadoSolicitud.PENDIENTE:
            raise SolicitudYaDecididaError(
                "La solicitud ya fue resuelta anteriormente.",
                sol_ID=sol_id_validado,
                estado_actual=solicitud.sol_status.value,
            )

        accion = resolver_accion(
            self.repositorio_acciones,
            AccionId.DECLINE_CORR,
        )
        ahora_utc = obtener_instante_utc(self._reloj)
        if ahora_utc < solicitud.sol_created_at:
            raise ValueError(
                "La fecha de decisión no puede ser anterior a la creación "
                "de la solicitud."
            )

        persistida = self.repositorio_solicitudes.decidir(
            sol_ID=sol_id_validado,
            nuevo_estado=EstadoSolicitud.RECHAZADA,
            approver_emp_num=actor.emp_num,
            decided_at_utc=ahora_utc,
        )

        facto_id = _auditar_facto_solicitud(
            repositorio_factos=self.repositorio_factos,
            accion=accion,
            f_by=actor.emp_num,
            f_time=persistida.sol_decided_at or ahora_utc,
            persistida=persistida,
            incluir_motivo_longitud=False,
        )

        return ResultadoDecisionSolicitud(
            sol_ID=persistida.sol_ID,
            sol_event_id=persistida.sol_event_id,
            sol_requester_id=persistida.sol_requester_id,
            sol_approver_id=persistida.sol_approver_id,
            sol_status=persistida.sol_status,
            sol_prevtime=persistida.sol_prevtime,
            sol_newtime=persistida.sol_newtime,
            sol_fecha_local=persistida.sol_fecha_local,
            sol_eventtype=persistida.sol_eventtype,
            sol_decided_at=persistida.sol_decided_at,
            es_olvido=persistida.es_olvido,
            accion_id=accion.acc_ID,
            facto_id=facto_id,
        )
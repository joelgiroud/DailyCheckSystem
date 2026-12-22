"""
Caso de uso puro para registrar marcajes de entrada y salida (acciones 3 y 4).

Aplica autorización (marcaje propio o supervisor directo por boss_id),
antirrebote global configurable por empleado, máquina de estados diaria en
zona horaria local y auditoría inmutable en Factos sin importar
src/config/settings.py ni dependencias de infraestructura.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
import logging
import math
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.application.exceptions import (
    AuditoriaMarcajeIncompletaError,
    ErrorAplicacion,
    MarcajeDuplicadoRecienteError,
    MarcajeNoPermitidoError,
    PermisoDenegadoError,
    SecuenciaMarcajeInvalidaError,
)
from src.application.ports.auditoria import (
    RepositorioAcciones,
    RepositorioFactos,
)
from src.application.ports.identidad import RepositorioEmpleadosRegistro
from src.application.ports.marcajes import RepositorioMarcajes
from src.application.use_cases.auditoria_helpers import (
    RelojUTC,
    obtener_instante_utc,
    reloj_utc_actual,
    resolver_accion,
    serializar_detalle_facto,
)
from src.application.use_cases.autorizacion import AutorizacionJerarquia
from src.domain.acciones import AccionId
from src.domain.auditoria import Facto
from src.domain.jornada import (
    EstadoDiaMarcaje,
    EventoMarcajeLike,
    rango_utc_para_fecha,
    validar_transicion_diaria,
)
from src.domain.marcaje import (
    TIPO_ENTRADA,
    TIPOS_MARCAJE_MVP,
    Marcaje,
    normalizar_m_type,
)
from src.domain.normalizadores import normalizar_emp_num

logger = logging.getLogger(__name__)

ObtenerEventosDia = Callable[
    [str, datetime, datetime],
    Sequence[EventoMarcajeLike],
]


@dataclass(frozen=True)
class ResultadoRegistroMarcaje:
    """Resumen seguro del marcaje persistido y su evento de auditoría."""

    m_id: int | None
    m_emp: str
    m_by: str
    m_type: str
    m_time: datetime
    accion_id: int
    facto_id: int | None
    por_supervisor: bool
    estado_dia_resultante: EstadoDiaMarcaje
    fecha_local: date


def _validar_debounce_segundos(valor: int) -> int:
    """Exige un entero mayor o igual a 0 (descartando booleanos)."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 0:
        raise ValueError(
            "debounce_segundos debe ser un entero mayor o igual a 0."
        )
    return valor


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


class RegistrarMarcaje:
    """
    Registra eventos "entrada" (Reg_entr=3) o "salida" (Reg_exit=4).

    La costura opcional obtener_eventos_dia permite que C9 inyecte la
    proyección combinada (Marcajes + olvidos aprobados) sin reescribir
    este caso de uso.
    """

    def __init__(
        self,
        repositorio_empleados: RepositorioEmpleadosRegistro,
        repositorio_marcajes: RepositorioMarcajes,
        repositorio_acciones: RepositorioAcciones,
        repositorio_factos: RepositorioFactos,
        *,
        debounce_segundos: int = 60,
        timezone: str = "America/Mexico_City",
        reloj: RelojUTC = reloj_utc_actual,
        obtener_eventos_dia: ObtenerEventosDia | None = None,
    ) -> None:
        self.repositorio_empleados = repositorio_empleados
        self.repositorio_marcajes = repositorio_marcajes
        self.repositorio_acciones = repositorio_acciones
        self.repositorio_factos = repositorio_factos
        self._autorizacion = AutorizacionJerarquia(repositorio_empleados)
        self._debounce_segundos = _validar_debounce_segundos(debounce_segundos)
        self._timezone_nombre, self._zona = _validar_timezone(timezone)
        self._reloj = reloj

        if obtener_eventos_dia is None:
            self._obtener_eventos_dia: ObtenerEventosDia = (
                repositorio_marcajes.listar_por_empleado_en_rango
            )
        elif callable(obtener_eventos_dia):
            self._obtener_eventos_dia = obtener_eventos_dia
        else:
            raise TypeError(
                "obtener_eventos_dia debe ser invocable o None."
            )

    def ejecutar(
        self,
        *,
        actor_emp_num: str,
        m_type: str,
        target_emp_num: str | None = None,
    ) -> ResultadoRegistroMarcaje:
        """
        Valida y persiste un marcaje MVP y audita la acción en Factos.

        Orden estricto:
        1) normalización y validación de m_type MVP;
        2) autorización (propia o supervisor directo) y target activo;
        3) resolución de acción (3 o 4) en catálogo Acciones;
        4) obtención de reloj UTC aware;
        5) antirrebote global por m_emp;
        6) máquina de estados diaria en fecha calendario local;
        7) inserción en Marcajes y auditoría posterior en Factos.
        """
        actor_norm = normalizar_emp_num(actor_emp_num)
        target_norm = (
            actor_norm
            if target_emp_num is None
            else normalizar_emp_num(target_emp_num)
        )
        m_type_norm = normalizar_m_type(m_type)
        if m_type_norm not in TIPOS_MARCAJE_MVP:
            raise ValueError(
                f"El tipo de marcaje '{m_type_norm}' no está soportado en el "
                f"MVP."
            )

        por_supervisor = target_norm != actor_norm
        if not por_supervisor:
            actor = self.repositorio_empleados.obtener_por_emp_num(actor_norm)
            if actor is None:
                raise PermisoDenegadoError(
                    "El actor no existe en el registro definitivo."
                )
            if actor.is_active is not True:
                raise MarcajeNoPermitidoError(
                    "No se pueden registrar marcajes para un empleado inactivo."
                )
            target = actor
        else:
            actor, target = self._autorizacion.exigir_gestion_sobre_empleado(
                actor_norm,
                target_norm,
            )
            if target.is_active is not True:
                raise MarcajeNoPermitidoError(
                    "No se pueden registrar marcajes para un empleado inactivo."
                )

        accion_id = (
            AccionId.REG_ENTR
            if m_type_norm == TIPO_ENTRADA
            else AccionId.REG_EXIT
        )
        accion = resolver_accion(self.repositorio_acciones, accion_id)
        ahora_utc = obtener_instante_utc(self._reloj)

        if self._debounce_segundos > 0:
            ultimo = self.repositorio_marcajes.obtener_ultimo_por_empleado(
                target.emp_num,
                m_type=None,
            )
            if ultimo is not None:
                delta = (ahora_utc - ultimo.m_time).total_seconds()
                if 0 <= delta < self._debounce_segundos:
                    segundos_restantes = max(
                        1,
                        math.ceil(self._debounce_segundos - delta),
                    )
                    raise MarcajeDuplicadoRecienteError(
                        f"Ya se registró un marcaje recientemente; espera "
                        f"{segundos_restantes} segundos antes de intentarlo "
                        f"de nuevo.",
                        emp_num=target.emp_num,
                        m_type=m_type_norm,
                        debounce_segundos=self._debounce_segundos,
                        segundos_restantes=segundos_restantes,
                        ultimo_m_type=ultimo.m_type,
                    )

        fecha_local = ahora_utc.astimezone(self._zona).date()
        inicio_dia_utc, fin_dia_utc = rango_utc_para_fecha(
            fecha_local,
            self._timezone_nombre,
        )
        eventos_dia = self._obtener_eventos_dia(
            target.emp_num,
            inicio_dia_utc,
            fin_dia_utc,
        )
        transicion = validar_transicion_diaria(eventos_dia, m_type_norm)
        if not transicion.permitido or transicion.estado_resultante is None:
            raise SecuenciaMarcajeInvalidaError(
                transicion.motivo
                or "La secuencia diaria no permite registrar este marcaje.",
                emp_num=target.emp_num,
                m_type=m_type_norm,
                estado_actual=transicion.estado_actual.value,
                fecha_local=fecha_local,
            )

        persistido = self.repositorio_marcajes.registrar(
            Marcaje(
                m_emp=target.emp_num,
                m_by=actor.emp_num,
                m_type=m_type_norm,
                m_time=ahora_utc,
            )
        )

        f_detail = serializar_detalle_facto(
            {
                "m_by": actor.emp_num,
                "m_emp": target.emp_num,
                "m_id": persistido.m_id,
                "m_time": persistido.m_time.isoformat(
                    timespec="microseconds"
                ),
                "m_type": persistido.m_type,
                "por_supervisor": por_supervisor,
            }
        )
        facto = Facto(
            f_action=accion.acc_ID,
            f_time=persistido.m_time,
            f_by=actor.emp_num,
            f_affected=target.emp_num,
            f_detail=f_detail,
        )

        try:
            facto_registrado = self.repositorio_factos.registrar(facto)
        except ErrorAplicacion as error:
            logger.error(
                "Marcaje m_id=%s persistido (m_emp=%s, m_by=%s, m_type=%s), "
                "pero falló la auditoría en Factos (%s: %s).",
                persistido.m_id,
                persistido.m_emp,
                persistido.m_by,
                persistido.m_type,
                accion.acc_name,
                type(error).__name__,
            )
            raise AuditoriaMarcajeIncompletaError(
                "El marcaje se registró, pero no fue posible completar el "
                "registro de auditoría.",
                operacion=accion.acc_name,
                m_id=persistido.m_id,
                m_emp=persistido.m_emp,
                m_by=persistido.m_by,
                m_type=persistido.m_type,
                m_time=persistido.m_time,
            ) from None

        return ResultadoRegistroMarcaje(
            m_id=persistido.m_id,
            m_emp=persistido.m_emp,
            m_by=persistido.m_by,
            m_type=persistido.m_type,
            m_time=persistido.m_time,
            accion_id=accion.acc_ID,
            facto_id=facto_registrado.f_id,
            por_supervisor=por_supervisor,
            estado_dia_resultante=transicion.estado_resultante,
            fecha_local=fecha_local,
        )
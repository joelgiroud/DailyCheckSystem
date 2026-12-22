"""
Implementación SQLAlchemy del puerto RepositorioSolicitudesMarcaje.

Traduce entre SolicitudMarcajeModel y SolicitudMarcaje sin exponer
objetos ORM fuera de persistencia ni permitir borrado físico, reversión
o doble decisión sobre una solicitud ya resuelta.
"""

from collections.abc import Sequence
from datetime import date, datetime, timezone

from sqlalchemy import and_, func, or_, select, update

from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.errores import (
    manejar_errores_persistencia,
)
from src.adapters.outbound.persistence.solicitudes_models import (
    SolicitudMarcajeModel,
)
from src.application.exceptions import (
    SolicitudNoEncontradaError,
    SolicitudNoPermitidaError,
    SolicitudYaDecididaError,
)
from src.application.ports.solicitudes_marcaje import (
    RepositorioSolicitudesMarcaje,
)
from src.domain.marcaje import normalizar_m_type
from src.domain.normalizadores import normalizar_emp_num
from src.domain.solicitud_marcaje import EstadoSolicitud, SolicitudMarcaje


def _validar_id_positivo(valor: int, campo: str) -> int:
    """Exige un entero mayor o igual a 1 descartando booleanos."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El campo ({campo}) debe ser un entero mayor o igual a 1."
        )
    return valor


def _normalizar_instante_utc(valor: datetime, campo: str) -> datetime:
    """Exige datetime con zona horaria (aware) y lo normaliza a UTC."""
    if not isinstance(valor, datetime):
        raise TypeError(
            f"El campo ({campo}) debe ser una instancia de datetime."
        )
    if valor.tzinfo is None or valor.utcoffset() is None:
        raise ValueError(
            f"El campo ({campo}) debe tener zona horaria (aware)."
        )
    return valor.astimezone(timezone.utc)


def _normalizar_rango_utc(
    desde_utc: datetime,
    hasta_utc: datetime,
) -> tuple[datetime, datetime]:
    """Valida que [desde_utc, hasta_utc) sea aware con desde < hasta."""
    desde_norm = _normalizar_instante_utc(desde_utc, "desde_utc")
    hasta_norm = _normalizar_instante_utc(hasta_utc, "hasta_utc")
    if desde_norm >= hasta_norm:
        raise ValueError(
            "desde_utc debe ser estrictamente anterior a hasta_utc."
        )
    return desde_norm, hasta_norm


def _normalizar_lista_emp_nums(emp_nums: Sequence[str]) -> list[str]:
    """Valida una secuencia de emp_num (rechaza str/bytes) y deduplica."""
    if isinstance(emp_nums, (str, bytes, bytearray)):
        raise TypeError(
            "requester_emp_nums debe ser una secuencia de cadenas, "
            "no un texto."
        )
    return sorted({normalizar_emp_num(emp_num) for emp_num in emp_nums})


def _validar_estado_opcional(
    estado: EstadoSolicitud | None,
) -> EstadoSolicitud | None:
    """Permite None o una instancia válida de EstadoSolicitud."""
    if estado is not None and not isinstance(estado, EstadoSolicitud):
        raise ValueError(
            "El estado debe ser una instancia de EstadoSolicitud o None."
        )
    return estado


class RepositorioSolicitudesMarcajeSQLAlchemy(RepositorioSolicitudesMarcaje):
    """Persistencia SQLAlchemy/SQLite de la tabla Solicitudes_marcaje."""

    def crear(self, solicitud: SolicitudMarcaje) -> SolicitudMarcaje:
        """
        Inserta una solicitud pendiente nueva (sol_ID debe ser None) y
        devuelve la entidad persistida con sol_ID asignado.
        """
        if not isinstance(solicitud, SolicitudMarcaje):
            raise TypeError(
                "solicitud debe ser una instancia de SolicitudMarcaje."
            )
        if solicitud.sol_ID is not None:
            raise ValueError(
                "Una solicitud nueva no debe incluir sol_ID asignado."
            )
        if solicitud.sol_status is not EstadoSolicitud.PENDIENTE:
            raise ValueError(
                "Solo se pueden crear solicitudes en estado 'pending'."
            )

        modelo = SolicitudMarcajeModel(
            sol_event_id=solicitud.sol_event_id,
            sol_requester_id=solicitud.sol_requester_id,
            sol_approver_id=None,
            sol_status=EstadoSolicitud.PENDIENTE.value,
            sol_description=solicitud.sol_description,
            sol_prevtime=solicitud.sol_prevtime,
            sol_newtime=solicitud.sol_newtime,
            sol_fecha_local=solicitud.sol_fecha_local,
            sol_eventtype=solicitud.sol_eventtype,
            sol_created_at=solicitud.sol_created_at,
            sol_decided_at=None,
        )

        with manejar_errores_persistencia():
            db.session.add(modelo)
            db.session.commit()

        return self._convertir_a_entidad(modelo)

    def obtener_por_id(self, sol_ID: int) -> SolicitudMarcaje | None:
        """Devuelve una solicitud por sol_ID entero >= 1, o None."""
        sol_id_val = _validar_id_positivo(sol_ID, "sol_ID")
        consulta = select(SolicitudMarcajeModel).where(
            SolicitudMarcajeModel.sol_ID == sol_id_val
        )
        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()
        return None if modelo is None else self._convertir_a_entidad(modelo)

    def obtener_por_event_id(
        self,
        sol_event_id: int,
    ) -> SolicitudMarcaje | None:
        """
        Devuelve la solicitud única (en cualquier estado) asociada al
        marcaje sol_event_id, o None si no existe.
        """
        event_id_val = _validar_id_positivo(sol_event_id, "sol_event_id")
        # is_not(None) permite a SQLite usar el índice parcial único.
        consulta = select(SolicitudMarcajeModel).where(
            SolicitudMarcajeModel.sol_event_id == event_id_val,
            SolicitudMarcajeModel.sol_event_id.is_not(None),
        )
        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()
        return None if modelo is None else self._convertir_a_entidad(modelo)

    def obtener_olvido(
        self,
        sol_requester_id: str,
        sol_fecha_local: date,
        sol_eventtype: str,
    ) -> SolicitudMarcaje | None:
        """
        Devuelve la solicitud de olvido única (sol_event_id IS NULL, en
        cualquier estado) para (sol_requester_id, sol_fecha_local,
        sol_eventtype), o None si no existe.
        """
        emp_norm = normalizar_emp_num(sol_requester_id)
        if isinstance(sol_fecha_local, datetime) or not isinstance(
            sol_fecha_local,
            date,
        ):
            raise TypeError(
                "El campo (sol_fecha_local) debe ser una instancia de date."
            )
        type_norm = normalizar_m_type(sol_eventtype)

        consulta = select(SolicitudMarcajeModel).where(
            SolicitudMarcajeModel.sol_event_id.is_(None),
            SolicitudMarcajeModel.sol_requester_id == emp_norm,
            SolicitudMarcajeModel.sol_fecha_local == sol_fecha_local,
            SolicitudMarcajeModel.sol_eventtype == type_norm,
        )
        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()
        return None if modelo is None else self._convertir_a_entidad(modelo)

    def decidir(
        self,
        *,
        sol_ID: int,
        nuevo_estado: EstadoSolicitud,
        approver_emp_num: str,
        decided_at_utc: datetime,
    ) -> SolicitudMarcaje:
        """
        Transiciona atómicamente una solicitud de 'pending' a 'approved'
        o 'refused', impidiendo doble decisión y autoaprobación.
        """
        sol_id_val = _validar_id_positivo(sol_ID, "sol_ID")
        if not isinstance(nuevo_estado, EstadoSolicitud) or nuevo_estado not in (
            EstadoSolicitud.APROBADA,
            EstadoSolicitud.RECHAZADA,
        ):
            raise ValueError(
                "nuevo_estado debe ser EstadoSolicitud.APROBADA o "
                "EstadoSolicitud.RECHAZADA."
            )
        approver_norm = normalizar_emp_num(approver_emp_num)
        decided_norm = _normalizar_instante_utc(
            decided_at_utc,
            "decided_at_utc",
        )

        sentencia = (
            update(SolicitudMarcajeModel)
            .where(
                SolicitudMarcajeModel.sol_ID == sol_id_val,
                SolicitudMarcajeModel.sol_status
                == EstadoSolicitud.PENDIENTE.value,
                SolicitudMarcajeModel.sol_requester_id != approver_norm,
                SolicitudMarcajeModel.sol_created_at <= decided_norm,
            )
            .values(
                sol_status=nuevo_estado.value,
                sol_approver_id=approver_norm,
                sol_decided_at=decided_norm,
            )
        )

        with manejar_errores_persistencia():
            resultado = db.session.execute(sentencia)
            if resultado.rowcount == 0:
                existente = db.session.execute(
                    select(SolicitudMarcajeModel).where(
                        SolicitudMarcajeModel.sol_ID == sol_id_val
                    )
                ).scalar_one_or_none()

                if existente is None:
                    raise SolicitudNoEncontradaError(
                        "La solicitud indicada no existe."
                    )
                if existente.sol_status != EstadoSolicitud.PENDIENTE.value:
                    raise SolicitudYaDecididaError(
                        "La solicitud ya fue resuelta anteriormente.",
                        sol_ID=sol_id_val,
                        estado_actual=existente.sol_status,
                    )
                if existente.sol_requester_id == approver_norm:
                    raise SolicitudNoPermitidaError(
                        "El aprobador no puede decidir su propia solicitud."
                    )
                if decided_norm < existente.sol_created_at:
                    raise ValueError(
                        "La fecha de decisión (sol_decided_at) no puede ser "
                        "anterior a sol_created_at."
                    )
                raise SolicitudYaDecididaError(
                    "No fue posible actualizar el estado de la solicitud.",
                    sol_ID=sol_id_val,
                    estado_actual=existente.sol_status,
                )

            db.session.commit()
            actualizada = db.session.execute(
                select(SolicitudMarcajeModel)
                .where(SolicitudMarcajeModel.sol_ID == sol_id_val)
                .execution_options(populate_existing=True)
            ).scalar_one()

        return self._convertir_a_entidad(actualizada)

    def listar_por_solicitante(
        self,
        requester_emp_num: str,
        *,
        estado: EstadoSolicitud | None = None,
        desde_utc: datetime | None = None,
        hasta_utc: datetime | None = None,
    ) -> list[SolicitudMarcaje]:
        """
        Lista solicitudes propias en orden sol_created_at DESC, sol_ID DESC.
        Si se envía rango UTC, filtra sol_created_at en [desde_utc, hasta_utc).
        """
        emp_norm = normalizar_emp_num(requester_emp_num)
        estado_val = _validar_estado_opcional(estado)

        if (desde_utc is None) != (hasta_utc is None):
            raise ValueError(
                "desde_utc y hasta_utc deben proporcionarse juntos."
            )

        condiciones = [SolicitudMarcajeModel.sol_requester_id == emp_norm]
        if estado_val is not None:
            condiciones.append(
                SolicitudMarcajeModel.sol_status == estado_val.value
            )
        if desde_utc is not None and hasta_utc is not None:
            desde_norm, hasta_norm = _normalizar_rango_utc(
                desde_utc,
                hasta_utc,
            )
            condiciones.append(
                SolicitudMarcajeModel.sol_created_at >= desde_norm
            )
            condiciones.append(
                SolicitudMarcajeModel.sol_created_at < hasta_norm
            )

        consulta = (
            select(SolicitudMarcajeModel)
            .where(*condiciones)
            .order_by(
                SolicitudMarcajeModel.sol_created_at.desc(),
                SolicitudMarcajeModel.sol_ID.desc(),
            )
        )
        with manejar_errores_persistencia():
            modelos = db.session.execute(consulta).scalars().all()
        return [self._convertir_a_entidad(modelo) for modelo in modelos]

    def listar_por_solicitantes(
        self,
        requester_emp_nums: Sequence[str],
        *,
        estado: EstadoSolicitud | None = None,
    ) -> list[SolicitudMarcaje]:
        """
        Lista solicitudes de reportes directos. Una secuencia vacía retorna [].
        Orden ASC si estado == PENDIENTE (cola FIFO) y DESC en otro caso.
        """
        estado_val = _validar_estado_opcional(estado)
        emp_nums_norm = _normalizar_lista_emp_nums(requester_emp_nums)
        if not emp_nums_norm:
            return []

        condiciones = [
            SolicitudMarcajeModel.sol_requester_id.in_(emp_nums_norm)
        ]
        if estado_val is not None:
            condiciones.append(
                SolicitudMarcajeModel.sol_status == estado_val.value
            )

        if estado_val is EstadoSolicitud.PENDIENTE:
            orden = (
                SolicitudMarcajeModel.sol_created_at.asc(),
                SolicitudMarcajeModel.sol_ID.asc(),
            )
        else:
            orden = (
                SolicitudMarcajeModel.sol_created_at.desc(),
                SolicitudMarcajeModel.sol_ID.desc(),
            )

        consulta = (
            select(SolicitudMarcajeModel)
            .where(*condiciones)
            .order_by(*orden)
        )
        with manejar_errores_persistencia():
            modelos = db.session.execute(consulta).scalars().all()
        return [self._convertir_a_entidad(modelo) for modelo in modelos]

    def listar_aprobadas_en_rango(
        self,
        requester_emp_num: str,
        desde_utc: datetime,
        hasta_utc: datetime,
    ) -> list[SolicitudMarcaje]:
        """
        Lista solicitudes aprobadas donde sol_newtime o sol_prevtime caiga
        en [desde_utc, hasta_utc), en orden sol_newtime ASC, sol_ID ASC.
        """
        emp_norm = normalizar_emp_num(requester_emp_num)
        desde_norm, hasta_norm = _normalizar_rango_utc(desde_utc, hasta_utc)

        consulta = (
            select(SolicitudMarcajeModel)
            .where(
                SolicitudMarcajeModel.sol_requester_id == emp_norm,
                SolicitudMarcajeModel.sol_status
                == EstadoSolicitud.APROBADA.value,
                or_(
                    and_(
                        SolicitudMarcajeModel.sol_newtime >= desde_norm,
                        SolicitudMarcajeModel.sol_newtime < hasta_norm,
                    ),
                    and_(
                        SolicitudMarcajeModel.sol_prevtime.is_not(None),
                        SolicitudMarcajeModel.sol_prevtime >= desde_norm,
                        SolicitudMarcajeModel.sol_prevtime < hasta_norm,
                    ),
                ),
            )
            .order_by(
                SolicitudMarcajeModel.sol_newtime.asc(),
                SolicitudMarcajeModel.sol_ID.asc(),
            )
        )
        with manejar_errores_persistencia():
            modelos = db.session.execute(consulta).scalars().all()
        return [self._convertir_a_entidad(modelo) for modelo in modelos]

    def contar_aprobadas_en_rango(
        self,
        requester_emp_nums: Sequence[str],
        desde_utc: datetime,
        hasta_utc: datetime,
        *,
        solo_correcciones: bool | None = None,
    ) -> int:
        """
        Cuenta solicitudes aprobadas cuyo sol_newtime cae en
        [desde_utc, hasta_utc). solo_correcciones=True filtra correcciones,
        False solo olvidos y None ambos.
        """
        if solo_correcciones is not None and not isinstance(
            solo_correcciones,
            bool,
        ):
            raise TypeError("solo_correcciones debe ser bool o None.")
        desde_norm, hasta_norm = _normalizar_rango_utc(desde_utc, hasta_utc)
        emp_nums_norm = _normalizar_lista_emp_nums(requester_emp_nums)
        if not emp_nums_norm:
            return 0

        condiciones = [
            SolicitudMarcajeModel.sol_requester_id.in_(emp_nums_norm),
            SolicitudMarcajeModel.sol_status == EstadoSolicitud.APROBADA.value,
            SolicitudMarcajeModel.sol_newtime >= desde_norm,
            SolicitudMarcajeModel.sol_newtime < hasta_norm,
        ]
        if solo_correcciones is True:
            condiciones.append(SolicitudMarcajeModel.sol_event_id.is_not(None))
        elif solo_correcciones is False:
            condiciones.append(SolicitudMarcajeModel.sol_event_id.is_(None))

        consulta = select(func.count(SolicitudMarcajeModel.sol_ID)).where(
            *condiciones
        )
        with manejar_errores_persistencia():
            total = db.session.execute(consulta).scalar_one()
        return int(total)

    @staticmethod
    def _convertir_a_entidad(
        modelo: SolicitudMarcajeModel,
    ) -> SolicitudMarcaje:
        """Convierte una fila ORM en la entidad inmutable SolicitudMarcaje."""
        return SolicitudMarcaje(
            sol_ID=modelo.sol_ID,
            sol_event_id=modelo.sol_event_id,
            sol_requester_id=modelo.sol_requester_id,
            sol_approver_id=modelo.sol_approver_id,
            sol_status=EstadoSolicitud(modelo.sol_status),
            sol_description=modelo.sol_description,
            sol_prevtime=modelo.sol_prevtime,
            sol_newtime=modelo.sol_newtime,
            sol_fecha_local=modelo.sol_fecha_local,
            sol_eventtype=modelo.sol_eventtype,
            sol_created_at=modelo.sol_created_at,
            sol_decided_at=modelo.sol_decided_at,
        )
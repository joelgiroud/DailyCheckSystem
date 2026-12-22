"""
Fakes en memoria puros para probar C9 (Solicitudes_marcaje y proyección).

No importa Flask, SQLAlchemy, sqlite3 ni Werkzeug para preservar la
pureza hexagonal exigida en tests/unit/.
"""

from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import date, datetime, timezone

from src.application.exceptions import (
    SolicitudDuplicadaError,
    SolicitudNoEncontradaError,
    SolicitudNoPermitidaError,
    SolicitudYaDecididaError,
)
from src.application.ports.auditoria import (
    RepositorioAcciones,
    RepositorioFactos,
)
from src.application.ports.marcajes import RepositorioMarcajes
from src.application.ports.solicitudes_marcaje import (
    RepositorioSolicitudesMarcaje,
)
from src.domain.auditoria import Accion, Facto
from src.domain.identidad import EmpleadoRegistro
from src.domain.marcaje import Marcaje, normalizar_m_type
from src.domain.normalizadores import normalizar_emp_num
from src.domain.solicitud_marcaje import EstadoSolicitud, SolicitudMarcaje


def _norm_utc(valor: datetime, campo: str) -> datetime:
    if not isinstance(valor, datetime):
        raise TypeError(f"{campo} debe ser datetime.")
    if valor.tzinfo is None or valor.utcoffset() is None:
        raise ValueError(f"{campo} debe ser aware.")
    return valor.astimezone(timezone.utc)


def _norm_rango(
    desde_utc: datetime,
    hasta_utc: datetime,
) -> tuple[datetime, datetime]:
    desde_n = _norm_utc(desde_utc, "desde_utc")
    hasta_n = _norm_utc(hasta_utc, "hasta_utc")
    if desde_n >= hasta_n:
        raise ValueError("desde_utc debe ser anterior a hasta_utc.")
    return desde_n, hasta_n


def _norm_lista_emps(emp_nums: Sequence[str]) -> list[str]:
    if isinstance(emp_nums, (str, bytes, bytearray)):
        raise TypeError("emp_nums debe ser una secuencia de cadenas.")
    return sorted({normalizar_emp_num(e) for e in emp_nums})


class FakeRepositorioEmpleadosLectura:
    """Fake mínimo de lectura de Empleados (obtener_por_emp_num)."""

    def __init__(
        self,
        empleados: Iterable[EmpleadoRegistro] = (),
        *,
        error_en_lectura: Exception | None = None,
    ) -> None:
        self._empleados: dict[str, EmpleadoRegistro] = {
            emp.emp_num: emp for emp in empleados
        }
        self.error_en_lectura = error_en_lectura
        self.llamadas_obtener: list[str] = []

    def obtener_por_emp_num(self, emp_num: str) -> EmpleadoRegistro | None:
        norm = normalizar_emp_num(emp_num)
        self.llamadas_obtener.append(norm)
        if self.error_en_lectura is not None:
            raise self.error_en_lectura
        return self._empleados.get(norm)

    def actualizar_empleado(self, empleado: EmpleadoRegistro) -> None:
        self._empleados[empleado.emp_num] = empleado


class FakeRepositorioAccionesParaSolicitudes(RepositorioAcciones):
    """Fake en memoria del catálogo Acciones (solo lectura)."""

    def __init__(
        self,
        acciones: Iterable[Accion] = (),
        *,
        error_en_lectura: Exception | None = None,
    ) -> None:
        self._acciones: dict[int, Accion] = {a.acc_ID: a for a in acciones}
        self.error_en_lectura = error_en_lectura

    def obtener_por_id(self, acc_id: int) -> Accion | None:
        if self.error_en_lectura is not None:
            raise self.error_en_lectura
        return self._acciones.get(acc_id)

    def obtener_por_nombre(self, acc_name: str) -> Accion | None:
        if self.error_en_lectura is not None:
            raise self.error_en_lectura
        buscado = acc_name.strip()
        for accion in self._acciones.values():
            if accion.acc_name == buscado:
                return accion
        return None

    def listar(self) -> list[Accion]:
        if self.error_en_lectura is not None:
            raise self.error_en_lectura
        return sorted(self._acciones.values(), key=lambda a: a.acc_ID)


class FakeRepositorioFactosParaSolicitudes(RepositorioFactos):
    """Fake append-only en memoria para la tabla Factos."""

    def __init__(
        self,
        *,
        error_en_registrar: Exception | None = None,
    ) -> None:
        self._factos: list[Facto] = []
        self._siguiente_id = 1
        self.error_en_registrar = error_en_registrar
        self.llamadas_registrar: list[Facto] = []

    def registrar(self, facto: Facto) -> Facto:
        self.llamadas_registrar.append(facto)
        if self.error_en_registrar is not None:
            raise self.error_en_registrar
        persistido = replace(facto, f_id=self._siguiente_id)
        self._siguiente_id += 1
        self._factos.append(persistido)
        return persistido

    def obtener_por_id(self, f_id: int) -> Facto | None:
        for facto in self._factos:
            if facto.f_id == f_id:
                return facto
        return None

    def listar(
        self,
        *,
        f_action: int | None = None,
        f_by: str | None = None,
        f_affected: str | None = None,
        limite: int | None = None,
    ) -> list[Facto]:
        resultado = list(self._factos)
        if f_action is not None:
            resultado = [f for f in resultado if f.f_action == f_action]
        if f_by is not None:
            norm = normalizar_emp_num(f_by)
            resultado = [f for f in resultado if f.f_by == norm]
        if f_affected is not None:
            norm = normalizar_emp_num(f_affected)
            resultado = [f for f in resultado if f.f_affected == norm]
        resultado.sort(key=lambda f: (f.f_time, f.f_id or 0), reverse=True)
        return resultado if limite is None else resultado[:limite]


class FakeRepositorioMarcajesParaSolicitudes(RepositorioMarcajes):
    """Fake append-only en memoria para la tabla Marcajes."""

    def __init__(
        self,
        marcajes_iniciales: Iterable[Marcaje] = (),
        *,
        error_en_registrar: Exception | None = None,
    ) -> None:
        self._marcajes: list[Marcaje] = []
        self._siguiente_id = 1
        self.error_en_registrar = error_en_registrar
        for marcaje in marcajes_iniciales:
            if marcaje.m_id is None:
                persistido = replace(marcaje, m_id=self._siguiente_id)
                self._siguiente_id += 1
            else:
                persistido = marcaje
                self._siguiente_id = max(
                    self._siguiente_id,
                    marcaje.m_id + 1,
                )
            self._marcajes.append(persistido)

    def registrar(self, marcaje: Marcaje) -> Marcaje:
        if self.error_en_registrar is not None:
            raise self.error_en_registrar
        if marcaje.m_id is not None:
            raise ValueError("m_id debe ser None al registrar.")
        persistido = replace(marcaje, m_id=self._siguiente_id)
        self._siguiente_id += 1
        self._marcajes.append(persistido)
        return persistido

    def obtener_por_id(self, m_id: int) -> Marcaje | None:
        for marcaje in self._marcajes:
            if marcaje.m_id == m_id:
                return marcaje
        return None

    def obtener_ultimo_por_empleado(
        self,
        emp_num: str,
        *,
        m_type: str | None = None,
    ) -> Marcaje | None:
        emp_n = normalizar_emp_num(emp_num)
        type_n = None if m_type is None else normalizar_m_type(m_type)
        candidatos = [
            m
            for m in self._marcajes
            if m.m_emp == emp_n and (type_n is None or m.m_type == type_n)
        ]
        if not candidatos:
            return None
        candidatos.sort(key=lambda m: (m.m_time, m.m_id or 0), reverse=True)
        return candidatos[0]

    def listar_por_empleado_en_rango(
        self,
        emp_num: str,
        desde_utc: datetime,
        hasta_utc: datetime,
        *,
        m_type: str | None = None,
    ) -> list[Marcaje]:
        emp_n = normalizar_emp_num(emp_num)
        desde_n, hasta_n = _norm_rango(desde_utc, hasta_utc)
        type_n = None if m_type is None else normalizar_m_type(m_type)
        filtrados = [
            m
            for m in self._marcajes
            if m.m_emp == emp_n
            and desde_n <= m.m_time < hasta_n
            and (type_n is None or m.m_type == type_n)
        ]
        filtrados.sort(key=lambda m: (m.m_time, m.m_id or 0))
        return filtrados


class FakeRepositorioSolicitudesMarcaje(RepositorioSolicitudesMarcaje):
    """Fake en memoria del puerto RepositorioSolicitudesMarcaje."""

    def __init__(
        self,
        *,
        error_en_crear: Exception | None = None,
        error_en_decidir: Exception | None = None,
        error_en_lectura: Exception | None = None,
    ) -> None:
        self._solicitudes: dict[int, SolicitudMarcaje] = {}
        self._siguiente_id = 1
        self.error_en_crear = error_en_crear
        self.error_en_decidir = error_en_decidir
        self.error_en_lectura = error_en_lectura
        self.llamadas_crear: list[SolicitudMarcaje] = []
        self.llamadas_decidir: list[tuple[int, EstadoSolicitud, str]] = []

    def crear(self, solicitud: SolicitudMarcaje) -> SolicitudMarcaje:
        self.llamadas_crear.append(solicitud)
        if self.error_en_crear is not None:
            raise self.error_en_crear
        if solicitud.sol_ID is not None:
            raise ValueError("Una solicitud nueva no debe incluir sol_ID.")
        if solicitud.sol_status is not EstadoSolicitud.PENDIENTE:
            raise ValueError("Solo se crean solicitudes pendientes.")

        if solicitud.sol_event_id is not None:
            if self.obtener_por_event_id(solicitud.sol_event_id) is not None:
                raise SolicitudDuplicadaError(
                    "Ya existe una solicitud para este marcaje."
                )
        else:
            if (
                self.obtener_olvido(
                    solicitud.sol_requester_id,
                    solicitud.sol_fecha_local,
                    solicitud.sol_eventtype,
                )
                is not None
            ):
                raise SolicitudDuplicadaError(
                    "Ya existe una solicitud de olvido para esta fecha y tipo."
                )

        persistida = replace(solicitud, sol_ID=self._siguiente_id)
        self._solicitudes[self._siguiente_id] = persistida
        self._siguiente_id += 1
        return persistida

    def obtener_por_id(self, sol_ID: int) -> SolicitudMarcaje | None:
        if self.error_en_lectura is not None:
            raise self.error_en_lectura
        return self._solicitudes.get(sol_ID)

    def obtener_por_event_id(
        self,
        sol_event_id: int,
    ) -> SolicitudMarcaje | None:
        if self.error_en_lectura is not None:
            raise self.error_en_lectura
        for solicitud in self._solicitudes.values():
            if solicitud.sol_event_id == sol_event_id:
                return solicitud
        return None

    def obtener_olvido(
        self,
        sol_requester_id: str,
        sol_fecha_local: date,
        sol_eventtype: str,
    ) -> SolicitudMarcaje | None:
        if self.error_en_lectura is not None:
            raise self.error_en_lectura
        emp_n = normalizar_emp_num(sol_requester_id)
        type_n = normalizar_m_type(sol_eventtype)
        for solicitud in self._solicitudes.values():
            if (
                solicitud.sol_event_id is None
                and solicitud.sol_requester_id == emp_n
                and solicitud.sol_fecha_local == sol_fecha_local
                and solicitud.sol_eventtype == type_n
            ):
                return solicitud
        return None

    def decidir(
        self,
        *,
        sol_ID: int,
        nuevo_estado: EstadoSolicitud,
        approver_emp_num: str,
        decided_at_utc: datetime,
    ) -> SolicitudMarcaje:
        self.llamadas_decidir.append(
            (sol_ID, nuevo_estado, approver_emp_num)
        )
        if self.error_en_decidir is not None:
            raise self.error_en_decidir
        if nuevo_estado not in (
            EstadoSolicitud.APROBADA,
            EstadoSolicitud.RECHAZADA,
        ):
            raise ValueError("nuevo_estado inválido.")
        approver_n = normalizar_emp_num(approver_emp_num)
        decided_n = _norm_utc(decided_at_utc, "decided_at_utc")

        actual = self._solicitudes.get(sol_ID)
        if actual is None:
            raise SolicitudNoEncontradaError("La solicitud no existe.")
        if actual.sol_status is not EstadoSolicitud.PENDIENTE:
            raise SolicitudYaDecididaError(
                "La solicitud ya fue resuelta.",
                sol_ID=sol_ID,
                estado_actual=actual.sol_status.value,
            )
        if actual.sol_requester_id == approver_n:
            raise SolicitudNoPermitidaError(
                "No puedes decidir tu propia solicitud."
            )
        if decided_n < actual.sol_created_at:
            raise ValueError("decided_at_utc anterior a created_at.")

        actualizada = replace(
            actual,
            sol_status=nuevo_estado,
            sol_approver_id=approver_n,
            sol_decided_at=decided_n,
        )
        self._solicitudes[sol_ID] = actualizada
        return actualizada

    def listar_por_solicitante(
        self,
        requester_emp_num: str,
        *,
        estado: EstadoSolicitud | None = None,
        desde_utc: datetime | None = None,
        hasta_utc: datetime | None = None,
    ) -> list[SolicitudMarcaje]:
        if (desde_utc is None) != (hasta_utc is None):
            raise ValueError(
                "desde_utc y hasta_utc deben proporcionarse juntos."
            )
        emp_n = normalizar_emp_num(requester_emp_num)
        filtradas = [
            s
            for s in self._solicitudes.values()
            if s.sol_requester_id == emp_n
            and (estado is None or s.sol_status is estado)
        ]
        if desde_utc is not None and hasta_utc is not None:
            desde_n, hasta_n = _norm_rango(desde_utc, hasta_utc)
            filtradas = [
                s
                for s in filtradas
                if desde_n <= s.sol_created_at < hasta_n
            ]
        filtradas.sort(
            key=lambda s: (s.sol_created_at, s.sol_ID or 0),
            reverse=True,
        )
        return filtradas

    def listar_por_solicitantes(
        self,
        requester_emp_nums: Sequence[str],
        *,
        estado: EstadoSolicitud | None = None,
    ) -> list[SolicitudMarcaje]:
        emp_nums = set(_norm_lista_emps(requester_emp_nums))
        if not emp_nums:
            return []
        filtradas = [
            s
            for s in self._solicitudes.values()
            if s.sol_requester_id in emp_nums
            and (estado is None or s.sol_status is estado)
        ]
        orden_asc = estado is EstadoSolicitud.PENDIENTE
        filtradas.sort(
            key=lambda s: (s.sol_created_at, s.sol_ID or 0),
            reverse=not orden_asc,
        )
        return filtradas

    def listar_aprobadas_en_rango(
        self,
        requester_emp_num: str,
        desde_utc: datetime,
        hasta_utc: datetime,
    ) -> list[SolicitudMarcaje]:
        emp_n = normalizar_emp_num(requester_emp_num)
        desde_n, hasta_n = _norm_rango(desde_utc, hasta_utc)
        filtradas = [
            s
            for s in self._solicitudes.values()
            if s.sol_requester_id == emp_n
            and s.sol_status is EstadoSolicitud.APROBADA
            and (
                (desde_n <= s.sol_newtime < hasta_n)
                or (
                    s.sol_prevtime is not None
                    and desde_n <= s.sol_prevtime < hasta_n
                )
            )
        ]
        filtradas.sort(key=lambda s: (s.sol_newtime, s.sol_ID or 0))
        return filtradas

    def contar_aprobadas_en_rango(
        self,
        requester_emp_nums: Sequence[str],
        desde_utc: datetime,
        hasta_utc: datetime,
        *,
        solo_correcciones: bool | None = None,
    ) -> int:
        if solo_correcciones is not None and not isinstance(
            solo_correcciones,
            bool,
        ):
            raise TypeError("solo_correcciones debe ser bool o None.")
        desde_n, hasta_n = _norm_rango(desde_utc, hasta_utc)
        emp_nums = set(_norm_lista_emps(requester_emp_nums))
        if not emp_nums:
            return 0
        total = 0
        for s in self._solicitudes.values():
            if (
                s.sol_requester_id in emp_nums
                and s.sol_status is EstadoSolicitud.APROBADA
                and desde_n <= s.sol_newtime < hasta_n
            ):
                if solo_correcciones is True and s.sol_event_id is None:
                    continue
                if solo_correcciones is False and s.sol_event_id is not None:
                    continue
                total += 1
        return total
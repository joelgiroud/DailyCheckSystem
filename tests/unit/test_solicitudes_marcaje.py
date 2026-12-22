"""
Pruebas unitarias puras para SolicitudMarcaje, ProyectorEventosJornada,
SolicitarCorreccion, AprobarSolicitud, RechazarSolicitud y la costura
obtener_eventos_dia de RegistrarMarcaje.
"""

from dataclasses import FrozenInstanceError
from datetime import date, datetime, timedelta, timezone
import json
from zoneinfo import ZoneInfo

import pytest

from src.application.exceptions import (
    AuditoriaSolicitudIncompletaError,
    ConflictoSecuenciaSolicitudError,
    ErrorPersistencia,
    PermisoDenegadoError,
    SolicitudDuplicadaError,
    SolicitudNoEncontradaError,
    SolicitudNoPermitidaError,
    SolicitudYaDecididaError,
)
from src.application.use_cases.proyeccion_marcajes import (
    ORIGEN_CORRECCION_APROBADA,
    ORIGEN_OLVIDO_APROBADO,
    ProyectorEventosJornada,
    proyectar_eventos,
)
from src.application.use_cases.registrar_marcaje import RegistrarMarcaje
from src.application.use_cases.solicitudes_marcaje import (
    AprobarSolicitud,
    RechazarSolicitud,
    SolicitarCorreccion,
)
from src.domain.acciones import AccionId
from src.domain.auditoria import Accion
from src.domain.identidad import EmpleadoRegistro
from src.domain.jornada import rango_utc_para_fecha
from src.domain.marcaje import TIPO_ENTRADA, TIPO_SALIDA, Marcaje
from src.domain.solicitud_marcaje import (
    MAX_LONGITUD_SOL_DESCRIPTION,
    EstadoSolicitud,
    SolicitudMarcaje,
)
from tests.unit.fakes_solicitudes import (
    FakeRepositorioAccionesParaSolicitudes,
    FakeRepositorioEmpleadosLectura,
    FakeRepositorioFactosParaSolicitudes,
    FakeRepositorioMarcajesParaSolicitudes,
    FakeRepositorioSolicitudesMarcaje,
)

_ZONA_CDMX = ZoneInfo("America/Mexico_City")
_DIA = date(2026, 12, 21)
_ENTRADA_CDMX = datetime(2026, 12, 21, 9, 30, 0, tzinfo=_ZONA_CDMX)
_ENTRADA_CORREGIDA_CDMX = datetime(2026, 12, 21, 9, 0, 0, tzinfo=_ZONA_CDMX)
_SALIDA_CDMX = datetime(2026, 12, 21, 18, 0, 0, tzinfo=_ZONA_CDMX)
_AHORA_CDMX = datetime(2026, 12, 21, 19, 0, 0, tzinfo=_ZONA_CDMX)


def _acciones_mvp() -> list[Accion]:
    return [
        Accion(acc_ID=int(AccionId.REG_ENTR), acc_name="Reg_entr", acc_desc="e"),
        Accion(acc_ID=int(AccionId.REG_EXIT), acc_name="Reg_exit", acc_desc="s"),
        Accion(
            acc_ID=int(AccionId.ACCEPT_CORR),
            acc_name="Accept_corr",
            acc_desc="a",
        ),
        Accion(
            acc_ID=int(AccionId.DECLINE_CORR),
            acc_name="Decline_corr",
            acc_desc="d",
        ),
        Accion(
            acc_ID=int(AccionId.REQUEST_CORR),
            acc_name="Request_corr",
            acc_desc="r",
        ),
    ]


def _empleados_base() -> list[EmpleadoRegistro]:
    return [
        EmpleadoRegistro(
            emp_num="E001",
            emp_reg="MX",
            emp_fname="Laura",
            emp_lname="Mendoza",
            emp_pos="Directora",
            is_active=True,
            boss_id=None,
        ),
        EmpleadoRegistro(
            emp_num="E002",
            emp_reg="MX",
            emp_fname="Carlos",
            emp_lname="Rivera",
            emp_pos="Gerente",
            is_active=True,
            boss_id="E001",
        ),
        EmpleadoRegistro(
            emp_num="E003",
            emp_reg="MX",
            emp_fname="Ana",
            emp_lname="Lopez",
            emp_pos="Analista",
            is_active=True,
            boss_id="E002",
        ),
        EmpleadoRegistro(
            emp_num="E005",
            emp_reg="MX",
            emp_fname="Sofia",
            emp_lname="Vega",
            emp_pos="Ex-analista",
            is_active=False,
            boss_id="E001",
        ),
    ]


def _construir_entorno(
    marcajes_iniciales: list[Marcaje] | None = None,
    ahora: datetime = _AHORA_CDMX,
):
    repo_emp = FakeRepositorioEmpleadosLectura(_empleados_base())
    repo_marc = FakeRepositorioMarcajesParaSolicitudes(
        marcajes_iniciales or []
    )
    repo_sol = FakeRepositorioSolicitudesMarcaje()
    repo_acc = FakeRepositorioAccionesParaSolicitudes(_acciones_mvp())
    repo_fac = FakeRepositorioFactosParaSolicitudes()
    reloj_box = [ahora]

    solicitar = SolicitarCorreccion(
        repositorio_empleados=repo_emp,
        repositorio_marcajes=repo_marc,
        repositorio_solicitudes=repo_sol,
        repositorio_acciones=repo_acc,
        repositorio_factos=repo_fac,
        reloj=lambda: reloj_box[0],
    )
    aprobar = AprobarSolicitud(
        repositorio_empleados=repo_emp,
        repositorio_marcajes=repo_marc,
        repositorio_solicitudes=repo_sol,
        repositorio_acciones=repo_acc,
        repositorio_factos=repo_fac,
        reloj=lambda: reloj_box[0],
    )
    rechazar = RechazarSolicitud(
        repositorio_empleados=repo_emp,
        repositorio_solicitudes=repo_sol,
        repositorio_acciones=repo_acc,
        repositorio_factos=repo_fac,
        reloj=lambda: reloj_box[0],
    )
    proyector = ProyectorEventosJornada(repo_marc, repo_sol)
    registrar = RegistrarMarcaje(
        repositorio_empleados=repo_emp,
        repositorio_marcajes=repo_marc,
        repositorio_acciones=repo_acc,
        repositorio_factos=repo_fac,
        obtener_eventos_dia=proyector.obtener_eventos_dia,
        reloj=lambda: reloj_box[0],
    )
    return {
        "repo_emp": repo_emp,
        "repo_marc": repo_marc,
        "repo_sol": repo_sol,
        "repo_acc": repo_acc,
        "repo_fac": repo_fac,
        "reloj_box": reloj_box,
        "solicitar": solicitar,
        "aprobar": aprobar,
        "rechazar": rechazar,
        "proyector": proyector,
        "registrar": registrar,
    }


def test_entidad_solicitud_invariantes_y_normalizacion() -> None:
    sol = SolicitudMarcaje(
        sol_requester_id="  e003 ",
        sol_description="  Línea 1\r\nLínea 2\tOK  ",
        sol_newtime=_ENTRADA_CORREGIDA_CDMX,
        sol_fecha_local=_DIA,
        sol_eventtype=" ENTRADA ",
        sol_event_id=10,
        sol_prevtime=_ENTRADA_CDMX,
        sol_created_at=_AHORA_CDMX,
    )
    assert sol.sol_requester_id == "E003"
    assert sol.sol_description == "Línea 1\nLínea 2\tOK"
    assert sol.sol_eventtype == TIPO_ENTRADA
    assert sol.sol_newtime.tzinfo == timezone.utc
    assert sol.sol_prevtime is not None
    assert sol.sol_prevtime.tzinfo == timezone.utc
    assert sol.es_olvido is False

    with pytest.raises(FrozenInstanceError):
        sol.sol_description = "otra"  # type: ignore[misc]

    # Par event_id / prevtime obligatorio.
    with pytest.raises(ValueError):
        SolicitudMarcaje(
            sol_requester_id="E003",
            sol_description="ok",
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_fecha_local=_DIA,
            sol_eventtype=TIPO_ENTRADA,
            sol_event_id=1,
            sol_prevtime=None,
            sol_created_at=_AHORA_CDMX,
        )
    with pytest.raises(ValueError):
        SolicitudMarcaje(
            sol_requester_id="E003",
            sol_description="ok",
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_fecha_local=_DIA,
            sol_eventtype=TIPO_ENTRADA,
            sol_event_id=None,
            sol_prevtime=_ENTRADA_CDMX,
            sol_created_at=_AHORA_CDMX,
        )

    # newtime == prevtime.
    with pytest.raises(ValueError):
        SolicitudMarcaje(
            sol_requester_id="E003",
            sol_description="ok",
            sol_newtime=_ENTRADA_CDMX,
            sol_fecha_local=_DIA,
            sol_eventtype=TIPO_ENTRADA,
            sol_event_id=1,
            sol_prevtime=_ENTRADA_CDMX,
            sol_created_at=_AHORA_CDMX,
        )

    # Descripción vacía, >500 o con control ASCII (\r suelto / \x00).
    for desc in ("", "   ", "x" * (MAX_LONGITUD_SOL_DESCRIPTION + 1), "a\rb"):
        with pytest.raises(ValueError):
            SolicitudMarcaje(
                sol_requester_id="E003",
                sol_description=desc,
                sol_newtime=_ENTRADA_CORREGIDA_CDMX,
                sol_fecha_local=_DIA,
                sol_eventtype=TIPO_ENTRADA,
                sol_created_at=_AHORA_CDMX,
            )

    # Estado pendiente no admite aprobador ni fecha de decisión.
    with pytest.raises(ValueError):
        SolicitudMarcaje(
            sol_requester_id="E003",
            sol_description="ok",
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_fecha_local=_DIA,
            sol_eventtype=TIPO_ENTRADA,
            sol_approver_id="E002",
            sol_created_at=_AHORA_CDMX,
        )

    # Autoaprobación prohibida y decided_at < created_at prohibido.
    with pytest.raises(ValueError):
        SolicitudMarcaje(
            sol_requester_id="E003",
            sol_description="ok",
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_fecha_local=_DIA,
            sol_eventtype=TIPO_ENTRADA,
            sol_status=EstadoSolicitud.APROBADA,
            sol_approver_id="E003",
            sol_created_at=_AHORA_CDMX,
            sol_decided_at=_AHORA_CDMX,
        )
    with pytest.raises(ValueError):
        SolicitudMarcaje(
            sol_requester_id="E003",
            sol_description="ok",
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_fecha_local=_DIA,
            sol_eventtype=TIPO_ENTRADA,
            sol_status=EstadoSolicitud.APROBADA,
            sol_approver_id="E002",
            sol_created_at=_AHORA_CDMX,
            sol_decided_at=_AHORA_CDMX - timedelta(seconds=1),
        )


def test_proyectar_eventos_reemplazo_olvido_cruce_medianoche_y_filtros() -> None:
    dia_1 = date(2026, 12, 20)
    dia_2 = date(2026, 12, 21)
    d1_ini, d1_fin = rango_utc_para_fecha(dia_1, "America/Mexico_City")
    d2_ini, d2_fin = rango_utc_para_fecha(dia_2, "America/Mexico_City")

    t_2355 = datetime(2026, 12, 20, 23, 55, 0, tzinfo=_ZONA_CDMX)
    t_0005 = datetime(2026, 12, 21, 0, 5, 0, tzinfo=_ZONA_CDMX)
    m_cruce = Marcaje(
        m_id=10,
        m_emp="E003",
        m_by="E003",
        m_type=TIPO_SALIDA,
        m_time=t_2355,
    )
    m_comida = Marcaje(
        m_id=11,
        m_emp="E003",
        m_by="E003",
        m_type="comida_inicio",
        m_time=t_2355,
    )
    sol_cruce = SolicitudMarcaje(
        sol_ID=1,
        sol_event_id=10,
        sol_requester_id="E003",
        sol_approver_id="E002",
        sol_description="Sali después de medianoche",
        sol_prevtime=t_2355,
        sol_newtime=t_0005,
        sol_fecha_local=dia_2,
        sol_eventtype=TIPO_SALIDA,
        sol_status=EstadoSolicitud.APROBADA,
        sol_created_at=t_0005,
        sol_decided_at=t_0005,
    )
    sol_olvido_pendiente = SolicitudMarcaje(
        sol_ID=2,
        sol_requester_id="E003",
        sol_description="pendiente",
        sol_newtime=datetime(2026, 12, 20, 9, 0, 0, tzinfo=_ZONA_CDMX),
        sol_fecha_local=dia_1,
        sol_eventtype=TIPO_ENTRADA,
        sol_status=EstadoSolicitud.PENDIENTE,
        sol_created_at=t_0005,
    )
    sol_olvido_aprobado = SolicitudMarcaje(
        sol_ID=3,
        sol_requester_id="E003",
        sol_approver_id="E002",
        sol_description="olvido confirmado",
        sol_newtime=datetime(2026, 12, 21, 9, 0, 0, tzinfo=_ZONA_CDMX),
        sol_fecha_local=dia_2,
        sol_eventtype=TIPO_ENTRADA,
        sol_status=EstadoSolicitud.APROBADA,
        sol_created_at=t_0005,
        sol_decided_at=t_0005,
    )

    ev_d1 = proyectar_eventos(
        [m_cruce, m_comida],
        [sol_cruce, sol_olvido_pendiente],
        d1_ini,
        d1_fin,
    )
    assert ev_d1 == []

    ev_d2 = proyectar_eventos(
        [],
        [sol_cruce, sol_olvido_aprobado],
        d2_ini,
        d2_fin,
    )
    assert len(ev_d2) == 2
    assert ev_d2[0].origen == ORIGEN_CORRECCION_APROBADA
    assert ev_d2[0].m_id == 10
    assert ev_d2[0].solicitud_id == 1
    assert ev_d2[1].origen == ORIGEN_OLVIDO_APROBADO
    assert ev_d2[1].m_id is None
    assert ev_d2[1].solicitud_id == 3


def test_solicitar_correccion_y_olvido_reglas_y_auditoria() -> None:
    env = _construir_entorno(
        [
            Marcaje(
                m_id=1,
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=_ENTRADA_CDMX,
            ),
            Marcaje(
                m_id=2,
                m_emp="E002",
                m_by="E002",
                m_type=TIPO_ENTRADA,
                m_time=_ENTRADA_CDMX,
            ),
        ]
    )

    # Empleado raíz (boss_id=None) bloqueado.
    with pytest.raises(SolicitudNoPermitidaError):
        env["solicitar"].ejecutar(
            actor_emp_num="E001",
            sol_eventtype=TIPO_ENTRADA,
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_description="Soy raíz",
        )

    # Empleado inactivo bloqueado.
    with pytest.raises(SolicitudNoPermitidaError):
        env["solicitar"].ejecutar(
            actor_emp_num="E005",
            sol_eventtype=TIPO_ENTRADA,
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_description="Inactiva",
        )

    # Actor inexistente.
    with pytest.raises(PermisoDenegadoError):
        env["solicitar"].ejecutar(
            actor_emp_num="E999",
            sol_eventtype=TIPO_ENTRADA,
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_description="No existe",
        )

    # Hora futura, marcaje ajeno, prevtime/tipo discrepante, sin cambio.
    with pytest.raises(SolicitudNoPermitidaError):
        env["solicitar"].ejecutar(
            actor_emp_num="E003",
            sol_event_id=1,
            sol_newtime=_AHORA_CDMX + timedelta(minutes=1),
            sol_description="Futuro",
        )
    with pytest.raises(SolicitudNoPermitidaError):
        env["solicitar"].ejecutar(
            actor_emp_num="E003",
            sol_event_id=2,
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_description="Ajeno",
        )
    with pytest.raises(SolicitudNoPermitidaError):
        env["solicitar"].ejecutar(
            actor_emp_num="E003",
            sol_event_id=1,
            sol_prevtime=_ENTRADA_CORREGIDA_CDMX,
            sol_newtime=_ENTRADA_CORREGIDA_CDMX + timedelta(minutes=5),
            sol_description="Prev errónea",
        )
    with pytest.raises(SolicitudNoPermitidaError):
        env["solicitar"].ejecutar(
            actor_emp_num="E003",
            sol_event_id=1,
            sol_eventtype=TIPO_SALIDA,
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_description="Tipo erróneo",
        )
    with pytest.raises(SolicitudNoPermitidaError):
        env["solicitar"].ejecutar(
            actor_emp_num="E003",
            sol_event_id=1,
            sol_newtime=_ENTRADA_CDMX,
            sol_description="Igual",
        )

    # Corrección válida -> Factos acción 8 sin texto libre.
    motivo = "Llegué a las 09:00 pero falló la red"
    res = env["solicitar"].ejecutar(
        actor_emp_num="E003",
        sol_event_id=1,
        sol_newtime=_ENTRADA_CORREGIDA_CDMX,
        sol_description=motivo,
    )
    assert res.sol_status is EstadoSolicitud.PENDIENTE
    assert res.accion_id == int(AccionId.REQUEST_CORR)
    assert res.es_olvido is False
    facto = env["repo_fac"].obtener_por_id(res.facto_id or 0)
    assert facto is not None
    assert facto.f_by == "E003"
    assert facto.f_affected == "E003"
    detalle = json.loads(facto.f_detail or "{}")
    assert detalle["motivo_longitud"] == len(motivo)
    assert motivo not in (facto.f_detail or "")

    # Duplicado sobre el mismo marcaje.
    with pytest.raises(SolicitudDuplicadaError):
        env["solicitar"].ejecutar(
            actor_emp_num="E003",
            sol_event_id=1,
            sol_newtime=_ENTRADA_CORREGIDA_CDMX - timedelta(minutes=5),
            sol_description="Segundo intento",
        )

    # Olvido con prevtime o sin tipo -> ValueError.
    with pytest.raises(ValueError):
        env["solicitar"].ejecutar(
            actor_emp_num="E003",
            sol_eventtype=TIPO_SALIDA,
            sol_prevtime=_SALIDA_CDMX,
            sol_newtime=_SALIDA_CDMX,
            sol_description="No debe traer prev",
        )
    with pytest.raises(ValueError):
        env["solicitar"].ejecutar(
            actor_emp_num="E003",
            sol_newtime=_SALIDA_CDMX,
            sol_description="Falta tipo",
        )

    # Fallo parcial en Factos deja solicitud persistida.
    env["repo_fac"].error_en_registrar = ErrorPersistencia("boom factos")
    with pytest.raises(AuditoriaSolicitudIncompletaError) as exc_info:
        env["solicitar"].ejecutar(
            actor_emp_num="E003",
            sol_eventtype=TIPO_SALIDA,
            sol_newtime=_SALIDA_CDMX,
            sol_description="Olvidé checar salida",
        )
    assert exc_info.value.sol_ID is not None
    assert env["repo_sol"].obtener_por_id(exc_info.value.sol_ID) is not None


def test_aprobar_rechazar_rbac_conflicto_secuencia_y_no_reintentos() -> None:
    env = _construir_entorno(
        [
            Marcaje(
                m_id=1,
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=_ENTRADA_CDMX,
            ),
            Marcaje(
                m_id=2,
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_SALIDA,
                m_time=_SALIDA_CDMX,
            ),
        ]
    )

    # Solicitud que movería la entrada después de la salida -> INCONSISTENTE.
    sol_mala = env["solicitar"].ejecutar(
        actor_emp_num="E003",
        sol_event_id=1,
        sol_newtime=_SALIDA_CDMX + timedelta(minutes=10),
        sol_description="Invertida",
    )

    with pytest.raises(SolicitudNoEncontradaError):
        env["aprobar"].ejecutar(actor_emp_num="E002", sol_ID=999)

    # No jefe directo (E001 no es jefe directo de E003) ni autoaprobación.
    with pytest.raises(PermisoDenegadoError):
        env["aprobar"].ejecutar(
            actor_emp_num="E001",
            sol_ID=sol_mala.sol_ID or 0,
        )
    with pytest.raises(PermisoDenegadoError):
        env["aprobar"].ejecutar(
            actor_emp_num="E003",
            sol_ID=sol_mala.sol_ID or 0,
        )

    # Conflicto de secuencia bloquea aprobación sin mutar estado.
    with pytest.raises(ConflictoSecuenciaSolicitudError):
        env["aprobar"].ejecutar(
            actor_emp_num="E002",
            sol_ID=sol_mala.sol_ID or 0,
        )
    assert (
        env["repo_sol"].obtener_por_id(sol_mala.sol_ID or 0).sol_status
        is EstadoSolicitud.PENDIENTE
    )

    # Rechazo válido aun si el empleado se desactiva después.
    e003 = env["repo_emp"].obtener_por_emp_num("E003")
    assert e003 is not None
    env["repo_emp"].actualizar_empleado(
        EmpleadoRegistro(
            emp_num=e003.emp_num,
            emp_reg=e003.emp_reg,
            emp_fname=e003.emp_fname,
            emp_lname=e003.emp_lname,
            emp_pos=e003.emp_pos,
            is_active=False,
            boss_id=e003.boss_id,
        )
    )
    res_rec = env["rechazar"].ejecutar(
        actor_emp_num="E002",
        sol_ID=sol_mala.sol_ID or 0,
    )
    assert res_rec.sol_status is EstadoSolicitud.RECHAZADA
    assert res_rec.accion_id == int(AccionId.DECLINE_CORR)

    with pytest.raises(SolicitudYaDecididaError):
        env["aprobar"].ejecutar(
            actor_emp_num="E002",
            sol_ID=sol_mala.sol_ID or 0,
        )

    # Reactivamos E003: NO puede reintentar solicitud sobre marcaje rechazado.
    env["repo_emp"].actualizar_empleado(e003)
    with pytest.raises(SolicitudDuplicadaError):
        env["solicitar"].ejecutar(
            actor_emp_num="E003",
            sol_event_id=1,
            sol_newtime=_ENTRADA_CORREGIDA_CDMX,
            sol_description="Reintento prohibido",
        )


def test_olvido_aprobado_proyecta_estado_en_registrar_marcaje() -> None:
    env = _construir_entorno(marcajes_iniciales=[])

    # E003 olvidó checar entrada a las 09:00; E002 la aprueba.
    sol = env["solicitar"].ejecutar(
        actor_emp_num="E003",
        sol_eventtype=TIPO_ENTRADA,
        sol_newtime=_ENTRADA_CORREGIDA_CDMX,
        sol_description="Olvidé marcar entrada",
    )
    res_apr = env["aprobar"].ejecutar(
        actor_emp_num="E002",
        sol_ID=sol.sol_ID or 0,
    )
    assert res_apr.sol_status is EstadoSolicitud.APROBADA
    assert res_apr.accion_id == int(AccionId.ACCEPT_CORR)

    # Al proyectar eventos, el día ya está EN_JORNADA -> permite salida.
    reg = env["registrar"].ejecutar(
        actor_emp_num="E003",
        m_type=TIPO_SALIDA,
    )
    assert reg.m_type == TIPO_SALIDA
    assert reg.accion_id == int(AccionId.REG_EXIT)
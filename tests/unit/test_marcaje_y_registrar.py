"""
Pruebas unitarias puras de la entidad Marcaje, el caso de uso
RegistrarMarcaje (acciones 3 y 4) y verificaciones AST de pureza C7.
"""

import ast
from dataclasses import FrozenInstanceError
from datetime import date, datetime, timedelta, timezone
import inspect
import json
import logging
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from src.application.exceptions import (
    AccionNoDisponibleError,
    AuditoriaIncompletaError,
    AuditoriaMarcajeIncompletaError,
    EmpleadoNoEncontradoError,
    ErrorPersistencia,
    MarcajeDuplicadoRecienteError,
    MarcajeNoPermitidoError,
    PermisoDenegadoError,
    SecuenciaMarcajeInvalidaError,
)
from src.application.ports.marcajes import RepositorioMarcajes
from src.application.use_cases.registrar_marcaje import RegistrarMarcaje
from src.domain.acciones import AccionId
from src.domain.auditoria import Accion
from src.domain.identidad import EmpleadoRegistro
from src.domain.jornada import EstadoDiaMarcaje, EventoJornada
from src.domain.marcaje import (
    MAX_LONGITUD_M_TYPE,
    TIPO_ENTRADA,
    TIPO_SALIDA,
    Marcaje,
    normalizar_m_type,
)
from tests.unit.fakes_identidad_auditoria import (
    RelojDeterminista,
    RepositorioAccionesEnMemoria,
    RepositorioEmpleadosRegistroEnMemoria,
    RepositorioFactosEnMemoria,
    crear_catalogo_acciones_fake,
    crear_empleados_base,
)
from tests.unit.fakes_marcajes import RepositorioMarcajesEnMemoria

RAIZ_PROYECTO = Path(__file__).resolve().parents[2]
ZONA_CDMX = ZoneInfo("America/Mexico_City")
BASE_CDMX = datetime(2026, 12, 21, 9, 0, 0, tzinfo=ZONA_CDMX)
BASE_UTC = BASE_CDMX.astimezone(timezone.utc)


def _construir_entorno(
    *,
    empleados_extra: list[EmpleadoRegistro] | None = None,
    marcajes_iniciales: list[Marcaje] | None = None,
    acciones: RepositorioAccionesEnMemoria | None = None,
    debounce_segundos: int = 60,
    timezone_nombre: str = "America/Mexico_City",
    reloj: RelojDeterminista | None = None,
    obtener_eventos_dia=None,
) -> tuple[
    RepositorioEmpleadosRegistroEnMemoria,
    RepositorioMarcajesEnMemoria,
    RepositorioAccionesEnMemoria,
    RepositorioFactosEnMemoria,
    RelojDeterminista,
    RegistrarMarcaje,
]:
    empleados = crear_empleados_base()
    if empleados_extra:
        empleados.extend(empleados_extra)
    repo_empleados = RepositorioEmpleadosRegistroEnMemoria(empleados)
    repo_marcajes = RepositorioMarcajesEnMemoria(marcajes_iniciales or ())
    repo_acciones = (
        crear_catalogo_acciones_fake() if acciones is None else acciones
    )
    repo_factos = RepositorioFactosEnMemoria()
    reloj_activo = (
        RelojDeterminista(BASE_UTC) if reloj is None else reloj
    )
    caso_uso = RegistrarMarcaje(
        repositorio_empleados=repo_empleados,
        repositorio_marcajes=repo_marcajes,
        repositorio_acciones=repo_acciones,
        repositorio_factos=repo_factos,
        debounce_segundos=debounce_segundos,
        timezone=timezone_nombre,
        reloj=reloj_activo,
        obtener_eventos_dia=obtener_eventos_dia,
    )
    return (
        repo_empleados,
        repo_marcajes,
        repo_acciones,
        repo_factos,
        reloj_activo,
        caso_uso,
    )


def _listar_imports_modulo(archivo: Path) -> set[str]:
    arbol = ast.parse(
        archivo.read_text(encoding="utf-8"),
        filename=str(archivo),
    )
    nombres: set[str] = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            for alias in nodo.names:
                nombres.add(alias.name)
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            nombres.add(nodo.module)
    return nombres


def test_puerto_repositorio_marcajes_es_estrictamente_append_only() -> None:
    prohibidos = ("update", "actualizar", "delete", "eliminar", "borrar")
    for nombre in dir(RepositorioMarcajes):
        assert not any(palabra in nombre.lower() for palabra in prohibidos)


def test_marcaje_normaliza_es_inmutable_y_admite_tipos_extensibles() -> None:
    instante_cdmx = datetime(2026, 12, 21, 9, 5, 0, tzinfo=ZONA_CDMX)
    marcaje = Marcaje(
        m_emp=" e003 ",
        m_by=" e002 ",
        m_type="  COMIDA_Inicio ",
        m_time=instante_cdmx,
        m_id=7,
    )

    assert marcaje.m_emp == "E003"
    assert marcaje.m_by == "E002"
    assert marcaje.m_type == "comida_inicio"
    assert marcaje.m_time == instante_cdmx.astimezone(timezone.utc)
    assert marcaje.m_time.tzinfo == timezone.utc
    assert marcaje.m_id == 7

    assert normalizar_m_type("comida_fin") == "comida_fin"
    assert len(normalizar_m_type("a" * MAX_LONGITUD_M_TYPE)) == 50

    with pytest.raises(FrozenInstanceError):
        marcaje.m_type = "salida"  # type: ignore[misc]


@pytest.mark.parametrize(
    "m_type_invalido",
    [
        "",
        "   ",
        "\t\n",
        "1entrada",
        "_entrada",
        "comida-inicio",
        "entrada extra",
        "entradá",
        "a" * (MAX_LONGITUD_M_TYPE + 1),
        123,
        None,
    ],
)
def test_marcaje_rechaza_m_type_invalido(m_type_invalido: object) -> None:
    with pytest.raises(ValueError):
        Marcaje(
            m_emp="E003",
            m_by="E003",
            m_type=m_type_invalido,  # type: ignore[arg-type]
            m_time=BASE_UTC,
        )


def test_marcaje_rechaza_m_time_naive_no_datetime_y_m_id_invalido() -> None:
    with pytest.raises(ValueError):
        Marcaje(
            m_emp="E003",
            m_by="E003",
            m_type=TIPO_ENTRADA,
            m_time=datetime(2026, 12, 21, 9, 0, 0),
        )
    with pytest.raises(TypeError):
        Marcaje(
            m_emp="E003",
            m_by="E003",
            m_type=TIPO_ENTRADA,
            m_time="2026-12-21T15:00:00+00:00",  # type: ignore[arg-type]
        )
    for m_id_invalido in (0, -1, True, False, "1"):
        with pytest.raises(ValueError):
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=BASE_UTC,
                m_id=m_id_invalido,  # type: ignore[arg-type]
            )


def test_registrar_marcaje_validaciones_constructor_y_m_type_mvp() -> None:
    (
        repo_empleados,
        repo_marcajes,
        repo_acciones,
        repo_factos,
        _reloj,
        caso_uso,
    ) = _construir_entorno()

    for debounce_invalido in (-1, True, False, "60"):
        with pytest.raises(ValueError):
            RegistrarMarcaje(
                repo_empleados,
                repo_marcajes,
                repo_acciones,
                repo_factos,
                debounce_segundos=debounce_invalido,  # type: ignore[arg-type]
            )

    for tz_invalida in ("", "   ", "Mars/Olympus_Mons"):
        with pytest.raises(ValueError):
            RegistrarMarcaje(
                repo_empleados,
                repo_marcajes,
                repo_acciones,
                repo_factos,
                timezone=tz_invalida,
            )

    with pytest.raises(TypeError):
        RegistrarMarcaje(
            repo_empleados,
            repo_marcajes,
            repo_acciones,
            repo_factos,
            obtener_eventos_dia="no-callable",  # type: ignore[arg-type]
        )

    for tipo_no_mvp in ("comida_inicio", "comida_fin", "", "1bad"):
        with pytest.raises(ValueError):
            caso_uso.ejecutar(actor_emp_num="E003", m_type=tipo_no_mvp)

    assert repo_marcajes.llamadas_registrar == 0
    assert repo_factos.listar() == []


def test_registrar_marcaje_propio_supervisor_y_factos_deterministas() -> None:
    (
        _repo_emp,
        repo_marcajes,
        _repo_acc,
        repo_factos,
        reloj,
        caso_uso,
    ) = _construir_entorno()

    # Marcaje propio (CDMX -> UTC en entidad y Facto).
    reloj.instante = BASE_CDMX
    res_entr = caso_uso.ejecutar(actor_emp_num=" e003 ", m_type=" ENTRADA ")
    assert res_entr.m_id == 1
    assert res_entr.m_emp == "E003"
    assert res_entr.m_by == "E003"
    assert res_entr.m_type == TIPO_ENTRADA
    assert res_entr.m_time == BASE_UTC
    assert res_entr.accion_id == int(AccionId.REG_ENTR)
    assert res_entr.por_supervisor is False
    assert res_entr.estado_dia_resultante is EstadoDiaMarcaje.EN_JORNADA
    assert res_entr.fecha_local == date(2026, 12, 21)

    facto_entr = repo_factos.obtener_por_id(res_entr.facto_id or 0)
    assert facto_entr is not None
    assert facto_entr.f_action == 3
    assert facto_entr.f_by == "E003"
    assert facto_entr.f_affected == "E003"
    assert facto_entr.f_time == BASE_UTC
    esperado_json_entr = json.dumps(
        {
            "m_by": "E003",
            "m_emp": "E003",
            "m_id": 1,
            "m_time": BASE_UTC.isoformat(timespec="microseconds"),
            "m_type": "entrada",
            "por_supervisor": False,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    assert facto_entr.f_detail == esperado_json_entr

    # Marcaje por supervisor (E002 sobre reporte directo E003).
    salida_utc = BASE_UTC + timedelta(hours=8)
    reloj.instante = salida_utc
    res_exit = caso_uso.ejecutar(
        actor_emp_num="E002",
        target_emp_num="E003",
        m_type=TIPO_SALIDA,
    )
    assert res_exit.m_emp == "E003"
    assert res_exit.m_by == "E002"
    assert res_exit.accion_id == int(AccionId.REG_EXIT)
    assert res_exit.por_supervisor is True
    assert res_exit.estado_dia_resultante is EstadoDiaMarcaje.COMPLETO

    facto_exit = repo_factos.obtener_por_id(res_exit.facto_id or 0)
    assert facto_exit is not None
    assert facto_exit.f_action == 4
    assert facto_exit.f_by == "E002"
    assert facto_exit.f_affected == "E003"
    assert facto_exit.f_time == salida_utc
    detalle_exit = json.loads(facto_exit.f_detail or "{}")
    assert detalle_exit["por_supervisor"] is True
    assert detalle_exit["m_by"] == "E002"
    assert detalle_exit["m_emp"] == "E003"
    assert len(repo_marcajes.listar_por_empleado_en_rango(
        "E003",
        BASE_UTC - timedelta(minutes=1),
        salida_utc + timedelta(minutes=1),
    )) == 2


def test_antirrebote_global_limites_cero_y_delta_negativo() -> None:
    (
        _repo_emp,
        repo_marcajes,
        _repo_acc,
        repo_factos,
        reloj,
        caso_uso,
    ) = _construir_entorno(debounce_segundos=60)

    caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)

    # Doble clic cambiando de "entrada" a "salida" a los 59.999999 s.
    reloj.instante = BASE_UTC + timedelta(seconds=59, microseconds=999999)
    with pytest.raises(MarcajeDuplicadoRecienteError) as exc_info:
        caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_SALIDA)

    assert exc_info.value.emp_num == "E003"
    assert exc_info.value.m_type == TIPO_SALIDA
    assert exc_info.value.ultimo_m_type == TIPO_ENTRADA
    assert exc_info.value.debounce_segundos == 60
    assert exc_info.value.segundos_restantes == 1
    assert repo_marcajes.llamadas_obtener_ultimo[-1] == ("E003", None)
    assert repo_marcajes.llamadas_registrar == 1
    assert len(repo_factos.listar()) == 1

    # Exactamente a los 60.000000 s procede.
    reloj.instante = BASE_UTC + timedelta(seconds=60)
    res_exit = caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_SALIDA)
    assert res_exit.estado_dia_resultante is EstadoDiaMarcaje.COMPLETO

    # debounce_segundos=0 desactiva el antirrebote.
    (
        _repo_emp0,
        _repo_m0,
        _repo_a0,
        _repo_f0,
        reloj0,
        caso_cero,
    ) = _construir_entorno(debounce_segundos=0)
    caso_cero.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)
    reloj0.instante = BASE_UTC
    res_cero = caso_cero.ejecutar(actor_emp_num="E003", m_type=TIPO_SALIDA)
    assert res_cero.estado_dia_resultante is EstadoDiaMarcaje.COMPLETO

    # delta < 0 no dispara antirrebote (pasa a la máquina de estados).
    (
        _repo_emp_neg,
        _repo_m_neg,
        _repo_a_neg,
        _repo_f_neg,
        reloj_neg,
        caso_neg,
    ) = _construir_entorno(debounce_segundos=60)
    caso_neg.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)
    reloj_neg.instante = BASE_UTC - timedelta(seconds=10)
    with pytest.raises(SecuenciaMarcajeInvalidaError) as exc_seq:
        caso_neg.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)
    assert exc_seq.value.estado_actual == EstadoDiaMarcaje.EN_JORNADA.value


def test_autorizacion_target_inactivo_catalogo_y_reloj_naive() -> None:
    reporte_de_inactivo = EmpleadoRegistro(
        emp_num="E006",
        emp_reg="MX",
        emp_fname="Luis",
        emp_lname="Soto",
        emp_pos="Analista",
        is_active=True,
        boss_id="E005",
    )
    (
        _repo_emp,
        repo_marcajes,
        _repo_acc,
        repo_factos,
        reloj,
        caso_uso,
    ) = _construir_entorno(empleados_extra=[reporte_de_inactivo])

    # Propio: actor inexistente e inactivo.
    with pytest.raises(PermisoDenegadoError):
        caso_uso.ejecutar(actor_emp_num="E999", m_type=TIPO_ENTRADA)
    with pytest.raises(MarcajeNoPermitidoError):
        caso_uso.ejecutar(actor_emp_num="E005", m_type=TIPO_ENTRADA)

    # Supervisor: target inactivo (E005 reporta a E001).
    with pytest.raises(MarcajeNoPermitidoError):
        caso_uso.ejecutar(
            actor_emp_num="E001",
            target_emp_num="E005",
            m_type=TIPO_ENTRADA,
        )

    # Supervisor: jerarquía inválida, target inexistente y actor inactivo.
    with pytest.raises(PermisoDenegadoError):
        caso_uso.ejecutar(
            actor_emp_num="E002",
            target_emp_num="E001",
            m_type=TIPO_ENTRADA,
        )
    with pytest.raises(EmpleadoNoEncontradoError):
        caso_uso.ejecutar(
            actor_emp_num="E001",
            target_emp_num="E999",
            m_type=TIPO_ENTRADA,
        )
    with pytest.raises(PermisoDenegadoError):
        caso_uso.ejecutar(
            actor_emp_num="E005",
            target_emp_num="E006",
            m_type=TIPO_ENTRADA,
        )

    # Reloj naive y no-datetime.
    reloj.instante = datetime(2026, 12, 21, 9, 0, 0)
    with pytest.raises(ValueError):
        caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)
    reloj.instante = "2026-12-21T15:00:00+00:00"  # type: ignore[assignment]
    with pytest.raises(TypeError):
        caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)

    # Catálogo ausente o alterado.
    acciones_rotas = RepositorioAccionesEnMemoria(
        [Accion(acc_ID=3, acc_name="Otra", acc_desc="Alterada")]
    )
    (
        _e2,
        repo_m2,
        _a2,
        repo_f2,
        _r2,
        caso_cat,
    ) = _construir_entorno(acciones=acciones_rotas)
    with pytest.raises(AccionNoDisponibleError):
        caso_cat.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)
    with pytest.raises(AccionNoDisponibleError):
        caso_cat.ejecutar(actor_emp_num="E003", m_type=TIPO_SALIDA)

    assert repo_marcajes.llamadas_registrar == 0
    assert repo_factos.listar() == []
    assert repo_m2.llamadas_registrar == 0
    assert repo_f2.listar() == []


def test_secuencia_diaria_reinicio_cdmx_supervisor_y_fin_de_semana() -> None:
    (
        _repo_emp,
        repo_marcajes,
        _repo_acc,
        repo_factos,
        reloj,
        caso_uso,
    ) = _construir_entorno(debounce_segundos=60)

    # "salida" sin "entrada" -> rechazada sin escribir.
    with pytest.raises(SecuenciaMarcajeInvalidaError) as exc1:
        caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_SALIDA)
    assert exc1.value.estado_actual == EstadoDiaMarcaje.SIN_INICIO.value
    assert exc1.value.fecha_local == date(2026, 12, 21)

    # "entrada" válida; segunda "entrada" (>60 s) -> rechazada.
    caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)
    reloj.instante = BASE_UTC + timedelta(minutes=5)
    with pytest.raises(SecuenciaMarcajeInvalidaError) as exc2:
        caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)
    assert exc2.value.estado_actual == EstadoDiaMarcaje.EN_JORNADA.value

    # Supervisor E002 se evalúa sobre el día de E003, no sobre el suyo propio.
    reloj.instante = BASE_UTC + timedelta(minutes=10)
    res_exit_e003 = caso_uso.ejecutar(
        actor_emp_num="E002",
        target_emp_num="E003",
        m_type=TIPO_SALIDA,
    )
    assert res_exit_e003.estado_dia_resultante is EstadoDiaMarcaje.COMPLETO

    # 3er marcaje en COMPLETO (ni entrada ni salida).
    reloj.instante = BASE_UTC + timedelta(minutes=20)
    for tipo_extra in (TIPO_ENTRADA, TIPO_SALIDA):
        with pytest.raises(SecuenciaMarcajeInvalidaError) as exc3:
            caso_uso.ejecutar(actor_emp_num="E003", m_type=tipo_extra)
        assert exc3.value.estado_actual == EstadoDiaMarcaje.COMPLETO.value

    # E002 (aún SIN_INICIO) puede marcar su propia entrada pese a E003 COMPLETO.
    res_e002 = caso_uso.ejecutar(actor_emp_num="E002", m_type=TIPO_ENTRADA)
    assert res_e002.m_emp == "E002"

    # Cruce nocturno UTC/CDMX + día previo con solo "entrada" sin autocierre.
    reloj.instante = datetime(2026, 12, 20, 23, 59, 30, tzinfo=ZONA_CDMX)
    res_dom = caso_uso.ejecutar(actor_emp_num="E004", m_type=TIPO_ENTRADA)
    assert res_dom.fecha_local == date(2026, 12, 20)

    # 40 s después ya es 2026-12-21 local, pero el debounce global aún bloquea.
    reloj.instante = datetime(2026, 12, 21, 0, 0, 10, tzinfo=ZONA_CDMX)
    with pytest.raises(MarcajeDuplicadoRecienteError):
        caso_uso.ejecutar(actor_emp_num="E004", m_type=TIPO_ENTRADA)

    # Tras 60 s, 2026-12-21 reinicia a SIN_INICIO: rechaza salida, admite entrada.
    reloj.instante = datetime(2026, 12, 21, 0, 1, 0, tzinfo=ZONA_CDMX)
    with pytest.raises(SecuenciaMarcajeInvalidaError) as exc_roll:
        caso_uso.ejecutar(actor_emp_num="E004", m_type=TIPO_SALIDA)
    assert exc_roll.value.estado_actual == EstadoDiaMarcaje.SIN_INICIO.value
    assert exc_roll.value.fecha_local == date(2026, 12, 21)

    res_lun = caso_uso.ejecutar(actor_emp_num="E004", m_type=TIPO_ENTRADA)
    assert res_lun.fecha_local == date(2026, 12, 21)

    # Día previo de E004 conserva solo su entrada (sin salida ficticia).
    eventos_dom = repo_marcajes.listar_por_empleado_en_rango(
        "E004",
        datetime(2026, 12, 20, 6, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 21, 6, 0, 0, tzinfo=timezone.utc),
    )
    assert [ev.m_type for ev in eventos_dom] == [TIPO_ENTRADA]

    # Fin de semana (sábado 2026-12-19): secuencia diaria también se exige.
    reloj.instante = datetime(2026, 12, 19, 10, 0, 0, tzinfo=ZONA_CDMX)
    with pytest.raises(SecuenciaMarcajeInvalidaError):
        caso_uso.ejecutar(actor_emp_num="E001", m_type=TIPO_SALIDA)
    assert len(repo_factos.listar()) == 5


@pytest.mark.parametrize(
    "marcajes_anomalos",
    [
        [
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_SALIDA,
                m_time=BASE_UTC - timedelta(hours=2),
            )
        ],
        [
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=BASE_UTC - timedelta(hours=3),
            ),
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=BASE_UTC - timedelta(hours=2),
            ),
        ],
        [
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=BASE_UTC - timedelta(hours=3),
            ),
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_SALIDA,
                m_time=BASE_UTC - timedelta(hours=2),
            ),
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_SALIDA,
                m_time=BASE_UTC - timedelta(hours=1),
            ),
        ],
        [
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_SALIDA,
                m_time=BASE_UTC - timedelta(hours=3),
            ),
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=BASE_UTC - timedelta(hours=2),
            ),
        ],
    ],
)
def test_estado_inconsistente_defensivo_rechaza_nuevos_marcajes(
    marcajes_anomalos: list[Marcaje],
) -> None:
    (
        _repo_emp,
        repo_marcajes,
        _repo_acc,
        repo_factos,
        _reloj,
        caso_uso,
    ) = _construir_entorno(marcajes_iniciales=marcajes_anomalos)

    with pytest.raises(SecuenciaMarcajeInvalidaError) as exc_info:
        caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_SALIDA)

    assert exc_info.value.estado_actual == EstadoDiaMarcaje.INCONSISTENTE.value
    assert repo_marcajes.llamadas_registrar == 0
    assert repo_factos.listar() == []


def test_costura_obtener_eventos_dia_con_olvido_simulado_e_ignora_futuros() -> None:
    def proveedor_con_olvido(
        _emp_num: str,
        _desde: datetime,
        _hasta: datetime,
    ) -> list[EventoJornada]:
        return [
            EventoJornada(
                m_type=TIPO_ENTRADA,
                m_time=BASE_UTC - timedelta(hours=4),
                origen="solicitud",
                solicitud_id=99,
            ),
            EventoJornada(
                m_type="comida_inicio",
                m_time=BASE_UTC - timedelta(hours=1),
                origen="marcaje",
            ),
        ]

    (
        _repo_emp,
        repo_marcajes,
        _repo_acc,
        repo_factos,
        _reloj,
        caso_uso,
    ) = _construir_entorno(obtener_eventos_dia=proveedor_con_olvido)

    resultado = caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_SALIDA)
    assert resultado.estado_dia_resultante is EstadoDiaMarcaje.COMPLETO
    assert repo_marcajes.llamadas_registrar == 1
    assert len(repo_factos.listar()) == 1


def test_fallo_parcial_factos_y_firma_auditoria_incompleta_intacta(
    caplog: pytest.LogCaptureFixture,
) -> None:
    (
        _repo_emp,
        repo_marcajes,
        _repo_acc,
        repo_factos,
        _reloj,
        caso_uso,
    ) = _construir_entorno()
    repo_factos.error_en_registrar = ErrorPersistencia("fallo simulado")

    with caplog.at_level(logging.ERROR):
        with pytest.raises(AuditoriaMarcajeIncompletaError) as exc_info:
            caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)

    error = exc_info.value
    assert error.operacion == "Reg_entr"
    assert error.m_id == 1
    assert error.m_emp == "E003"
    assert error.m_by == "E003"
    assert error.m_type == TIPO_ENTRADA
    assert error.m_time == BASE_UTC
    assert repo_marcajes.obtener_por_id(1) is not None
    assert "m_id=1" in caplog.text

    parametros = tuple(inspect.signature(AuditoriaIncompletaError.__init__).parameters)
    assert parametros == (
        "self",
        "mensaje",
        "operacion",
        "usr_empnum",
        "usr_name",
        "usr_ID",
    )


def test_pureza_ast_sin_settings_ni_zoneinfo_en_marcaje() -> None:
    for rel in (
        "src/domain/jornada.py",
        "src/application/use_cases/registrar_marcaje.py",
    ):
        imports = _listar_imports_modulo(RAIZ_PROYECTO / rel)
        assert not any(
            nombre == "settings" or nombre.endswith(".settings")
            for nombre in imports
        ), f"Import prohibido de settings.py en {rel}: {imports}"

    imports_marcaje = _listar_imports_modulo(
        RAIZ_PROYECTO / "src/domain/marcaje.py"
    )
    assert "zoneinfo" not in imports_marcaje
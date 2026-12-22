"""
Pruebas de integración SQLite del núcleo Solicitudes_marcaje (C9):
esquema, índices parciales únicos, FKs RESTRICT, CHECK constraints,
errores.py, repositorio SQLAlchemy, flujo completo con Factos/Marcajes
y verificación del cableado de obtener_eventos_dia en bootstrap.py.
"""

from datetime import date, datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo

from flask import Flask
from flask.testing import FlaskClient
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.errores import (
    manejar_errores_persistencia,
)
from src.adapters.outbound.persistence.marcajes_models import MarcajeModel
from src.adapters.outbound.persistence.repositorio_auditoria_sqlalchemy import (
    RepositorioAccionesSQLAlchemy,
    RepositorioFactosSQLAlchemy,
)
from src.adapters.outbound.persistence.repositorio_identidad_sqlalchemy import (
    RepositorioEmpleadosRegistroSQLAlchemy,
)
from src.adapters.outbound.persistence.repositorio_marcajes_sqlalchemy import (
    RepositorioMarcajesSQLAlchemy,
)
from src.adapters.outbound.persistence.repositorio_solicitudes_sqlalchemy import (
    RepositorioSolicitudesMarcajeSQLAlchemy,
)
from src.adapters.outbound.persistence.seed import seed_desarrollo
from src.adapters.outbound.persistence.solicitudes_models import (
    SolicitudMarcajeModel,
)
from src.application.exceptions import (
    ErrorPersistencia,
    ReferenciaInexistenteError,
    SolicitudDuplicadaError,
    SolicitudNoEncontradaError,
    SolicitudNoPermitidaError,
    SolicitudYaDecididaError,
)
from src.application.use_cases.proyeccion_marcajes import (
    ProyectorEventosJornada,
)
from src.application.use_cases.registrar_marcaje import RegistrarMarcaje
from src.application.use_cases.solicitudes_marcaje import (
    AprobarSolicitud,
    RechazarSolicitud,
    SolicitarCorreccion,
)
from src.domain.acciones import AccionId
from src.domain.jornada import rango_utc_para_fecha
from src.domain.marcaje import TIPO_ENTRADA, TIPO_SALIDA, Marcaje
from src.domain.solicitud_marcaje import EstadoSolicitud, SolicitudMarcaje

_PASSWORD_DEV = "ClaveDev2026!"
_ZONA_CDMX = ZoneInfo("America/Mexico_City")
_DIA = date(2026, 12, 21)
_ENTRADA_CDMX = datetime(2026, 12, 21, 9, 30, 0, tzinfo=_ZONA_CDMX)
_CORREGIDA_CDMX = datetime(2026, 12, 21, 9, 0, 0, tzinfo=_ZONA_CDMX)
_SALIDA_CDMX = datetime(2026, 12, 21, 18, 0, 0, tzinfo=_ZONA_CDMX)
_AHORA_CDMX = datetime(2026, 12, 21, 19, 0, 0, tzinfo=_ZONA_CDMX)
_ENTRADA_UTC = _ENTRADA_CDMX.astimezone(timezone.utc)
_CORREGIDA_UTC = _CORREGIDA_CDMX.astimezone(timezone.utc)
_AHORA_UTC = _AHORA_CDMX.astimezone(timezone.utc)


def _no_filtra_detalles(mensaje: str) -> None:
    for token in (
        "solicitudes_marcaje",
        "sol_event_id",
        "sol_requester_id",
        "sqlite",
        "select ",
        "update ",
        "delete ",
        "foreign key",
    ):
        assert token not in mensaje.lower(), f"Fuga '{token}' en: {mensaje}"


def _extraer_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html)
    assert match is not None, "No se encontró csrf_token en la respuesta HTML."
    return match.group(1)


def test_esquema_solicitudes_indices_fks_sin_triggers_y_checks(
    app: Flask,
) -> None:
    with app.app_context():
        inspector = inspect(db.engine)
        columnas = {
            col["name"]
            for col in inspector.get_columns("Solicitudes_marcaje")
        }
        assert columnas == {
            "sol_ID",
            "sol_event_id",
            "sol_requester_id",
            "sol_approver_id",
            "sol_status",
            "sol_description",
            "sol_prevtime",
            "sol_newtime",
            "sol_fecha_local",
            "sol_eventtype",
            "sol_created_at",
            "sol_decided_at",
        }

        triggers = db.session.execute(
            text(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'trigger' AND tbl_name = 'Solicitudes_marcaje'"
            )
        ).scalars().all()
        assert triggers == []

        indices = {
            idx["name"]: (idx["unique"], idx["column_names"])
            for idx in inspector.get_indexes("Solicitudes_marcaje")
        }
        assert indices["uq_solicitudes_marcaje_event_id"] == (
            1,
            ["sol_event_id"],
        )
        assert indices["uq_solicitudes_marcaje_olvido"] == (
            1,
            ["sol_requester_id", "sol_fecha_local", "sol_eventtype"],
        )

        fks = db.session.execute(
            text('PRAGMA foreign_key_list("Solicitudes_marcaje")')
        ).mappings().all()
        fks_por_col = {fila["from"]: fila for fila in fks}
        assert fks_por_col["sol_event_id"]["table"] == "Marcajes"
        assert fks_por_col["sol_event_id"]["on_delete"] == "RESTRICT"
        assert fks_por_col["sol_requester_id"]["table"] == "Empleados"
        assert fks_por_col["sol_requester_id"]["on_delete"] == "RESTRICT"
        assert fks_por_col["sol_approver_id"]["table"] == "Empleados"
        assert fks_por_col["sol_approver_id"]["on_delete"] == "RESTRICT"

        seed_desarrollo(_PASSWORD_DEV)
        repo_marc = RepositorioMarcajesSQLAlchemy()
        m1 = repo_marc.registrar(
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=_ENTRADA_UTC,
            )
        )

        # Par event_id/prevtime inconsistente, autoaprobación, status inválido,
        # new == prev, descripción vacía y eventtype inválido.
        sentencias_invalidas = [
            (
                'INSERT INTO "Solicitudes_marcaje" '
                "(sol_event_id, sol_requester_id, sol_description, sol_newtime, "
                "sol_fecha_local, sol_eventtype, sol_created_at) VALUES "
                f"({m1.m_id}, 'E003', 'ok', "
                f"'{_CORREGIDA_UTC.isoformat(timespec='microseconds')}', "
                f"'{_DIA.isoformat()}', 'entrada', "
                f"'{_AHORA_UTC.isoformat(timespec='microseconds')}')"
            ),
            (
                'INSERT INTO "Solicitudes_marcaje" '
                "(sol_requester_id, sol_approver_id, sol_status, sol_description, "
                "sol_newtime, sol_fecha_local, sol_eventtype, sol_created_at, "
                "sol_decided_at) VALUES "
                "('E003', 'E003', 'approved', 'auto', "
                f"'{_CORREGIDA_UTC.isoformat(timespec='microseconds')}', "
                f"'{_DIA.isoformat()}', 'entrada', "
                f"'{_AHORA_UTC.isoformat(timespec='microseconds')}', "
                f"'{_AHORA_UTC.isoformat(timespec='microseconds')}')"
            ),
            (
                'INSERT INTO "Solicitudes_marcaje" '
                "(sol_requester_id, sol_status, sol_description, sol_newtime, "
                "sol_fecha_local, sol_eventtype, sol_created_at) VALUES "
                "('E003', 'cancelled', 'ok', "
                f"'{_CORREGIDA_UTC.isoformat(timespec='microseconds')}', "
                f"'{_DIA.isoformat()}', 'entrada', "
                f"'{_AHORA_UTC.isoformat(timespec='microseconds')}')"
            ),
            (
                'INSERT INTO "Solicitudes_marcaje" '
                "(sol_event_id, sol_requester_id, sol_description, sol_prevtime, "
                "sol_newtime, sol_fecha_local, sol_eventtype, sol_created_at) "
                f"VALUES ({m1.m_id}, 'E003', 'ok', "
                f"'{_ENTRADA_UTC.isoformat(timespec='microseconds')}', "
                f"'{_ENTRADA_UTC.isoformat(timespec='microseconds')}', "
                f"'{_DIA.isoformat()}', 'entrada', "
                f"'{_AHORA_UTC.isoformat(timespec='microseconds')}')"
            ),
            (
                'INSERT INTO "Solicitudes_marcaje" '
                "(sol_requester_id, sol_description, sol_newtime, "
                "sol_fecha_local, sol_eventtype, sol_created_at) VALUES "
                "('E003', '   ', "
                f"'{_CORREGIDA_UTC.isoformat(timespec='microseconds')}', "
                f"'{_DIA.isoformat()}', 'entrada', "
                f"'{_AHORA_UTC.isoformat(timespec='microseconds')}')"
            ),
            (
                'INSERT INTO "Solicitudes_marcaje" '
                "(sol_requester_id, sol_description, sol_newtime, "
                "sol_fecha_local, sol_eventtype, sol_created_at) VALUES "
                "('E003', 'ok', "
                f"'{_CORREGIDA_UTC.isoformat(timespec='microseconds')}', "
                f"'{_DIA.isoformat()}', 'Entrada', "
                f"'{_AHORA_UTC.isoformat(timespec='microseconds')}')"
            ),
        ]
        for sql in sentencias_invalidas:
            with pytest.raises(IntegrityError):
                db.session.execute(text(sql))
                db.session.commit()
            db.session.rollback()

        # sol_created_at es NOT NULL explícito sin default silencioso.
        with pytest.raises(IntegrityError):
            db.session.execute(
                text(
                    'INSERT INTO "Solicitudes_marcaje" '
                    "(sol_requester_id, sol_description, sol_newtime, "
                    "sol_fecha_local, sol_eventtype) VALUES "
                    "('E003', 'sin created', "
                    f"'{_CORREGIDA_UTC.isoformat(timespec='microseconds')}', "
                    f"'{_DIA.isoformat()}', 'entrada')"
                )
            )
            db.session.commit()
        db.session.rollback()

        # UTCDateTime rechaza naive vía errores.py.
        with pytest.raises(ValueError):
            with manejar_errores_persistencia():
                db.session.add(
                    SolicitudMarcajeModel(
                        sol_requester_id="E003",
                        sol_description="naive",
                        sol_newtime=datetime(2026, 12, 21, 9, 0),
                        sol_fecha_local=_DIA,
                        sol_eventtype=TIPO_ENTRADA,
                        sol_created_at=_AHORA_UTC,
                    )
                )
                db.session.commit()


def test_repositorio_solicitudes_unicidad_decision_y_consultas(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = RepositorioSolicitudesMarcajeSQLAlchemy()
    for nombre in dir(repo):
        assert not any(
            p in nombre.lower()
            for p in ("delete", "eliminar", "borrar", "revert")
        )

    with app.app_context():
        seed_desarrollo(_PASSWORD_DEV)
        repo_marc = RepositorioMarcajesSQLAlchemy()
        m1 = repo_marc.registrar(
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=_ENTRADA_UTC,
            )
        )

        # FK inexistente -> ReferenciaInexistenteError sin fuga interna.
        with pytest.raises(ReferenciaInexistenteError) as exc_fk:
            repo.crear(
                SolicitudMarcaje(
                    sol_event_id=9999,
                    sol_requester_id="E003",
                    sol_description="fk mala",
                    sol_prevtime=_ENTRADA_UTC,
                    sol_newtime=_CORREGIDA_UTC,
                    sol_fecha_local=_DIA,
                    sol_eventtype=TIPO_ENTRADA,
                    sol_created_at=_AHORA_UTC,
                )
            )
        _no_filtra_detalles(str(exc_fk.value))

        # Alta de corrección y unicidad estricta por sol_event_id.
        s_corr = repo.crear(
            SolicitudMarcaje(
                sol_event_id=m1.m_id,
                sol_requester_id="E003",
                sol_description="Ajuste entrada",
                sol_prevtime=_ENTRADA_UTC,
                sol_newtime=_CORREGIDA_UTC,
                sol_fecha_local=_DIA,
                sol_eventtype=TIPO_ENTRADA,
                sol_created_at=_AHORA_UTC,
            )
        )
        assert s_corr.sol_ID is not None
        assert repo.obtener_por_event_id(m1.m_id or 0) == s_corr

        with pytest.raises(SolicitudDuplicadaError) as exc_dup1:
            repo.crear(
                SolicitudMarcaje(
                    sol_event_id=m1.m_id,
                    sol_requester_id="E003",
                    sol_description="Duplicada",
                    sol_prevtime=_ENTRADA_UTC,
                    sol_newtime=_CORREGIDA_UTC - timedelta(minutes=5),
                    sol_fecha_local=_DIA,
                    sol_eventtype=TIPO_ENTRADA,
                    sol_created_at=_AHORA_UTC,
                )
            )
        _no_filtra_detalles(str(exc_dup1.value))

        # Alta de olvido y unicidad estricta por (emp, fecha, tipo).
        s_olv = repo.crear(
            SolicitudMarcaje(
                sol_requester_id="E003",
                sol_description="Olvidé salida",
                sol_newtime=_SALIDA_CDMX,
                sol_fecha_local=_DIA,
                sol_eventtype=TIPO_SALIDA,
                sol_created_at=_AHORA_UTC + timedelta(seconds=10),
            )
        )
        assert repo.obtener_olvido("e003", _DIA, "SALIDA") == s_olv

        with pytest.raises(SolicitudDuplicadaError):
            repo.crear(
                SolicitudMarcaje(
                    sol_requester_id="E003",
                    sol_description="Segundo olvido salida",
                    sol_newtime=_SALIDA_CDMX + timedelta(minutes=5),
                    sol_fecha_local=_DIA,
                    sol_eventtype=TIPO_SALIDA,
                    sol_created_at=_AHORA_UTC + timedelta(seconds=20),
                )
            )

        # Cola FIFO en listar_por_solicitantes con PENDIENTE.
        assert repo.listar_por_solicitantes([]) == []
        cola = repo.listar_por_solicitantes(
            ["E003"],
            estado=EstadoSolicitud.PENDIENTE,
        )
        assert [s.sol_ID for s in cola] == [s_corr.sol_ID, s_olv.sol_ID]

        # decidir(): inexistente, autoaprobación, rechazo y doble decisión.
        with pytest.raises(SolicitudNoEncontradaError):
            repo.decidir(
                sol_ID=9999,
                nuevo_estado=EstadoSolicitud.APROBADA,
                approver_emp_num="E002",
                decided_at_utc=_AHORA_UTC + timedelta(minutes=1),
            )
        with pytest.raises(SolicitudNoPermitidaError):
            repo.decidir(
                sol_ID=s_corr.sol_ID or 0,
                nuevo_estado=EstadoSolicitud.APROBADA,
                approver_emp_num="E003",
                decided_at_utc=_AHORA_UTC + timedelta(minutes=1),
            )

        rechazada = repo.decidir(
            sol_ID=s_corr.sol_ID or 0,
            nuevo_estado=EstadoSolicitud.RECHAZADA,
            approver_emp_num="E002",
            decided_at_utc=_AHORA_UTC + timedelta(minutes=1),
        )
        assert rechazada.sol_status is EstadoSolicitud.RECHAZADA
        with pytest.raises(SolicitudYaDecididaError):
            repo.decidir(
                sol_ID=s_corr.sol_ID or 0,
                nuevo_estado=EstadoSolicitud.APROBADA,
                approver_emp_num="E002",
                decided_at_utc=_AHORA_UTC + timedelta(minutes=2),
            )

        # Aprobar olvido y validar contar_aprobadas_en_rango.
        aprobada = repo.decidir(
            sol_ID=s_olv.sol_ID or 0,
            nuevo_estado=EstadoSolicitud.APROBADA,
            approver_emp_num="E002",
            decided_at_utc=_AHORA_UTC + timedelta(minutes=3),
        )
        assert aprobada.sol_status is EstadoSolicitud.APROBADA

        d_ini, d_fin = rango_utc_para_fecha(_DIA, "America/Mexico_City")
        assert repo.contar_aprobadas_en_rango(["E003"], d_ini, d_fin) == 1
        assert (
            repo.contar_aprobadas_en_rango(
                ["E003"],
                d_ini,
                d_fin,
                solo_correcciones=True,
            )
            == 0
        )
        assert (
            repo.contar_aprobadas_en_rango(
                ["E003"],
                d_ini,
                d_fin,
                solo_correcciones=False,
            )
            == 1
        )
        assert repo.contar_aprobadas_en_rango([], d_ini, d_fin) == 0

        # Error SQLAlchemy genérico hace rollback y no filtra detalles.
        def _fallar_commit() -> None:
            raise SQLAlchemyError("INTERNAL SOLICITUDES BOOM")

        monkeypatch.setattr(db.session, "commit", _fallar_commit)
        with pytest.raises(ErrorPersistencia) as exc_db:
            repo.crear(
                SolicitudMarcaje(
                    sol_requester_id="E004",
                    sol_description="falla commit",
                    sol_newtime=_CORREGIDA_UTC,
                    sol_fecha_local=_DIA,
                    sol_eventtype=TIPO_ENTRADA,
                    sol_created_at=_AHORA_UTC,
                )
            )
        _no_filtra_detalles(str(exc_db.value))


def test_flujo_completo_sqlite_y_costura_bootstrap_post_marcajes(
    app: Flask,
    client: FlaskClient,
) -> None:
    """
    Confirma el flujo completo Solicitar -> Aprobar -> Proyección ->
    RegistrarMarcaje en SQLite y verifica que bootstrap.py cableó
    obtener_eventos_dia al atender POST /marcajes.
    """
    with app.app_context():
        seed_desarrollo(_PASSWORD_DEV)
        repo_emp = RepositorioEmpleadosRegistroSQLAlchemy()
        repo_marc = RepositorioMarcajesSQLAlchemy()
        repo_sol = RepositorioSolicitudesMarcajeSQLAlchemy()
        repo_acc = RepositorioAccionesSQLAlchemy()
        repo_fac = RepositorioFactosSQLAlchemy()

        hoy_local = datetime.now(timezone.utc).astimezone(_ZONA_CDMX).date()
        inicio_utc, _fin_utc = rango_utc_para_fecha(
            hoy_local,
            "America/Mexico_City",
        )
        ahora_utc = datetime.now(timezone.utc)

        solicitar = SolicitarCorreccion(
            repositorio_empleados=repo_emp,
            repositorio_marcajes=repo_marc,
            repositorio_solicitudes=repo_sol,
            repositorio_acciones=repo_acc,
            repositorio_factos=repo_fac,
            reloj=lambda: ahora_utc,
        )
        aprobar = AprobarSolicitud(
            repositorio_empleados=repo_emp,
            repositorio_marcajes=repo_marc,
            repositorio_solicitudes=repo_sol,
            repositorio_acciones=repo_acc,
            repositorio_factos=repo_fac,
            reloj=lambda: ahora_utc,
        )
        proyector = ProyectorEventosJornada(repo_marc, repo_sol)
        registrar = RegistrarMarcaje(
            repositorio_empleados=repo_emp,
            repositorio_marcajes=repo_marc,
            repositorio_acciones=repo_acc,
            repositorio_factos=repo_fac,
            obtener_eventos_dia=proyector.obtener_eventos_dia,
            reloj=lambda: ahora_utc,
        )

        # Olvido de entrada aprobado hoy a las 00:00 local (siempre <= ahora).
        sol = solicitar.ejecutar(
            actor_emp_num="E003",
            sol_eventtype=TIPO_ENTRADA,
            sol_newtime=inicio_utc,
            sol_description="Olvidé entrada de hoy",
        )
        aprobar.ejecutar(
            actor_emp_num="E002",
            sol_ID=sol.sol_ID or 0,
        )
        assert len(repo_fac.listar(f_action=int(AccionId.REQUEST_CORR))) == 1
        assert len(repo_fac.listar(f_action=int(AccionId.ACCEPT_CORR))) == 1
        assert db.session.query(MarcajeModel).count() == 0

        # Proyección local permite consultar rechazo/aprobación sin tocar Marcajes.
        rechazar = RechazarSolicitud(
            repositorio_empleados=repo_emp,
            repositorio_solicitudes=repo_sol,
            repositorio_acciones=repo_acc,
            repositorio_factos=repo_fac,
            reloj=lambda: ahora_utc,
        )
        sol_rec = solicitar.ejecutar(
            actor_emp_num="E004",
            sol_eventtype=TIPO_ENTRADA,
            sol_newtime=inicio_utc,
            sol_description="Solicitud de prueba para rechazo",
        )
        rechazar.ejecutar(actor_emp_num="E002", sol_ID=sol_rec.sol_ID or 0)
        assert len(repo_fac.listar(f_action=int(AccionId.DECLINE_CORR))) == 1

        # Verificar que el caso de uso directo con proyector bloquea 2ª entrada.
        with pytest.raises(Exception):
            registrar.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)

    # Verificar vía HTTP que bootstrap.py inyectó obtener_eventos_dia en Flask.
    login_page = client.get("/login")
    csrf = _extraer_csrf(login_page.get_data(as_text=True))
    login_resp = client.post(
        "/login",
        data={
            "usr_name": "ana.lopez",
            "password": _PASSWORD_DEV,
            "csrf_token": csrf,
        },
        follow_redirects=True,
    )
    assert login_resp.status_code == 200

    # En C10, POST /marcajes consume ProyectorEventosJornada: con el olvido
    # de "entrada" aprobado hoy, el día está EN_JORNADA y registra "salida".
    csrf_home = _extraer_csrf(login_resp.get_data(as_text=True))
    resp_marcaje = client.post(
        "/marcajes",
        data={"csrf_token": csrf_home},
        follow_redirects=False,
    )
    assert resp_marcaje.status_code == 302
    assert resp_marcaje.headers["Location"].endswith("/")

    with app.app_context():
        marcajes_hoy = (
            db.session.query(MarcajeModel)
            .filter_by(m_emp="E003")
            .order_by(MarcajeModel.m_id.asc())
            .all()
        )
        assert len(marcajes_hoy) == 1
        assert marcajes_hoy[0].m_type == "salida"
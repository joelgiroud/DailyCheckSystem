"""Pruebas de integración HTTP para Commit C11 (Equipo, Crear cuenta y Dashboard)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re
from typing import Any

from flask import Flask
from flask.testing import FlaskClient
import pytest

from src.adapters.inbound.web import rutas as modulo_rutas
from src.adapters.inbound.web import rutas_equipo as modulo_rutas_equipo
from src.adapters.outbound.persistence.auditoria_models import FactoModel
from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,
    UsuarioModel,
)
from src.adapters.outbound.persistence.marcajes_models import MarcajeModel
from src.adapters.outbound.persistence.solicitudes_models import (
    SolicitudMarcajeModel,
)
from src.application.use_cases import (
    registrar_marcaje as registrar_marcaje_mod,
)
from src.domain.marcaje import TIPO_ENTRADA, TIPO_SALIDA
from tests.integration.test_vistas_marcajes_c8 import _poblar_dev

_RE_CSRF = re.compile(r'name="csrf_token"\s+value="([^"]+)"')
_PASSWORD_DEV = "ClaveDev2026!"
_ACCION_REG_ENTR = 3
_ACCION_REG_EXIT = 4
_ACCION_CREATE_ACC = 5


class _RelojControlable:
    """Reloj UTC determinista compatible con datetime.now(tz)."""

    def __init__(self, inicial: datetime) -> None:
        self.ahora = inicial.astimezone(timezone.utc)

    def avanzar(self, delta: timedelta) -> None:
        self.ahora = self.ahora + delta


def _fijar_reloj_c11(
    monkeypatch: pytest.MonkeyPatch,
    inicial: datetime,
) -> _RelojControlable:
    reloj = _RelojControlable(inicial)

    class _DatetimeFijo(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            if tz is None:
                return reloj.ahora.replace(tzinfo=None)
            return reloj.ahora.astimezone(tz)

    monkeypatch.setattr(modulo_rutas, "datetime", _DatetimeFijo)
    monkeypatch.setattr(modulo_rutas_equipo, "datetime", _DatetimeFijo)
    monkeypatch.setattr(
        registrar_marcaje_mod,
        "obtener_instante_utc",
        lambda _reloj: reloj.ahora,
    )
    return reloj


def _extraer_csrf(html: str) -> str:
    match = _RE_CSRF.search(html)
    assert match is not None, "No se encontró csrf_token en la respuesta HTML."
    return match.group(1)


def _hacer_login(
    client: FlaskClient,
    usuario: str,
    password: str = _PASSWORD_DEV,
) -> Any:
    html_login = client.get("/login").get_data(as_text=True)
    csrf = _extraer_csrf(html_login)
    return client.post(
        "/login",
        data={
            "csrf_token": csrf,
            "usr_name": usuario,
            "password": password,
        },
        follow_redirects=False,
    )


def _hacer_logout(client: FlaskClient) -> Any:
    html = client.get("/").get_data(as_text=True)
    csrf = _extraer_csrf(html)
    return client.post(
        "/logout",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )


def test_anonimo_csrf_y_metodos_solo_post(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Rutas protegidas redirigen a /login; POST sin CSRF da 403; GET en POST da 405."""
    _poblar_dev(app, _PASSWORD_DEV)

    for ruta_get in (
        "/equipo",
        "/equipo/E003/asistencias",
        "/equipo/E004/cuenta/nueva",
        "/dashboard",
        "/equipo/dashboard",
    ):
        resp = client.get(ruta_get, follow_redirects=False)
        assert resp.status_code == 302
        assert "/login" in resp.headers["Location"]

    # CSRF validado incluso sin sesión activa.
    for ruta_post in (
        "/equipo/E003/marcajes",
        "/equipo/E004/cuenta",
    ):
        resp_csrf = client.post(ruta_post, data={}, follow_redirects=False)
        assert resp_csrf.status_code == 403

    assert _hacer_login(client, "carlos.rivera").status_code == 302

    assert client.get("/equipo/E003/marcajes").status_code == 405
    assert client.get("/equipo/E004/cuenta").status_code == 405

    resp_bad_csrf_m = client.post(
        "/equipo/E003/marcajes",
        data={"csrf_token": "token-invalido"},
        follow_redirects=False,
    )
    assert resp_bad_csrf_m.status_code == 403

    resp_bad_csrf_c = client.post(
        "/equipo/E004/cuenta",
        data={
            "csrf_token": "token-invalido",
            "usr_name": "diego.torres",
            "password": "ClaveSegura2026!",
            "password_confirm": "ClaveSegura2026!",
        },
        follow_redirects=False,
    )
    assert resp_bad_csrf_c.status_code == 403

    with app.app_context():
        assert db.session.query(MarcajeModel).count() == 0
        assert (
            db.session.query(UsuarioModel)
            .filter_by(usr_empnum="E004")
            .count()
            == 0
        )


def test_rbac_empleado_y_aislamiento_jerarquico_supervisores(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Empleado regular no accede a rutas de equipo; supervisor solo ve reportes directos."""
    _poblar_dev(app, _PASSWORD_DEV)

    assert _hacer_login(client, "ana.lopez").status_code == 302
    html_home_emp = client.get("/").get_data(as_text=True)
    assert "Mi dashboard" in html_home_emp
    assert "Asistencia empleados" not in html_home_emp
    assert "Dashboard empleados" not in html_home_emp

    assert client.get("/dashboard").status_code == 200
    for ruta_sup in (
        "/equipo",
        "/equipo/E003/asistencias",
        "/equipo/E004/cuenta/nueva",
        "/equipo/dashboard",
    ):
        assert client.get(ruta_sup).status_code == 403

    assert _hacer_logout(client).status_code == 302

    # E001 (Laura Mendoza) supervisa directamente a E002 y E005, NO a E003 ni E004.
    assert _hacer_login(client, "laura.mendoza").status_code == 302
    html_home_sup = client.get("/").get_data(as_text=True)
    assert "Asistencia empleados" in html_home_sup
    assert "Dashboard empleados" in html_home_sup
    assert "Solicitudes del equipo" in html_home_sup

    html_equipo_e001 = client.get("/equipo").get_data(as_text=True)
    assert "E002" in html_equipo_e001
    assert "E005" in html_equipo_e001
    assert "E003" not in html_equipo_e001
    assert "E004" not in html_equipo_e001

    csrf_e001 = _extraer_csrf(html_equipo_e001)

    # Indirecto (E003 bajo E002) -> 403.
    assert client.get("/equipo/E003/asistencias").status_code == 403
    assert client.get("/equipo/E003/cuenta/nueva").status_code == 403
    assert client.get("/equipo/dashboard?emp_num=E003").status_code == 403
    assert (
        client.post(
            "/equipo/E003/marcajes",
            data={"csrf_token": csrf_e001},
            follow_redirects=False,
        ).status_code
        == 403
    )

    # Autogestión (E001 sobre E001) -> 403.
    assert client.get("/equipo/E001/asistencias").status_code == 403
    assert client.get("/equipo/dashboard?emp_num=E001").status_code == 403
    assert (
        client.post(
            "/equipo/E001/marcajes",
            data={"csrf_token": csrf_e001},
            follow_redirects=False,
        ).status_code
        == 403
    )

    # Inexistente -> 404.
    assert client.get("/equipo/E999/asistencias").status_code == 404
    assert client.get("/equipo/dashboard?emp_num=E999").status_code == 404


def test_marcaje_por_supervisor_antirrebote_inactivo_y_auditoria(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Supervisor registra entrada/salida sobre reporte directo con antirrebote y Factos."""
    _poblar_dev(app, _PASSWORD_DEV)
    reloj = _fijar_reloj_c11(
        monkeypatch,
        datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc),  # Lun 09:00 CDMX
    )

    # E002 registra entrada y salida para E003.
    assert _hacer_login(client, "carlos.rivera").status_code == 302
    html_equipo = client.get("/equipo").get_data(as_text=True)
    assert "E003" in html_equipo
    assert "Con cuenta" in html_equipo
    assert "E004" in html_equipo
    assert "Sin cuenta" in html_equipo
    assert "/equipo/E004/cuenta/nueva" in html_equipo

    csrf = _extraer_csrf(html_equipo)
    resp_ent = client.post(
        "/equipo/E003/marcajes",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp_ent.status_code == 302
    assert resp_ent.headers["Location"].endswith("/equipo")

    # Antirrebote < 60 s cambiando de tipo: no inserta salida.
    reloj.avanzar(timedelta(seconds=15))
    resp_rebote = client.post(
        "/equipo/E003/marcajes",
        data={"csrf_token": csrf},
        follow_redirects=True,
    )
    assert resp_rebote.status_code == 200
    assert "segundos" in resp_rebote.get_data(as_text=True).lower()

    # Tras >= 60 s registra salida.
    reloj.avanzar(timedelta(seconds=60))
    resp_sal = client.post(
        "/equipo/E003/marcajes",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp_sal.status_code == 302

    # Tercer intento en COMPLETO bloqueado.
    reloj.avanzar(timedelta(minutes=5))
    client.post(
        "/equipo/E003/marcajes",
        data={"csrf_token": csrf},
        follow_redirects=True,
    )

    with app.app_context():
        marcajes = (
            db.session.query(MarcajeModel)
            .filter_by(m_emp="E003")
            .order_by(MarcajeModel.m_id.asc())
            .all()
        )
        assert len(marcajes) == 2
        assert marcajes[0].m_type == TIPO_ENTRADA
        assert marcajes[0].m_by == "E002"
        assert marcajes[1].m_type == TIPO_SALIDA
        assert marcajes[1].m_by == "E002"

        factos = (
            db.session.query(FactoModel)
            .filter(FactoModel.f_action.in_([_ACCION_REG_ENTR, _ACCION_REG_EXIT]))
            .order_by(FactoModel.f_id.asc())
            .all()
        )
        assert len(factos) == 2
        assert (factos[0].f_action, factos[0].f_by, factos[0].f_affected) == (
            _ACCION_REG_ENTR,
            "E002",
            "E003",
        )
        assert (factos[1].f_action, factos[1].f_by, factos[1].f_affected) == (
            _ACCION_REG_EXIT,
            "E002",
            "E003",
        )

    assert _hacer_logout(client).status_code == 302

    # E001 no puede registrar marcaje para reporte inactivo E005.
    assert _hacer_login(client, "laura.mendoza").status_code == 302
    html_e001 = client.get("/equipo").get_data(as_text=True)
    assert "Sin registro (inactivo)" in html_e001
    csrf_e001 = _extraer_csrf(html_e001)

    client.post(
        "/equipo/E005/marcajes",
        data={"csrf_token": csrf_e001},
        follow_redirects=False,
    )
    with app.app_context():
        assert (
            db.session.query(MarcajeModel)
            .filter_by(m_emp="E005")
            .count()
            == 0
        )


def test_equipo_asistencias_proyeccion_cruce_utc_y_filtros(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Historial individual proyecta cruces CDMX/UTC y solicitudes aprobadas sin mutar Marcajes."""
    _poblar_dev(app, _PASSWORD_DEV)
    _fijar_reloj_c11(
        monkeypatch,
        datetime(2026, 12, 21, 18, 0, 0, tzinfo=timezone.utc),
    )

    with app.app_context():
        db.session.add_all(
            [
                # 2026-12-16 04:30 UTC == 2026-12-15 22:30 CDMX.
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_ENTRADA,
                    m_time=datetime(2026, 12, 16, 4, 30, 0, tzinfo=timezone.utc),
                ),
                # Olvido de entrada aprobado para 2026-12-17 09:00 CDMX (15:00 UTC).
                SolicitudMarcajeModel(
                    sol_event_id=None,
                    sol_requester_id="E003",
                    sol_approver_id="E002",
                    sol_status="approved",
                    sol_description="Olvido autorizado por supervisor",
                    sol_prevtime=None,
                    sol_newtime=datetime(2026, 12, 17, 15, 0, 0, tzinfo=timezone.utc),
                    sol_fecha_local=date(2026, 12, 17),
                    sol_eventtype=TIPO_ENTRADA,
                    sol_created_at=datetime(2026, 12, 17, 17, 0, 0, tzinfo=timezone.utc),
                    sol_decided_at=datetime(2026, 12, 17, 18, 0, 0, tzinfo=timezone.utc),
                ),
            ]
        )
        db.session.commit()

    assert _hacer_login(client, "carlos.rivera").status_code == 302

    resp_q1 = client.get("/equipo/E003/asistencias?anio=2026&mes=12&quincena=1")
    assert resp_q1.status_code == 200
    html_q1 = resp_q1.get_data(as_text=True)
    assert "2026-12-15" in html_q1
    assert "22:30:00" in html_q1

    resp_q2 = client.get("/equipo/E003/asistencias?anio=2026&mes=12&quincena=2")
    assert resp_q2.status_code == 200
    html_q2 = resp_q2.get_data(as_text=True)
    assert "2026-12-17" in html_q2
    assert "09:00:00" in html_q2
    assert "Olvido aprobado" in html_q2

    # Filtros inválidos no producen 500.
    resp_inv = client.get("/equipo/E003/asistencias?anio=abc&mes=99&quincena=9")
    assert resp_inv.status_code == 200


def test_crear_cuenta_exitoso_hash_auditoria_y_validaciones(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Create_acc crea cuenta hasheada, audita f_action=5 sin filtrar pwd y rechaza inválidos."""
    _poblar_dev(app, _PASSWORD_DEV)

    # Empleado inactivo adicional bajo E002 para validar bloqueo server-side.
    with app.app_context():
        db.session.add(
            EmpleadoRegistroModel(
                emp_num="E006",
                emp_reg="MX",
                emp_fname="Luis",
                emp_lname="Mora",
                emp_pos="Analista",
                is_active=False,
                boss_id="E002",
            )
        )
        db.session.commit()

    assert _hacer_login(client, "carlos.rivera").status_code == 302

    html_form = client.get("/equipo/E004/cuenta/nueva").get_data(as_text=True)
    csrf = _extraer_csrf(html_form)

    # Contraseña inválida / sin dígitos -> 400.
    resp_debil = client.post(
        "/equipo/E004/cuenta",
        data={
            "csrf_token": csrf,
            "usr_name": "diego.torres",
            "password": "solo_letras_sin_numero",
            "password_confirm": "solo_letras_sin_numero",
        },
        follow_redirects=False,
    )
    assert resp_debil.status_code == 400

    # Escape XSS ante error de validación.
    resp_xss = client.post(
        "/equipo/E004/cuenta",
        data={
            "csrf_token": csrf,
            "usr_name": "<script>alert(1)</script>",
            "password": "ClaveSegura2026!",
            "password_confirm": "OtraDistinta2026!",
        },
        follow_redirects=False,
    )
    assert resp_xss.status_code == 400
    assert "<script>alert(1)</script>" not in resp_xss.get_data(as_text=True)

    # Usuario duplicado -> error seguro sin fuga SQL.
    resp_dup = client.post(
        "/equipo/E004/cuenta",
        data={
            "csrf_token": csrf,
            "usr_name": "ana.lopez",
            "password": "ClaveSegura2026!",
            "password_confirm": "ClaveSegura2026!",
        },
        follow_redirects=False,
    )
    assert resp_dup.status_code in (400, 409)
    body_dup = resp_dup.get_data(as_text=True).lower()
    assert "sqlite" not in body_dup
    assert "integrityerror" not in body_dup
    assert "unique constraint" not in body_dup

    # Bloqueo sobre empleado que ya tiene cuenta (E003) e inactivo (E006).
    resp_ya_tiene = client.post(
        "/equipo/E003/cuenta",
        data={
            "csrf_token": csrf,
            "usr_name": "ana.duplicada",
            "password": "ClaveSegura2026!",
            "password_confirm": "ClaveSegura2026!",
        },
        follow_redirects=False,
    )
    assert resp_ya_tiene.status_code in (302, 400, 409)

    resp_inactivo = client.post(
        "/equipo/E006/cuenta",
        data={
            "csrf_token": csrf,
            "usr_name": "luis.mora",
            "password": "ClaveSegura2026!",
            "password_confirm": "ClaveSegura2026!",
        },
        follow_redirects=False,
    )
    assert resp_inactivo.status_code in (302, 400, 403, 409)

    # Alta válida para E004.
    password_nueva = "ClaveSegura2026!"
    resp_ok = client.post(
        "/equipo/E004/cuenta",
        data={
            "csrf_token": csrf,
            "usr_name": "diego.torres",
            "password": password_nueva,
            "password_confirm": password_nueva,
        },
        follow_redirects=False,
    )
    assert resp_ok.status_code == 302
    assert resp_ok.headers["Location"].endswith("/equipo")

    html_equipo_despues = client.get("/equipo").get_data(as_text=True)
    assert "diego.torres" in html_equipo_despues
    assert "/equipo/E004/cuenta/nueva" not in html_equipo_despues

    with app.app_context():
        usr_diego = (
            db.session.query(UsuarioModel)
            .filter_by(usr_empnum="E004")
            .one()
        )
        assert usr_diego.usr_name == "diego.torres"
        assert usr_diego.usr_pwd != password_nueva
        assert (
            db.session.query(UsuarioModel)
            .filter_by(usr_empnum="E006")
            .count()
            == 0
        )

        facto_alta = (
            db.session.query(FactoModel)
            .filter_by(f_action=_ACCION_CREATE_ACC, f_affected="E004")
            .one()
        )
        assert facto_alta.f_by == "E002"
        assert password_nueva not in (facto_alta.f_detail or "")

    assert _hacer_logout(client).status_code == 302

    # La cuenta recién creada inicia sesión correctamente.
    resp_login_diego = _hacer_login(client, "diego.torres", password_nueva)
    assert resp_login_diego.status_code == 302
    html_home_diego = client.get("/").get_data(as_text=True)
    assert "E004" in html_home_diego


def test_dashboard_propio_equipo_enlace_asistencias_y_baja_en_caliente(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valida dashboard propio/equipo, enlace en /asistencias, tolerancia y baja en caliente."""
    _poblar_dev(app, _PASSWORD_DEV)
    _fijar_reloj_c11(
        monkeypatch,
        datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc),  # Lun 21 dic 09:00 CDMX
    )

    with app.app_context():
        db.session.add_all(
            [
                # E003 Lun 14 dic (Q1): 09:15:00 exacto -> PUNTUAL.
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_ENTRADA,
                    m_time=datetime(2026, 12, 14, 15, 15, 0, tzinfo=timezone.utc),
                ),
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_SALIDA,
                    m_time=datetime(2026, 12, 15, 0, 0, 0, tzinfo=timezone.utc),
                ),
                # E003 Mar 15 dic (Q1): 09:16:00 -> RETARDO.
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_ENTRADA,
                    m_time=datetime(2026, 12, 15, 15, 16, 0, tzinfo=timezone.utc),
                ),
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_SALIDA,
                    m_time=datetime(2026, 12, 16, 0, 0, 0, tzinfo=timezone.utc),
                ),
                # E003 Jue 17 dic (Q2): olvido aprobado entrada -> 09:00 CDMX.
                SolicitudMarcajeModel(
                    sol_event_id=None,
                    sol_requester_id="E003",
                    sol_approver_id="E002",
                    sol_status="approved",
                    sol_description="Olvido aprobado para dashboard",
                    sol_prevtime=None,
                    sol_newtime=datetime(2026, 12, 17, 15, 0, 0, tzinfo=timezone.utc),
                    sol_fecha_local=date(2026, 12, 17),
                    sol_eventtype=TIPO_ENTRADA,
                    sol_created_at=datetime(2026, 12, 17, 17, 0, 0, tzinfo=timezone.utc),
                    sol_decided_at=datetime(2026, 12, 17, 18, 0, 0, tzinfo=timezone.utc),
                ),
                # Marcaje de E001 que NO debe filtrarse a E003 ni al agregado de E002.
                MarcajeModel(
                    m_emp="E001",
                    m_by="E001",
                    m_type=TIPO_ENTRADA,
                    m_time=datetime(2026, 12, 14, 14, 0, 0, tzinfo=timezone.utc),
                ),
            ]
        )
        db.session.commit()

    # Empleado E003: enlace desde /asistencias sin BuildError y dashboard propio.
    assert _hacer_login(client, "ana.lopez").status_code == 302
    html_asist = client.get("/asistencias").get_data(as_text=True)
    assert 'href="/dashboard"' in html_asist

    resp_dash_emp = client.get("/dashboard?anio=2026&mes=12")
    assert resp_dash_emp.status_code == 200
    html_dash_emp = resp_dash_emp.get_data(as_text=True)
    assert "Mi dashboard" in html_dash_emp
    assert "1.ª quincena" in html_dash_emp
    assert "2.ª quincena" in html_dash_emp
    assert "Corte quincenal" in html_dash_emp
    assert "2026-12-14" in html_dash_emp
    assert "2026-12-17" in html_dash_emp

    # Parámetros inválidos no provocan 500.
    resp_dash_inv = client.get(
        "/dashboard?anio=abc&mes=99&quincena=9&tipo_marcaje=DESCONOCIDO"
    )
    assert resp_dash_inv.status_code == 200

    # Baja en caliente expulsa la sesión en /dashboard.
    with app.app_context():
        emp_e003 = (
            db.session.query(EmpleadoRegistroModel)
            .filter_by(emp_num="E003")
            .one()
        )
        emp_e003.is_active = False
        db.session.commit()

    resp_expulsion = client.get("/dashboard", follow_redirects=False)
    assert resp_expulsion.status_code == 302
    assert "/login" in resp_expulsion.headers["Location"]

    # Reactivar E003 y verificar dashboard de equipo bajo E002.
    with app.app_context():
        emp_e003 = (
            db.session.query(EmpleadoRegistroModel)
            .filter_by(emp_num="E003")
            .one()
        )
        emp_e003.is_active = True
        db.session.commit()

    assert _hacer_login(client, "carlos.rivera").status_code == 302
    resp_dash_eq = client.get("/equipo/dashboard?anio=2026&mes=12")
    assert resp_dash_eq.status_code == 200
    html_dash_eq = resp_dash_eq.get_data(as_text=True)
    assert "Dashboard empleados" in html_dash_eq
    assert "E003" in html_dash_eq
    assert "E004" in html_dash_eq
    assert "E001" not in html_dash_eq
    assert "E005" not in html_dash_eq

    assert client.get("/equipo/dashboard?emp_num=E003&anio=2026&mes=12").status_code == 200
    assert client.get("/equipo/dashboard?emp_num=E001").status_code == 403
    assert client.get("/equipo/dashboard?emp_num=E002").status_code == 403
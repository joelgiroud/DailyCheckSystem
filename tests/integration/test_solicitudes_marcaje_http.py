"""
Pruebas de integración HTTP para el flujo de solicitudes de corrección y
olvido de marcaje (Commit C10), alineadas al contrato real de rutas.py.
"""

from datetime import datetime, timezone
import re

from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy import select

from src.adapters.outbound.persistence.auditoria_models import FactoModel
from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,
)
from src.adapters.outbound.persistence.marcajes_models import MarcajeModel
from src.adapters.outbound.persistence.seed import seed_desarrollo
from src.adapters.outbound.persistence.solicitudes_models import (
    SolicitudMarcajeModel,
)

_PASSWORD_DEV = "CheckDev2026!"
_RE_CSRF = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


def _poblar_dev(app: Flask) -> None:
    with app.app_context():
        seed_desarrollo(_PASSWORD_DEV)


def _extraer_csrf(html: str) -> str:
    match = _RE_CSRF.search(html)
    assert match is not None, "No se encontró csrf_token en la respuesta HTML."
    return match.group(1)


def _hacer_login(
    client: FlaskClient,
    usr_name: str,
    password: str = _PASSWORD_DEV,
) -> None:
    csrf = _extraer_csrf(client.get("/login").get_data(as_text=True))
    resp = client.post(
        "/login",
        data={
            "csrf_token": csrf,
            "usr_name": usr_name,
            "password": password,
        },
        follow_redirects=False,
    )
    assert resp.status_code == 302


def _hacer_logout(client: FlaskClient) -> None:
    csrf = _extraer_csrf(client.get("/").get_data(as_text=True))
    resp = client.post(
        "/logout",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp.status_code == 302


def _crear_marcaje(
    app: Flask,
    *,
    emp_num: str,
    m_type: str,
    m_time_utc: datetime,
) -> int:
    with app.app_context():
        m = MarcajeModel(
            m_emp=emp_num,
            m_by=emp_num,
            m_type=m_type,
            m_time=m_time_utc,
        )
        db.session.add(m)
        db.session.commit()
        return m.m_id


def test_correccion_y_olvido_validos_con_prg_y_facto_8(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Crea corrección y olvido válidos con PRG 302 y auditoría acción 8."""
    _poblar_dev(app)
    event_id = _crear_marcaje(
        app,
        emp_num="E003",
        m_type="entrada",
        m_time_utc=datetime(2026, 12, 10, 15, 30, tzinfo=timezone.utc),
    )

    _hacer_login(client, "ana.lopez")

    html_form_corr = client.get(
        f"/solicitudes/nueva?event_id={event_id}"
    ).get_data(as_text=True)
    csrf_corr = _extraer_csrf(html_form_corr)
    resp_corr = client.post(
        "/solicitudes",
        data={
            "csrf_token": csrf_corr,
            "sol_event_id": str(event_id),
            "fecha_local": "2026-12-10",
            "hora_local": "09:00:00",
            "sol_description": "Llegué puntual pero falló la terminal.",
        },
        follow_redirects=False,
    )
    assert resp_corr.status_code == 302
    assert resp_corr.headers["Location"].endswith("/solicitudes")

    html_form_olvido = client.get(
        "/solicitudes/nueva?fecha=2026-12-11&tipo=entrada"
    ).get_data(as_text=True)
    csrf_olvido = _extraer_csrf(html_form_olvido)
    resp_olvido = client.post(
        "/solicitudes",
        data={
            "csrf_token": csrf_olvido,
            "sol_eventtype": "entrada",
            "fecha_local": "2026-12-11",
            "hora_local": "09:05:00",
            "sol_description": "Olvidé registrar mi entrada.",
        },
        follow_redirects=False,
    )
    assert resp_olvido.status_code == 302

    with app.app_context():
        solicitudes = db.session.execute(
            select(SolicitudMarcajeModel).order_by(SolicitudMarcajeModel.sol_ID)
        ).scalars().all()
        assert len(solicitudes) == 2
        assert solicitudes[0].sol_event_id == event_id
        assert solicitudes[1].sol_event_id is None

        factos_8 = db.session.execute(
            select(FactoModel).where(FactoModel.f_action == 8)
        ).scalars().all()
        assert len(factos_8) == 2


def test_aprobar_proyecta_sin_mutar_marcajes_y_rechazar_bloquea_reintento(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Aprobar audita acción 6 sin mutar Marcajes; rechazar (7) bloquea reintento."""
    _poblar_dev(app)
    hora_orig_utc = datetime(2026, 12, 10, 15, 30, tzinfo=timezone.utc)
    event_id_corr = _crear_marcaje(
        app,
        emp_num="E003",
        m_type="entrada",
        m_time_utc=hora_orig_utc,
    )
    event_id_ref = _crear_marcaje(
        app,
        emp_num="E003",
        m_type="salida",
        m_time_utc=datetime(2026, 12, 10, 23, 59, tzinfo=timezone.utc),
    )

    _hacer_login(client, "ana.lopez")
    csrf = _extraer_csrf(client.get("/solicitudes").get_data(as_text=True))
    client.post(
        "/solicitudes",
        data={
            "csrf_token": csrf,
            "sol_event_id": str(event_id_corr),
            "fecha_local": "2026-12-10",
            "hora_local": "09:00:00",
            "sol_description": "<script>alert(1)</script> Corrección",
        },
    )
    client.post(
        "/solicitudes",
        data={
            "csrf_token": csrf,
            "sol_event_id": str(event_id_ref),
            "fecha_local": "2026-12-10",
            "hora_local": "18:00:00",
            "sol_description": "Intento de ajuste salida",
        },
    )
    _hacer_logout(client)

    with app.app_context():
        sols = db.session.execute(
            select(SolicitudMarcajeModel).order_by(SolicitudMarcajeModel.sol_ID)
        ).scalars().all()
        sol_aprobar_id, sol_rechazar_id = sols[0].sol_ID, sols[1].sol_ID

    _hacer_login(client, "carlos.rivera")
    html_cola = client.get("/solicitudes").get_data(as_text=True)
    # Autoescape XSS en sol_description.
    assert "<script>alert(1)</script>" not in html_cola
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_cola

    csrf_sup = _extraer_csrf(html_cola)
    resp_ok = client.post(
        f"/solicitudes/{sol_aprobar_id}/aprobar",
        data={"csrf_token": csrf_sup},
        follow_redirects=False,
    )
    assert resp_ok.status_code == 302
    assert resp_ok.headers["Location"].endswith("/solicitudes#cola-equipo")

    resp_ref = client.post(
        f"/solicitudes/{sol_rechazar_id}/rechazar",
        data={"csrf_token": csrf_sup},
        follow_redirects=False,
    )
    assert resp_ref.status_code == 302
    _hacer_logout(client)

    with app.app_context():
        marcaje_orig = db.session.get(MarcajeModel, event_id_corr)
        assert marcaje_orig is not None
        assert marcaje_orig.m_time == hora_orig_utc
        assert len(
            db.session.execute(
                select(FactoModel).where(FactoModel.f_action == 6)
            ).scalars().all()
        ) == 1
        assert len(
            db.session.execute(
                select(FactoModel).where(FactoModel.f_action == 7)
            ).scalars().all()
        ) == 1

    # No-reintento tras refused -> 409.
    _hacer_login(client, "ana.lopez")
    csrf_ana = _extraer_csrf(client.get("/solicitudes").get_data(as_text=True))
    resp_dup = client.post(
        "/solicitudes",
        data={
            "csrf_token": csrf_ana,
            "sol_event_id": str(event_id_ref),
            "fecha_local": "2026-12-10",
            "hora_local": "17:30:00",
            "sol_description": "Reintento prohibido tras rechazo",
        },
    )
    assert resp_dup.status_code == 409

    # La corrección aprobada se proyecta en /asistencias sin mutar Marcajes.
    html_asist = client.get(
        "/asistencias?anio=2026&mes=12"
    ).get_data(as_text=True)
    assert "2026-12-10" in html_asist
    assert "09:00:00" in html_asist


def test_rbac_raiz_idor_csrf_405_y_borde_hasta_menor_2000(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Valida bloqueo a raíz E001, IDOR, CSRF 403, GET 405 y hasta < 2000."""
    _poblar_dev(app)
    event_id = _crear_marcaje(
        app,
        emp_num="E003",
        m_type="entrada",
        m_time_utc=datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc),
    )

    _hacer_login(client, "ana.lopez")
    csrf_ana = _extraer_csrf(client.get("/solicitudes").get_data(as_text=True))
    # Borde ?hasta= < 2000-01-01 sin desde -> 200 sin 500.
    resp_borde = client.get("/solicitudes?hasta=1999-12-31")
    assert resp_borde.status_code == 200

    # CSRF ausente -> 403.
    resp_csrf = client.post(
        "/solicitudes",
        data={
            "sol_event_id": str(event_id),
            "fecha_local": "2026-12-12",
            "hora_local": "09:15:00",
            "sol_description": "Sin CSRF",
        },
    )
    assert resp_csrf.status_code == 403

    resp_sol = client.post(
        "/solicitudes",
        data={
            "csrf_token": csrf_ana,
            "sol_event_id": str(event_id),
            "fecha_local": "2026-12-12",
            "hora_local": "09:15:00",
            "sol_description": "Solicitud válida de Ana",
        },
        follow_redirects=False,
    )
    assert resp_sol.status_code == 302, (
        resp_sol.status_code,
        resp_sol.get_data(as_text=True),
    )
    _hacer_logout(client)

    with app.app_context():
        sol_id = db.session.execute(
            select(SolicitudMarcajeModel.sol_ID)
        ).scalar_one()

    # E001 (raíz) no puede aprobar solicitud indirecta de E003 -> 403.
    _hacer_login(client, "laura.mendoza")
    csrf_laura = _extraer_csrf(
        client.get("/solicitudes").get_data(as_text=True)
    )
    assert (
        client.get(f"/solicitudes/{sol_id}/aprobar").status_code == 405
    )
    assert (
        client.post(
            f"/solicitudes/{sol_id}/aprobar",
            data={"csrf_token": csrf_laura},
        ).status_code
        == 403
    )
    # Bloqueo de nueva solicitud para raíz sin supervisor (boss_id=None).
    resp_raiz = client.post(
        "/solicitudes",
        data={
            "csrf_token": csrf_laura,
            "sol_eventtype": "entrada",
            "fecha_local": "2026-12-12",
            "hora_local": "09:00:00",
            "sol_description": "Raíz sin supervisor",
        },
    )
    assert resp_raiz.status_code == 400
    _hacer_logout(client)

# Baja en caliente cierra la sesión y redirige a /login.
    _hacer_login(client, "ana.lopez")
    with app.app_context():
        e003 = db.session.execute(
            select(EmpleadoRegistroModel).where(
                EmpleadoRegistroModel.emp_num == "E003"
            )
        ).scalar_one()
        e003.is_active = False
        db.session.commit()
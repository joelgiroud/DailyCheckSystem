"""
Pruebas de integración HTTP de las vistas Inicio y Asistencias (Commit C8).

Cubre:
- redirección de anónimos, CSRF en POST /marcajes y GET /marcajes -> 405;
- enlace Asistencias en sidebar para empleado regular y supervisor;
- flujo completo entrada -> antirrebote <60 s (cambio de tipo) -> salida -> COMPLETO;
- estado INCONSISTENTE bloqueando nuevos marcajes desde Inicio;
- manejo seguro de SecuenciaMarcajeInvalidaError, AccionNoDisponibleError,
  AuditoriaMarcajeIncompletaError y ErrorPersistencia;
- empleado dado de baja en caliente expulsado en /, /marcajes y /asistencias;
- proyección de Asistencias (cruce CDMX/UTC, tolerancia 09:15 vs 09:16,
  aislamiento frente a terceros, mes/quincena, bisiesto y filtros inválidos).
"""

from datetime import date, datetime, timedelta, timezone
import re
from urllib.parse import urlsplit

from flask import Flask
from flask.testing import FlaskClient
import pytest

from src.adapters.inbound.web import rutas as rutas_mod
from src.adapters.outbound.persistence.auditoria_models import (
    AccionModel,
    FactoModel,
)
from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,
)
from src.adapters.outbound.persistence.marcajes_models import MarcajeModel
from src.adapters.outbound.persistence.repositorio_auditoria_sqlalchemy import (
    RepositorioFactosSQLAlchemy,
)
from src.adapters.outbound.persistence.repositorio_marcajes_sqlalchemy import (
    RepositorioMarcajesSQLAlchemy,
)
from src.adapters.outbound.persistence.seed import seed_desarrollo
from src.application.exceptions import (
    ErrorPersistencia,
    SecuenciaMarcajeInvalidaError,
)
from src.application.use_cases import registrar_marcaje as registrar_marcaje_mod
from src.application.use_cases.registrar_marcaje import RegistrarMarcaje
from src.domain.acciones import AccionId
from src.domain.marcaje import TIPO_ENTRADA, TIPO_SALIDA

_PASSWORD_DEV = "ClaveDev2026!"
_RE_CSRF = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


def _extraer_csrf(html: str) -> str:
    """Extrae el primer token CSRF presente en el formulario HTML."""
    coincidencia = _RE_CSRF.search(html)
    assert coincidencia is not None, "No se encontró csrf_token en el HTML."
    return coincidencia.group(1)


def _poblar_dev(app: Flask, password: str = _PASSWORD_DEV) -> None:
    """Carga el catálogo/jerarquía de desarrollo en la base en memoria."""
    with app.app_context():
        seed_desarrollo(password)


def _hacer_login(
    client: FlaskClient,
    usr_name: str,
    password: str = _PASSWORD_DEV,
):
    """Inicia sesión por HTTP obteniendo un token CSRF real desde /login."""
    resp_get = client.get("/login")
    assert resp_get.status_code == 200
    token = _extraer_csrf(resp_get.get_data(as_text=True))
    return client.post(
        "/login",
        data={
            "usr_name": usr_name,
            "password": password,
            "csrf_token": token,
        },
        follow_redirects=False,
    )


def _obtener_marcajes(app: Flask) -> list[MarcajeModel]:
    """Devuelve todos los marcajes ordenados por m_id ASC."""
    with app.app_context():
        return (
            db.session.execute(
                db.select(MarcajeModel).order_by(MarcajeModel.m_id.asc())
            )
            .scalars()
            .all()
        )


def _obtener_factos(app: Flask) -> list[FactoModel]:
    """Devuelve todos los factos ordenados por f_id ASC."""
    with app.app_context():
        return (
            db.session.execute(
                db.select(FactoModel).order_by(FactoModel.f_id.asc())
            )
            .scalars()
            .all()
        )


def _fijar_reloj(
    monkeypatch: pytest.MonkeyPatch,
    instante_inicial_utc: datetime,
) -> dict[str, datetime]:
    """Fija el instante UTC usado tanto por rutas.py como por RegistrarMarcaje."""
    estado = {"ahora": instante_inicial_utc.astimezone(timezone.utc)}

    class _DatetimeFijo(datetime):
        @classmethod
        def now(cls, tz=None):
            actual = estado["ahora"]
            return actual if tz is None else actual.astimezone(tz)

    monkeypatch.setattr(rutas_mod, "datetime", _DatetimeFijo)
    monkeypatch.setattr(
        registrar_marcaje_mod,
        "obtener_instante_utc",
        lambda _reloj: estado["ahora"],
    )
    return estado


def _extraer_fila_fecha(html: str, fecha_iso: str) -> str:
    """Devuelve el fragmento <tr>...</tr> correspondiente a la fecha indicada."""
    patron = re.compile(
        rf"<tr>\s*<td>{re.escape(fecha_iso)}</td>.*?</tr>",
        re.DOTALL,
    )
    coincidencia = patron.search(html)
    assert coincidencia is not None, f"No se encontró fila para {fecha_iso}."
    return coincidencia.group(0)


def test_anonimo_redirige_a_login_en_vistas_y_post_con_csrf(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Un visitante anónimo no accede a /, /asistencias ni POST /marcajes."""
    resp_inicio = client.get("/", follow_redirects=False)
    assert resp_inicio.status_code == 302
    assert urlsplit(resp_inicio.headers["Location"]).path == "/login"

    resp_asist = client.get(
        "/asistencias?anio=2026&mes=12",
        follow_redirects=False,
    )
    assert resp_asist.status_code == 302
    assert urlsplit(resp_asist.headers["Location"]).path == "/login"

    csrf = _extraer_csrf(client.get("/login").get_data(as_text=True))
    resp_post = client.post(
        "/marcajes",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp_post.status_code == 302
    assert urlsplit(resp_post.headers["Location"]).path == "/login"
    assert _obtener_marcajes(app) == []


def test_csrf_invalido_o_ausente_y_get_marcajes_405(
    app: Flask,
    client: FlaskClient,
) -> None:
    """POST /marcajes exige CSRF válido y GET /marcajes devuelve 405."""
    _poblar_dev(app)

    # Anónimo sin campo CSRF -> 403 antes de redirigir.
    resp_frio = client.post("/marcajes", data={}, follow_redirects=False)
    assert resp_frio.status_code == 403
    assert _obtener_marcajes(app) == []

    assert _hacer_login(client, "ana.lopez").status_code == 302
    html_inicio = client.get("/").get_data(as_text=True)
    csrf_valido = _extraer_csrf(html_inicio)
    csrf_alterado = csrf_valido[:-1] + ("A" if csrf_valido[-1] != "A" else "B")

    for payload in ({}, {"csrf_token": "   "}, {"csrf_token": csrf_alterado}):
        resp = client.post("/marcajes", data=payload, follow_redirects=False)
        assert resp.status_code == 403

    resp_get = client.get("/marcajes", follow_redirects=False)
    assert resp_get.status_code == 405
    assert _obtener_marcajes(app) == []


def test_sidebar_habilita_asistencias_para_empleado_y_supervisor(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Todo usuario autenticado ve Asistencias; RBAC sigue intacto."""
    _poblar_dev(app)

    assert _hacer_login(client, "ana.lopez").status_code == 302
    html_emp = client.get("/").get_data(as_text=True)
    assert 'href="/asistencias"' in html_emp
    assert "Asistencias (próximamente)" not in html_emp
    assert "Asistencia empleados" not in html_emp
    assert "Dashboard empleados" not in html_emp

    csrf_emp = _extraer_csrf(html_emp)
    assert client.post("/logout", data={"csrf_token": csrf_emp}).status_code == 302

    assert _hacer_login(client, "laura.mendoza").status_code == 302
    html_sup = client.get("/").get_data(as_text=True)
    assert 'href="/asistencias"' in html_sup
    assert "Asistencia empleados" in html_sup
    assert "Dashboard empleados" in html_sup


def test_flujo_inicio_entrada_antirrebote_salida_y_bloqueo_completo(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prueba PRG entrada -> antirrebote <60 s -> salida -> bloqueo COMPLETO."""
    _poblar_dev(app)
    reloj = _fijar_reloj(
        monkeypatch,
        datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc),  # 09:00 CDMX
    )

    assert _hacer_login(client, "ana.lopez").status_code == 302

    html_inicial = client.get("/").get_data(as_text=True)
    assert "Sin inicio" in html_inicial
    assert "Registrar asistencia" in html_inicial
    assert "Aún no hay marcajes registrados en la fecha local de hoy." in html_inicial
    csrf = _extraer_csrf(html_inicial)

    # 1) Entrada (SIN_INICIO -> EN_JORNADA).
    resp_entrada = client.post(
        "/marcajes",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp_entrada.status_code == 302
    assert urlsplit(resp_entrada.headers["Location"]).path == "/"

    html_en_jornada = client.get("/").get_data(as_text=True)
    assert "Asistencia registrada (entrada) a las 09:00:00." in html_en_jornada
    assert "En jornada" in html_en_jornada
    assert "Entrada — 09:00:00" in html_en_jornada
    assert "Registrar asistencia" in html_en_jornada

    marcajes = _obtener_marcajes(app)
    assert len(marcajes) == 1
    assert (marcajes[0].m_emp, marcajes[0].m_by, marcajes[0].m_type) == (
        "E003",
        "E003",
        TIPO_ENTRADA,
    )
    factos_marcaje = [
        f
        for f in _obtener_factos(app)
        if f.f_action in (AccionId.REG_ENTR, AccionId.REG_EXIT)
    ]
    assert [f.f_action for f in factos_marcaje] == [AccionId.REG_ENTR]

    # 2) Antirrebote <60 s intentando cambiar de tipo (entrada -> salida).
    reloj["ahora"] += timedelta(seconds=20)
    resp_rebote = client.post(
        "/marcajes",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp_rebote.status_code == 302
    assert urlsplit(resp_rebote.headers["Location"]).path == "/"

    html_rebote = client.get("/").get_data(as_text=True)
    assert "Ya se registró un marcaje recientemente; espera 40 segundos" in html_rebote
    assert len(_obtener_marcajes(app)) == 1
    assert len(
        [
            f
            for f in _obtener_factos(app)
            if f.f_action in (AccionId.REG_ENTR, AccionId.REG_EXIT)
        ]
    ) == 1

    # 3) Salida tras 60 s exactos (EN_JORNADA -> COMPLETO).
    reloj["ahora"] += timedelta(seconds=40)
    resp_salida = client.post(
        "/marcajes",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp_salida.status_code == 302
    assert urlsplit(resp_salida.headers["Location"]).path == "/"

    html_completo = client.get("/").get_data(as_text=True)
    assert "Asistencia registrada (salida) a las 09:01:00." in html_completo
    assert "Completo" in html_completo
    assert "Salida — 09:01:00" in html_completo
    assert "Registrar asistencia" not in html_completo
    assert "Tu jornada de hoy ya está completa" in html_completo

    marcajes = _obtener_marcajes(app)
    assert [m.m_type for m in marcajes] == [TIPO_ENTRADA, TIPO_SALIDA]
    factos_marcaje = [
        f
        for f in _obtener_factos(app)
        if f.f_action in (AccionId.REG_ENTR, AccionId.REG_EXIT)
    ]
    assert [f.f_action for f in factos_marcaje] == [
        AccionId.REG_ENTR,
        AccionId.REG_EXIT,
    ]

    # 4) Tercer POST en estado COMPLETO bloqueado sin insertar filas.
    reloj["ahora"] += timedelta(minutes=2)
    resp_extra = client.post(
        "/marcajes",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp_extra.status_code == 302
    assert urlsplit(resp_extra.headers["Location"]).path == "/"

    html_bloqueado = client.get("/").get_data(as_text=True)
    assert "Tu jornada de hoy ya está completa" in html_bloqueado
    assert len(_obtener_marcajes(app)) == 2


def test_inicio_estado_inconsistente_deshabilita_boton_y_bloquea_post(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Una salida sin entrada deja el día INCONSISTENTE y bloqueado."""
    _poblar_dev(app)
    _fijar_reloj(
        monkeypatch,
        datetime(2026, 12, 21, 16, 0, 0, tzinfo=timezone.utc),  # 10:00 CDMX
    )
    with app.app_context():
        db.session.add(
            MarcajeModel(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_SALIDA,
                m_time=datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc),
            )
        )
        db.session.commit()

    assert _hacer_login(client, "ana.lopez").status_code == 302
    html = client.get("/").get_data(as_text=True)
    html_normalizado = " ".join(html.split())
    assert "Inconsistente (requiere revisión)" in html_normalizado
    assert "Registrar asistencia" not in html_normalizado
    assert (
        "presenta una inconsistencia y requiere revisión"
        in html_normalizado
    )

    csrf = _extraer_csrf(html)
    resp = client.post(
        "/marcajes",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    html_post = " ".join(client.get("/").get_data(as_text=True).split())
    assert "inconsistencia y requiere revisión" in html_post
    assert len(_obtener_marcajes(app)) == 1


def test_post_marcajes_errores_seguros_secuencia_db_y_auditoria(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mapea errores de secuencia, persistencia y auditoría incompleta."""
    _poblar_dev(app)
    _fijar_reloj(
        monkeypatch,
        datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc),
    )

    assert _hacer_login(client, "ana.lopez").status_code == 302
    csrf = _extraer_csrf(client.get("/").get_data(as_text=True))

    # A) SecuenciaMarcajeInvalidaError (p. ej. carrera concurrente).
    def _fallar_secuencia(self, *, actor_emp_num: str, m_type: str, target_emp_num=None):
        raise SecuenciaMarcajeInvalidaError(
            "Ya existe una entrada registrada para este día.",
            emp_num=actor_emp_num,
            m_type=m_type,
            estado_actual="en_jornada",
            fecha_local=date(2026, 12, 21),
        )

    monkeypatch.setattr(RegistrarMarcaje, "ejecutar", _fallar_secuencia)
    resp_sec = client.post("/marcajes", data={"csrf_token": csrf})
    assert resp_sec.status_code == 302
    html_sec = client.get("/").get_data(as_text=True)
    assert "Ya existe una entrada registrada para este día." in html_sec
    assert _obtener_marcajes(app) == []
    monkeypatch.undo()

    # Re-aplicar reloj fijo tras undo().
    _fijar_reloj(
        monkeypatch,
        datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc),
    )

    # B) ErrorPersistencia en Marcajes sin filtrar detalle interno.
    def _fallar_marcaje(self, marcaje):
        raise ErrorPersistencia("SECRET_SQL_DETAIL_MARCAJE")

    monkeypatch.setattr(
        RepositorioMarcajesSQLAlchemy,
        "registrar",
        _fallar_marcaje,
    )
    resp_db = client.post("/marcajes", data={"csrf_token": csrf})
    assert resp_db.status_code == 302
    html_db = client.get("/").get_data(as_text=True)
    assert "Servicio temporalmente no disponible. Intenta nuevamente." in html_db
    assert "SECRET_SQL_DETAIL_MARCAJE" not in html_db
    assert _obtener_marcajes(app) == []
    monkeypatch.undo()

    _fijar_reloj(
        monkeypatch,
        datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc),
    )

    # C) Fallo en Factos tras persistir Marcajes -> AuditoriaMarcajeIncompletaError.
    def _fallar_facto(self, facto):
        raise ErrorPersistencia("SECRET_FACTO_ERROR")

    monkeypatch.setattr(
        RepositorioFactosSQLAlchemy,
        "registrar",
        _fallar_facto,
    )
    resp_aud = client.post("/marcajes", data={"csrf_token": csrf})
    assert resp_aud.status_code == 302
    html_aud = client.get("/").get_data(as_text=True)
    assert (
        "Tu marcaje quedó registrado, pero no fue posible completar el "
        "registro de auditoría." in html_aud
    )
    assert "SECRET_FACTO_ERROR" not in html_aud
    assert len(_obtener_marcajes(app)) == 1


def test_post_marcajes_accion_no_disponible_falla_seguro(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ausencia de REG_ENTR en Acciones responde con aviso seguro y 0 inserciones."""
    _poblar_dev(app)
    _fijar_reloj(
        monkeypatch,
        datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc),
    )

    assert _hacer_login(client, "ana.lopez").status_code == 302
    csrf = _extraer_csrf(client.get("/").get_data(as_text=True))

    with app.app_context():
        db.session.execute(
            db.delete(AccionModel).where(AccionModel.acc_ID == int(AccionId.REG_ENTR))
        )
        db.session.commit()

    resp = client.post("/marcajes", data={"csrf_token": csrf})
    assert resp.status_code == 302
    html = client.get("/").get_data(as_text=True)
    assert "Servicio temporalmente no disponible. Intenta nuevamente." in html
    assert _obtener_marcajes(app) == []


def test_empleado_dado_de_baja_en_caliente_es_expulsado_en_c8(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Revalidación en caliente bloquea /, /marcajes y /asistencias."""
    _poblar_dev(app)

    for accion_http in ("inicio", "marcajes", "asistencias"):
        assert _hacer_login(client, "ana.lopez").status_code == 302
        csrf = _extraer_csrf(client.get("/").get_data(as_text=True))

        with app.app_context():
            emp = db.session.execute(
                db.select(EmpleadoRegistroModel).where(
                    EmpleadoRegistroModel.emp_num == "E003"
                )
            ).scalar_one()
            emp.is_active = False
            db.session.commit()

        if accion_http == "inicio":
            resp = client.get("/", follow_redirects=False)
        elif accion_http == "asistencias":
            resp = client.get("/asistencias", follow_redirects=False)
        else:
            resp = client.post(
                "/marcajes",
                data={"csrf_token": csrf},
                follow_redirects=False,
            )

        assert resp.status_code == 302
        assert urlsplit(resp.headers["Location"]).path == "/login"
        html_login = client.get("/login").get_data(as_text=True)
        assert "Tu sesión fue cerrada porque la cuenta ya no está activa." in html_login

        # Reactivar para probar la siguiente ruta en el mismo test.
        with app.app_context():
            emp = db.session.execute(
                db.select(EmpleadoRegistroModel).where(
                    EmpleadoRegistroModel.emp_num == "E003"
                )
            ).scalar_one()
            emp.is_active = True
            db.session.commit()

    assert _obtener_marcajes(app) == []


def test_asistencias_cruce_cdmx_utc_tolerancia_aislamiento_y_filtros(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valida proyección CDMX/UTC, 09:15 vs 09:16, aislamiento y quincenas."""
    _poblar_dev(app)
    _fijar_reloj(
        monkeypatch,
        datetime(2026, 12, 21, 18, 0, 0, tzinfo=timezone.utc),  # Lun 21 dic 12:00 CDMX
    )

    with app.app_context():
        db.session.add_all(
            [
                # Cruce de día y de quincena: 2026-12-16 04:30 UTC == 2026-12-15 22:30 CDMX.
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_ENTRADA,
                    m_time=datetime(2026, 12, 16, 4, 30, 0, tzinfo=timezone.utc),
                ),
                # Jue 17 dic: 09:15:00 exacto -> PUNTUAL, salida 17:45:00 -> 08:30.
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_ENTRADA,
                    m_time=datetime(2026, 12, 17, 15, 15, 0, tzinfo=timezone.utc),
                ),
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_SALIDA,
                    m_time=datetime(2026, 12, 17, 23, 45, 0, tzinfo=timezone.utc),
                ),
                # Vie 18 dic: 09:16:00 -> RETARDO, salida 17:16:00 -> 08:00.
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_ENTRADA,
                    m_time=datetime(2026, 12, 18, 15, 16, 0, tzinfo=timezone.utc),
                ),
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_SALIDA,
                    m_time=datetime(2026, 12, 18, 23, 16, 0, tzinfo=timezone.utc),
                ),
                # Marcajes de tercero (E001) que NO deben filtrarse a E003.
                MarcajeModel(
                    m_emp="E001",
                    m_by="E001",
                    m_type=TIPO_ENTRADA,
                    m_time=datetime(2026, 12, 14, 14, 0, 0, tzinfo=timezone.utc),
                ),
                MarcajeModel(
                    m_emp="E001",
                    m_by="E001",
                    m_type=TIPO_SALIDA,
                    m_time=datetime(2026, 12, 14, 22, 0, 0, tzinfo=timezone.utc),
                ),
            ]
        )
        db.session.commit()

    assert _hacer_login(client, "ana.lopez").status_code == 302

    # 1ª quincena (1–15): contiene el cruce nocturno en 2026-12-15, sin datos de E001.
    resp_q1 = client.get("/asistencias?anio=2026&mes=12&quincena=1")
    assert resp_q1.status_code == 200
    html_q1 = resp_q1.get_data(as_text=True)
    assert "<strong>2026-12-01</strong> a" in html_q1
    assert "<strong>2026-12-15</strong>" in html_q1

    fila_15 = _extraer_fila_fecha(html_q1, "2026-12-15")
    assert "22:30:00" in fila_15
    assert "RETARDO" in fila_15
    assert "En jornada" in fila_15
    assert "Incompleta / Requiere revisión" in fila_15

    fila_14 = _extraer_fila_fecha(html_q1, "2026-12-14")
    assert "08:00:00" not in fila_14
    assert "16:00:00" not in fila_14
    assert "FALTA" in fila_14

    # 2ª quincena (16–31): no duplica el cruce en 2026-12-16; valida 09:15 vs 09:16.
    resp_q2 = client.get("/asistencias?anio=2026&mes=12&quincena=2")
    assert resp_q2.status_code == 200
    html_q2 = resp_q2.get_data(as_text=True)
    assert "<strong>2026-12-16</strong> a" in html_q2
    assert "<strong>2026-12-31</strong>" in html_q2

    fila_16 = _extraer_fila_fecha(html_q2, "2026-12-16")
    assert "22:30:00" not in fila_16
    assert "FALTA" in fila_16

    fila_17 = _extraer_fila_fecha(html_q2, "2026-12-17")
    assert "09:15:00" in fila_17
    assert "17:45:00" in fila_17
    assert "08:30" in fila_17
    assert "PUNTUAL" in fila_17
    assert "OK" in fila_17

    fila_18 = _extraer_fila_fecha(html_q2, "2026-12-18")
    assert "09:16:00" in fila_18
    assert "17:16:00" in fila_18
    assert "08:00" in fila_18
    assert "RETARDO" in fila_18
    assert "OK" in fila_18

    assert "NO_LABORABLE" in _extraer_fila_fecha(html_q2, "2026-12-19")
    assert "PENDIENTE" in _extraer_fila_fecha(html_q2, "2026-12-21")
    assert "16:30" in html_q2

    # Mes completo por defecto sin aviso de filtro.
    resp_def = client.get("/asistencias")
    assert resp_def.status_code == 200
    html_def = resp_def.get_data(as_text=True)
    assert "<strong>2026-12-01</strong> a" in html_def
    assert "<strong>2026-12-31</strong>" in html_def
    assert "Algunos filtros no eran válidos" not in html_def

    # Febrero bisiesto (2024) vs no bisiesto (2026).
    html_2024 = client.get("/asistencias?anio=2024&mes=2&quincena=2").get_data(
        as_text=True
    )
    assert "<strong>2024-02-16</strong> a" in html_2024
    assert "<strong>2024-02-29</strong>" in html_2024

    html_2026 = client.get("/asistencias?anio=2026&mes=2&quincena=2").get_data(
        as_text=True
    )
    assert "<strong>2026-02-16</strong> a" in html_2026
    assert "<strong>2026-02-28</strong>" in html_2026


@pytest.mark.parametrize(
    "query",
    [
        "anio=abc&mes=12",
        "anio=1999&mes=12",
        "anio=2026&mes=13",
        "anio=2026&mes=0",
        "anio=2026&mes=12&quincena=9",
    ],
)
def test_asistencias_filtros_invalidos_usan_fallback_sin_500(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    query: str,
) -> None:
    """Parámetros de query inválidos hacen fallback seguro sin devolver 500."""
    _poblar_dev(app)
    _fijar_reloj(
        monkeypatch,
        datetime(2026, 12, 21, 18, 0, 0, tzinfo=timezone.utc),
    )

    assert _hacer_login(client, "ana.lopez").status_code == 302
    resp = client.get(f"/asistencias?{query}")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Algunos filtros no eran válidos y se ajustaron al periodo disponible." in html
    assert "<strong>2026-12-01</strong> a" in html
    assert "<strong>2026-12-31</strong>" in html
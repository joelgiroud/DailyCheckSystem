"""
Pruebas de integración HTTP del flujo Auth y Contacto TI en Check (C6).

Cubre Login, Logout (POST/405/finally/baja en caliente), Contacto TI
anónimo y autenticado con PRG, mapeo de excepciones tipadas C5
(fail-closed) y retiro de rutas legacy (/empleados, /page1, /page2).
"""

import json
import re
from urllib.parse import urlsplit

from flask import Flask
from flask.testing import FlaskClient
import pytest
from sqlalchemy import select

from src.adapters.outbound.persistence.auditoria_models import FactoModel
from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,
    UsuarioModel,
)
from src.adapters.outbound.persistence.repositorio_auditoria_sqlalchemy import (
    RepositorioFactosSQLAlchemy,
)
from src.adapters.outbound.persistence.seed import seed_desarrollo
from src.adapters.outbound.security.hasher_werkzeug import HasherWerkzeug
from src.application.exceptions import ErrorPersistencia
from src.application.use_cases.login import Login
from src.application.use_cases.resultados import (
    MAX_LONGITUD_CONTACTO_TI,
    MAX_LONGITUD_MENSAJE_TI,
    MAX_LONGITUD_PASSWORD_LOGIN,
    MENSAJE_CREDENCIALES_INVALIDAS,
)
from src.domain.acciones import AccionId

_PASSWORD_DEV = "ClaveDev2026!"
_RE_CSRF = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


def _extraer_csrf(html: str) -> str:
    coincidencia = _RE_CSRF.search(html)
    assert coincidencia is not None, "No se encontró el campo csrf_token."
    return coincidencia.group(1)


def _poblar_dev(app: Flask, password: str = _PASSWORD_DEV) -> None:
    with app.app_context():
        seed_desarrollo(password)


def _obtener_factos(app: Flask) -> list[FactoModel]:
    with app.app_context():
        return list(
            db.session.execute(
                select(FactoModel).order_by(FactoModel.f_id)
            ).scalars().all()
        )


def _hacer_login(
    client: FlaskClient,
    usr_name: str,
    password: str,
    *,
    next_url: str | None = None,
    follow_redirects: bool = False,
):
    ruta_get = f"/login?next={next_url}" if next_url else "/login"
    html_login = client.get(ruta_get).get_data(as_text=True)
    csrf = _extraer_csrf(html_login)
    data = {
        "csrf_token": csrf,
        "usr_name": usr_name,
        "password": password,
    }
    if next_url is not None:
        data["next"] = next_url
    return client.post(
        "/login",
        data=data,
        follow_redirects=follow_redirects,
    )


def test_anonimo_home_redirige_a_login_sin_sidebar(
    client: FlaskClient,
) -> None:
    """GET / sin sesión redirige a /login y login no renderiza sidebar."""
    respuesta = client.get("/", follow_redirects=False)
    assert respuesta.status_code == 302
    assert urlsplit(respuesta.headers["Location"]).path == "/login"

    respuesta_login = client.get("/login")
    html = respuesta_login.get_data(as_text=True)
    assert respuesta_login.status_code == 200
    assert "<!DOCTYPE html>" in html
    assert 'lang="es"' in html
    assert "<title>Iniciar sesión | Check</title>" in html
    assert "<aside" not in html
    assert "maxlength=" not in html
    assert 'href="/contacto-ti"' in html


@pytest.mark.parametrize("ruta", ["/empleados", "/page1", "/page2"])
def test_rutas_retiradas_y_huerfanas_devuelven_404(
    client: FlaskClient,
    ruta: str,
) -> None:
    """Las rutas retiradas/huérfanas responden 404 sin exponer errores 500."""
    respuesta = client.get(ruta)
    html = respuesta.get_data(as_text=True)
    assert respuesta.status_code == 404
    assert "<aside" not in html
    assert "Código de respuesta: 404" in html
    assert client.post(ruta).status_code == 404


@pytest.mark.parametrize(
    ("usr_name", "emp_num_esperado", "es_supervisor", "etiqueta_perfil"),
    [
        ("laura.mendoza", "E001", True, "Supervisor"),
        ("carlos.rivera", "E002", True, "Supervisor"),
        ("ana.lopez", "E003", False, "Empleado"),
    ],
)
def test_login_exitoso_registra_accion_1_y_minimiza_sesion(
    app: Flask,
    client: FlaskClient,
    usr_name: str,
    emp_num_esperado: str,
    es_supervisor: bool,
    etiqueta_perfil: str,
) -> None:
    """Login válido redirige a /, audita acción 1 y no guarda secretos."""
    _poblar_dev(app)

    respuesta = _hacer_login(
        client,
        f"  {usr_name.upper()}  ",
        _PASSWORD_DEV,
        follow_redirects=False,
    )
    assert respuesta.status_code == 302
    assert urlsplit(respuesta.headers["Location"]).path == "/"

    pantalla_inicio = client.get(respuesta.headers["Location"])
    html = pantalla_inicio.get_data(as_text=True)
    assert pantalla_inicio.status_code == 200
    assert "<aside" in html
    assert 'role="status"' in html
    assert "Bienvenido," in html
    assert emp_num_esperado in html
    assert etiqueta_perfil in html
    assert _PASSWORD_DEV not in html
    assert "usr_pwd" not in html

    with client.session_transaction() as sess:
        assert set(sess.keys()) == {"emp_num", "usr_name", "csrf_token"}
        assert sess["emp_num"] == emp_num_esperado
        assert sess["usr_name"] == usr_name
        assert "es_supervisor" not in sess
        assert "usr_pwd" not in sess

    if es_supervisor:
        assert "Asistencia empleados" in html
        assert "Dashboard empleados" in html
    else:
        assert "Asistencia empleados" not in html
        assert "Dashboard empleados" not in html

    factos = _obtener_factos(app)
    assert len(factos) == 1
    assert factos[0].f_action == int(AccionId.LOGIN)
    assert factos[0].f_by == emp_num_esperado
    assert factos[0].f_affected == emp_num_esperado
    detalle = json.loads(factos[0].f_detail or "{}")
    assert detalle == {"evento": "login", "usr_name": usr_name}
    assert _PASSWORD_DEV not in (factos[0].f_detail or "")


@pytest.mark.parametrize(
    (
        "usr_name",
        "password_plano",
        "motivo_esperado",
        "afectado_esperado",
        "redactado_esperado",
    ),
    [
        ("no.existe", _PASSWORD_DEV, "cuenta_no_encontrada", None, False),
        (
            "laura.mendoza",
            "Incorrecta99!",
            "credenciales_invalidas",
            "E001",
            False,
        ),
        (
            "laura.mendoza",
            f" {_PASSWORD_DEV}",
            "credenciales_invalidas",
            "E001",
            False,
        ),
        ("", _PASSWORD_DEV, "entrada_invalida", None, False),
        ("a" * 81, _PASSWORD_DEV, "entrada_invalida", None, True),
        (
            "laura.mendoza",
            "x" * (MAX_LONGITUD_PASSWORD_LOGIN + 1),
            "entrada_invalida",
            None,
            False,
        ),
        (
            "MiClaveSecreta99!",
            _PASSWORD_DEV,
            "cuenta_no_encontrada",
            None,
            True,
        ),
    ],
)
def test_login_fallos_uniformes_401_sin_strip_y_entradas_largas(
    app: Flask,
    client: FlaskClient,
    usr_name: str,
    password_plano: str,
    motivo_esperado: str,
    afectado_esperado: str | None,
    redactado_esperado: bool,
) -> None:
    """Todo fallo de login devuelve 401 uniforme, sin eco de clave y acción 11."""
    _poblar_dev(app)

    respuesta = _hacer_login(client, usr_name, password_plano)
    html = respuesta.get_data(as_text=True)

    assert respuesta.status_code == 401
    assert 'role="alert"' in html
    assert MENSAJE_CREDENCIALES_INVALIDAS in html
    assert f'value="{usr_name}"' in html
    assert password_plano not in html
    assert "<aside" not in html

    with client.session_transaction() as sess:
        assert "emp_num" not in sess
        assert "usr_name" not in sess

    factos = _obtener_factos(app)
    assert len(factos) == 1
    assert factos[0].f_action == int(AccionId.LOGIN_ATTEMPT)
    assert factos[0].f_by is None
    assert factos[0].f_affected == afectado_esperado
    detalle = json.loads(factos[0].f_detail or "{}")
    assert detalle["motivo"] == motivo_esperado
    assert detalle["usr_name_redactado"] is redactado_esperado
    assert password_plano not in (factos[0].f_detail or "")
    if redactado_esperado:
        assert detalle["usr_name"] is None
        assert usr_name not in (factos[0].f_detail or "")


def test_login_empleado_inactivo_401_y_password_con_espacios_valida(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Rechaza empleado inactivo (401 + acción 11) y no recorta password."""
    _poblar_dev(app)
    password_espacios = " ClaveEsp1 "
    hasher = HasherWerkzeug()

    with app.app_context():
        db.session.add_all(
            [
                UsuarioModel(
                    usr_name="sofia.vega",
                    usr_pwd=hasher.hashear(_PASSWORD_DEV),
                    usr_empnum="E005",
                ),
                UsuarioModel(
                    usr_name="diego.torres",
                    usr_pwd=hasher.hashear(password_espacios),
                    usr_empnum="E004",
                ),
            ]
        )
        db.session.commit()

    resp_inactivo = _hacer_login(client, "sofia.vega", _PASSWORD_DEV)
    html_inactivo = resp_inactivo.get_data(as_text=True)
    assert resp_inactivo.status_code == 401
    assert MENSAJE_CREDENCIALES_INVALIDAS in html_inactivo
    assert _PASSWORD_DEV not in html_inactivo

    # Sin los espacios extremos debe fallar porque no se aplica .strip().
    resp_trim = _hacer_login(client, "diego.torres", password_espacios.strip())
    assert resp_trim.status_code == 401

    # Con los espacios exactos debe autenticar correctamente.
    resp_ok = _hacer_login(client, "diego.torres", password_espacios)
    assert resp_ok.status_code == 302
    assert urlsplit(resp_ok.headers["Location"]).path == "/"

    factos = _obtener_factos(app)
    assert len(factos) == 3
    assert factos[0].f_action == int(AccionId.LOGIN_ATTEMPT)
    assert factos[0].f_affected == "E005"
    assert json.loads(factos[0].f_detail or "{}")["motivo"] == (
        "empleado_inactivo"
    )
    assert factos[1].f_action == int(AccionId.LOGIN_ATTEMPT)
    assert factos[1].f_affected == "E004"
    assert factos[2].f_action == int(AccionId.LOGIN)
    assert factos[2].f_affected == "E004"


def test_login_autenticado_redirige_a_inicio(
    app: Flask,
    client: FlaskClient,
) -> None:
    """GET y POST /login con sesión activa redirigen a / sin nuevo Facto."""
    _poblar_dev(app)
    _hacer_login(client, "laura.mendoza", _PASSWORD_DEV, follow_redirects=True)
    html_inicio = client.get("/").get_data(as_text=True)
    csrf = _extraer_csrf(html_inicio)

    resp_get = client.get("/login", follow_redirects=False)
    assert resp_get.status_code == 302
    assert urlsplit(resp_get.headers["Location"]).path == "/"

    resp_post = client.post(
        "/login",
        data={
            "csrf_token": csrf,
            "usr_name": "ana.lopez",
            "password": _PASSWORD_DEV,
        },
        follow_redirects=False,
    )
    assert resp_post.status_code == 302
    assert urlsplit(resp_post.headers["Location"]).path == "/"
    assert len(_obtener_factos(app)) == 1


def test_login_fail_closed_503_y_error_inesperado_500(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fallo de Factos responde 503 sin sesión; fallo imprevisto da 500 seguro."""
    _poblar_dev(app)

    def _registrar_falla(self: object, facto: object) -> object:
        raise ErrorPersistencia("sqlite3 internal disk error")

    with monkeypatch.context() as mp:
        mp.setattr(RepositorioFactosSQLAlchemy, "registrar", _registrar_falla)

        resp_ok_503 = _hacer_login(client, "laura.mendoza", _PASSWORD_DEV)
        html_ok = resp_ok_503.get_data(as_text=True)
        assert resp_ok_503.status_code == 503
        assert "Servicio temporalmente no disponible." in html_ok
        assert "sqlite" not in html_ok.lower()
        assert "disk error" not in html_ok.lower()
        assert _PASSWORD_DEV not in html_ok
        with client.session_transaction() as sess:
            assert "emp_num" not in sess

        resp_bad_503 = _hacer_login(client, "laura.mendoza", "MalaClave99!")
        assert resp_bad_503.status_code == 503
        with client.session_transaction() as sess:
            assert "emp_num" not in sess

    def _login_explota(
        self: object,
        usr_name: str,
        password_plano: str,
    ) -> object:
        raise RuntimeError("SELECT * FROM Usuarios secreto_interno")

    with monkeypatch.context() as mp:
        mp.setattr(Login, "ejecutar", _login_explota)
        resp_500 = _hacer_login(client, "laura.mendoza", _PASSWORD_DEV)
        html_500 = resp_500.get_data(as_text=True)
        assert resp_500.status_code == 500
        assert "Ocurrió un error interno. Intenta nuevamente." in html_500
        assert "select" not in html_500.lower()
        assert "secreto_interno" not in html_500.lower()
        assert "traceback" not in html_500.lower()
        assert _PASSWORD_DEV not in html_500


def test_logout_post_audita_get_405_y_sin_sesion(
    app: Flask,
    client: FlaskClient,
) -> None:
    """GET /logout da 405; POST /logout audita acción 2 y limpia sesión."""
    _poblar_dev(app)

    # Anónimo: GET /logout -> 405.
    assert client.get("/logout").status_code == 405

    # Anónimo: POST /logout con CSRF válido redirige sin registrar Facto.
    csrf_anon = _extraer_csrf(client.get("/login").get_data(as_text=True))
    resp_anon = client.post(
        "/logout",
        data={"csrf_token": csrf_anon},
        follow_redirects=False,
    )
    assert resp_anon.status_code == 302
    assert urlsplit(resp_anon.headers["Location"]).path == "/login"
    assert _obtener_factos(app) == []

    # Autenticado: GET /logout sigue siendo 405.
    _hacer_login(client, "laura.mendoza", _PASSWORD_DEV, follow_redirects=True)
    assert client.get("/logout").status_code == 405

    html_inicio = client.get("/").get_data(as_text=True)
    csrf_auth = _extraer_csrf(html_inicio)

    resp_logout = client.post(
        "/logout",
        data={"csrf_token": csrf_auth},
        follow_redirects=False,
    )
    assert resp_logout.status_code == 302
    assert urlsplit(resp_logout.headers["Location"]).path == "/login"

    html_login = client.get(resp_logout.headers["Location"]).get_data(
        as_text=True
    )
    assert "Sesión cerrada correctamente." in html_login

    with client.session_transaction() as sess:
        assert "emp_num" not in sess
        assert "usr_name" not in sess
        assert sess["csrf_token"] != csrf_auth

    factos = _obtener_factos(app)
    assert len(factos) == 2
    assert factos[0].f_action == int(AccionId.LOGIN)
    assert factos[1].f_action == int(AccionId.LOGOUT)
    assert factos[1].f_by == "E001"
    assert factos[1].f_affected == "E001"


def test_logout_fallo_db_limpia_sesion_en_finally(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si falla Factos durante Logout, limpia la cookie en finally."""
    _poblar_dev(app)
    _hacer_login(client, "laura.mendoza", _PASSWORD_DEV, follow_redirects=True)
    csrf = _extraer_csrf(client.get("/").get_data(as_text=True))

    def _registrar_falla(self: object, facto: object) -> object:
        raise ErrorPersistencia("DB sin escritura")

    monkeypatch.setattr(RepositorioFactosSQLAlchemy, "registrar", _registrar_falla)

    resp_logout = client.post(
        "/logout",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp_logout.status_code == 302
    assert urlsplit(resp_logout.headers["Location"]).path == "/login"

    html_login = client.get(resp_logout.headers["Location"]).get_data(
        as_text=True
    )
    assert "Sesión cerrada localmente; no fue posible registrar el evento." in (
        html_login
    )
    with client.session_transaction() as sess:
        assert "emp_num" not in sess
        assert "usr_name" not in sess
        assert sess["csrf_token"] != csrf

    resp_home = client.get("/", follow_redirects=False)
    assert resp_home.status_code == 302
    assert urlsplit(resp_home.headers["Location"]).path == "/login"


def test_logout_empleado_baja_en_caliente_registra_accion_2(
    app: Flask,
    client: FlaskClient,
) -> None:
    """POST /logout está exento de is_active=False para auditar acción 2."""
    _poblar_dev(app)
    _hacer_login(client, "ana.lopez", _PASSWORD_DEV, follow_redirects=True)
    csrf = _extraer_csrf(client.get("/").get_data(as_text=True))

    with app.app_context():
        ana = db.session.execute(
            select(EmpleadoRegistroModel).where(
                EmpleadoRegistroModel.emp_num == "E003"
            )
        ).scalar_one()
        ana.is_active = False
        db.session.commit()

    resp_logout = client.post(
        "/logout",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert resp_logout.status_code == 302
    assert urlsplit(resp_logout.headers["Location"]).path == "/login"

    html_login = client.get(resp_logout.headers["Location"]).get_data(
        as_text=True
    )
    assert "Sesión cerrada correctamente." in html_login

    with client.session_transaction() as sess:
        assert "emp_num" not in sess
        assert "usr_name" not in sess

    factos = _obtener_factos(app)
    assert len(factos) == 2
    assert factos[1].f_action == int(AccionId.LOGOUT)
    assert factos[1].f_by == "E003"
    assert factos[1].f_affected == "E003"


def test_contacto_ti_anonimo_y_autenticado_con_prg(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Request_cont funciona sin sidebar en anónimo y con sidebar en sesión."""
    _poblar_dev(app)

    # Flujo anónimo.
    resp_get_anon = client.get("/contacto-ti")
    html_get_anon = resp_get_anon.get_data(as_text=True)
    assert resp_get_anon.status_code == 200
    assert "<aside" not in html_get_anon
    assert 'href="/login"' in html_get_anon
    csrf_anon = _extraer_csrf(html_get_anon)

    resp_post_anon = client.post(
        "/contacto-ti",
        data={
            "csrf_token": csrf_anon,
            "contacto": "",
            "mensaje": "No puedo entrar al sistema.\r\nGracias.",
        },
        follow_redirects=False,
    )
    assert resp_post_anon.status_code == 302
    assert urlsplit(resp_post_anon.headers["Location"]).path == "/contacto-ti"

    html_prg_anon = client.get(resp_post_anon.headers["Location"]).get_data(
        as_text=True
    )
    assert (
        "Tu solicitud de contacto con TI fue registrada correctamente."
        in html_prg_anon
    )

    # Flujo autenticado (empleado regular).
    _hacer_login(client, "ana.lopez", _PASSWORD_DEV, follow_redirects=True)
    resp_get_auth = client.get("/contacto-ti")
    html_get_auth = resp_get_auth.get_data(as_text=True)
    assert resp_get_auth.status_code == 200
    assert "<aside" in html_get_auth
    assert "Asistencia empleados" not in html_get_auth
    assert 'href="/"' in html_get_auth
    csrf_auth = _extraer_csrf(html_get_auth)

    resp_post_auth = client.post(
        "/contacto-ti",
        data={
            "csrf_token": csrf_auth,
            "contacto": "ext 4210",
            "mensaje": "Solicito actualización de correo interno.",
        },
        follow_redirects=False,
    )
    assert resp_post_auth.status_code == 302
    assert urlsplit(resp_post_auth.headers["Location"]).path == "/contacto-ti"

    html_prg_auth = client.get(resp_post_auth.headers["Location"]).get_data(
        as_text=True
    )
    assert (
        "Tu solicitud de contacto con TI fue registrada correctamente."
        in html_prg_auth
    )

    factos = [
        f
        for f in _obtener_factos(app)
        if f.f_action == int(AccionId.REQUEST_CONT)
    ]
    assert len(factos) == 2
    assert factos[0].f_by is None
    assert factos[0].f_affected is None
    assert json.loads(factos[0].f_detail or "{}") == {
        "contacto": None,
        "evento": "request_cont",
        "mensaje": "No puedo entrar al sistema.\nGracias.",
    }
    assert factos[1].f_by == "E003"
    assert factos[1].f_affected is None
    assert json.loads(factos[1].f_detail or "{}") == {
        "contacto": "ext 4210",
        "evento": "request_cont",
        "mensaje": "Solicito actualización de correo interno.",
    }


@pytest.mark.parametrize(
    ("contacto", "mensaje", "texto_error"),
    [
        ("", "   ", "El mensaje de contacto es obligatorio."),
        (
            "",
            "m" * (MAX_LONGITUD_MENSAJE_TI + 1),
            "El mensaje de contacto no puede exceder",
        ),
        (
            "a@b\r\nc.com",
            "Necesito soporte",
            "El dato de contacto contiene caracteres no permitidos.",
        ),
        (
            "c" * (MAX_LONGITUD_CONTACTO_TI + 1),
            "Necesito soporte",
            "El dato de contacto no puede exceder",
        ),
    ],
)
def test_contacto_ti_validacion_400_conserva_datos(
    app: Flask,
    client: FlaskClient,
    contacto: str,
    mensaje: str,
    texto_error: str,
) -> None:
    """Errores de validación en Request_cont devuelven 400 sin escribir Factos."""
    csrf = _extraer_csrf(client.get("/contacto-ti").get_data(as_text=True))

    respuesta = client.post(
        "/contacto-ti",
        data={
            "csrf_token": csrf,
            "contacto": contacto,
            "mensaje": mensaje,
        },
    )
    html = respuesta.get_data(as_text=True)
    assert respuesta.status_code == 400
    assert 'role="alert"' in html
    assert texto_error in html
    if mensaje.strip():
        assert mensaje in html
    assert _obtener_factos(app) == []


def test_contacto_ti_fail_closed_503(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Si falla Factos en Contacto TI, responde 503 sin filtrar detalles."""
    csrf = _extraer_csrf(client.get("/contacto-ti").get_data(as_text=True))

    def _registrar_falla(self: object, facto: object) -> object:
        raise ErrorPersistencia("sqlite operational secret")

    monkeypatch.setattr(RepositorioFactosSQLAlchemy, "registrar", _registrar_falla)

    respuesta = client.post(
        "/contacto-ti",
        data={
            "csrf_token": csrf,
            "contacto": "ext 100",
            "mensaje": "No puedo entrar.",
        },
    )
    html = respuesta.get_data(as_text=True)
    assert respuesta.status_code == 503
    assert "Servicio temporalmente no disponible." in html
    assert "sqlite" not in html.lower()
    assert "operational secret" not in html.lower()
    assert "No puedo entrar." in html
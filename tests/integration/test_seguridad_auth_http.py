"""
Pruebas de integración de seguridad HTTP en Check (C6).

Cubre CSRF (ausente, inválido, no-ASCII, frío, duplicado y rotación),
protección contra open redirects en next, RBAC/sidebar dinámico por
boss_id mediante rutas exclusivas de test, baja en caliente, revalidación
fail-closed, SECRET_KEY y banderas de cookie.
"""

from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from flask import Flask
from flask.testing import FlaskClient
import pytest
from sqlalchemy import select
from werkzeug.datastructures import MultiDict

from src.adapters.inbound.web.seguridad import (
    exigir_gestion_sobre,
    requerir_supervisor,
    validar_csrf_token,
    validar_next_url,
)
from src.adapters.outbound.persistence.auditoria_models import FactoModel
from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,
    UsuarioModel,
)
from src.adapters.outbound.persistence.repositorio_identidad_sqlalchemy import (
    RepositorioEmpleadosRegistroSQLAlchemy,
)
from src.adapters.outbound.persistence.seed import seed_desarrollo
from src.adapters.outbound.security.hasher_werkzeug import HasherWerkzeug
from src.application.exceptions import ErrorPersistencia
from src.application.use_cases.autorizacion import AutorizacionJerarquia
from src.bootstrap import create_app
from src.config.settings import (
    Config,
    DEFAULT_DEV_SECRET_KEY,
    DEFAULT_TEST_SECRET_KEY,
    DevelopmentConfig,
    TestingConfig,
)
from src.domain.acciones import AccionId

_PASSWORD_DEV = "ClaveDev2026!"
_RE_CSRF = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


def _extraer_csrf(html: str) -> str:
    coincidencia = _RE_CSRF.search(html)
    assert coincidencia is not None, "No se encontró el campo csrf_token."
    return coincidencia.group(1)


def _poblar_dev(app: Flask) -> None:
    with app.app_context():
        seed_desarrollo(_PASSWORD_DEV)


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
    password: str = _PASSWORD_DEV,
    *,
    next_url: str | None = None,
    follow_redirects: bool = False,
):
    csrf = _extraer_csrf(client.get("/login").get_data(as_text=True))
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


def _dispose_app(flask_app: Flask) -> None:
    with flask_app.app_context():
        db.session.remove()
        db.engine.dispose()


def test_csrf_helper_valida_str_no_vacio_y_no_ascii() -> None:
    """hmac.compare_digest en UTF-8 no lanza TypeError con no-ASCII."""
    assert validar_csrf_token("abc-123", "abc-123") is True
    assert validar_csrf_token("abc-123", "abc-124") is False
    assert validar_csrf_token("tokén-ñ", "tokén-ñ") is True
    assert validar_csrf_token("tokén-ñ", "token-n") is False
    assert validar_csrf_token("", "") is False
    assert validar_csrf_token("   ", "   ") is False
    assert validar_csrf_token(None, "abc") is False
    assert validar_csrf_token("abc", None) is False
    assert validar_csrf_token(123, "123") is False
    assert validar_csrf_token(b"abc", "abc") is False


@pytest.mark.parametrize("ruta", ["/login", "/logout", "/contacto-ti"])
@pytest.mark.parametrize(
    "caso",
    [
        "frio_sin_campo",
        "frio_con_token_falso",
        "con_sesion_sin_campo",
        "con_sesion_vacio",
        "con_sesion_alterado",
        "con_sesion_no_ascii",
        "con_sesion_duplicado",
    ],
)
def test_csrf_invalido_o_ausente_devuelve_403_en_todos_los_post(
    app: Flask,
    client: FlaskClient,
    ruta: str,
    caso: str,
) -> None:
    """Todos los POST rechazan CSRF ausente, frío, alterado, no-ASCII o doble."""
    _poblar_dev(app)
    token_valido = ""
    if caso.startswith("con_sesion_"):
        pagina_get = "/contacto-ti" if ruta == "/contacto-ti" else "/login"
        token_valido = _extraer_csrf(
            client.get(pagina_get).get_data(as_text=True)
        )

    campos: list[tuple[str, str]] = [
        ("usr_name", "laura.mendoza"),
        ("password", _PASSWORD_DEV),
        ("mensaje", "Ayuda TI"),
    ]
    if caso == "frio_con_token_falso":
        campos.append(("csrf_token", "token-inventado"))
    elif caso == "con_sesion_vacio":
        campos.append(("csrf_token", ""))
    elif caso == "con_sesion_alterado":
        campos.append(("csrf_token", "token-distinto"))
    elif caso == "con_sesion_no_ascii":
        campos.append(("csrf_token", "tókën-ñ-🚀"))
    elif caso == "con_sesion_duplicado":
        campos.append(("csrf_token", token_valido))
        campos.append(("csrf_token", "segundo-valor"))

    respuesta = client.post(ruta, data=MultiDict(campos))
    html = respuesta.get_data(as_text=True)
    assert respuesta.status_code == 403
    assert "Solicitud inválida o expirada." in html
    assert _obtener_factos(app) == []


def test_csrf_invalido_en_logout_autenticado_no_cierra_sesion(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Un POST /logout con CSRF malo responde 403 y preserva la sesión."""
    _poblar_dev(app)
    _hacer_login(client, "laura.mendoza", follow_redirects=True)

    respuesta = client.post(
        "/logout",
        data={"csrf_token": "tokén-inválido"},
    )
    assert respuesta.status_code == 403
    with client.session_transaction() as sess:
        assert sess["emp_num"] == "E001"
    assert len(_obtener_factos(app)) == 1


def test_csrf_rota_en_login_y_logout(
    app: Flask,
    client: FlaskClient,
) -> None:
    """El token CSRF cambia tras Login exitoso y tras Logout."""
    _poblar_dev(app)

    token_pre = _extraer_csrf(client.get("/login").get_data(as_text=True))
    resp_login = client.post(
        "/login",
        data={
            "csrf_token": token_pre,
            "usr_name": "laura.mendoza",
            "password": _PASSWORD_DEV,
        },
        follow_redirects=False,
    )
    assert resp_login.status_code == 302
    token_post_login = _extraer_csrf(client.get("/").get_data(as_text=True))
    assert token_post_login != token_pre

    resp_logout = client.post(
        "/logout",
        data={"csrf_token": token_post_login},
        follow_redirects=False,
    )
    assert resp_logout.status_code == 302
    token_post_logout = _extraer_csrf(
        client.get("/login").get_data(as_text=True)
    )
    assert token_post_logout not in {token_pre, token_post_login}


@pytest.mark.parametrize(
    ("candidato", "esperado"),
    [
        ("https://evil.com", None),
        ("http://evil.com/path", None),
        ("//evil.com", None),
        ("///evil.com", None),
        ("/\\evil.com", None),
        ("\\/evil.com", None),
        ("javascript:alert(1)", None),
        ("/login", None),
        ("/login/", None),
        ("/login?next=/", None),
        ("/logout", None),
        ("/logout/", None),
        ("/ruta/../login", None),
        ("/inicio\r\nSet-Cookie: a=1", None),
        ("/inicio\t", None),
        ("/inicio\x00", None),
        ("", None),
        ("   ", None),
        (None, None),
        ("/contacto-ti", "/contacto-ti"),
        ("/contacto-ti?origen=login", "/contacto-ti?origen=login"),
        ("/contacto-ti?origen=login#seccion", "/contacto-ti?origen=login"),
    ],
)
def test_validar_next_url_bloquea_open_redirects_y_bucles(
    candidato: object,
    esperado: str | None,
) -> None:
    """Rechaza redirecciones externas, barras ambiguas, controles y bucles."""
    assert validar_next_url(candidato) == esperado


def test_login_ignora_next_malicioso_y_permite_interno(
    app: Flask,
    client: FlaskClient,
) -> None:
    """POST /login cae a / ante next malicioso y respeta ruta interna."""
    _poblar_dev(app)

    resp_mal = _hacer_login(client, "laura.mendoza", next_url="//evil.com")
    assert resp_mal.status_code == 302
    partes_mal = urlsplit(resp_mal.headers["Location"])
    assert partes_mal.netloc == ""
    assert partes_mal.path == "/"

    csrf = _extraer_csrf(client.get("/").get_data(as_text=True))
    client.post("/logout", data={"csrf_token": csrf})

    resp_ok = _hacer_login(
        client,
        "laura.mendoza",
        next_url="/contacto-ti?tab=1",
    )
    assert resp_ok.status_code == 302
    assert resp_ok.headers["Location"].endswith("/contacto-ti?tab=1")


def test_rbac_sidebar_y_ruta_exclusiva_test_con_requerir_supervisor(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Verifica 302/403/200 y cambio dinámico de boss_id sin rutas C11 reales."""
    _poblar_dev(app)

    @app.route("/__solo_test__/supervision", methods=["GET"])
    @requerir_supervisor
    def _vista_supervision_test():
        return "PANEL SUPERVISOR TEST", 200

    # Caso con único reporte inactivo (solo_activos=False alineado con C4-C5).
    with app.app_context():
        db.session.add(
            EmpleadoRegistroModel(
                emp_num="E010",
                emp_reg="MX",
                emp_fname="Héctor",
                emp_lname="Salas",
                emp_pos="Líder",
                is_active=True,
                boss_id=None,
            )
        )
        db.session.flush()
        db.session.add_all(
            [
                EmpleadoRegistroModel(
                    emp_num="E011",
                    emp_reg="MX",
                    emp_fname="Marta",
                    emp_lname="Ríos",
                    emp_pos="Ex",
                    is_active=False,
                    boss_id="E010",
                ),
                UsuarioModel(
                    usr_name="hector.salas",
                    usr_pwd=HasherWerkzeug().hashear(_PASSWORD_DEV),
                    usr_empnum="E010",
                ),
            ]
        )
        db.session.commit()

    # Anónimo -> 302 preservando next.
    resp_anon = client.get("/__solo_test__/supervision", follow_redirects=False)
    assert resp_anon.status_code == 302
    partes = urlsplit(resp_anon.headers["Location"])
    assert partes.path == "/login"
    assert parse_qs(partes.query)["next"] == ["/__solo_test__/supervision"]

    # Regular (E003) -> sidebar filtrado y 403 en ruta supervisor.
    _hacer_login(client, "ana.lopez", follow_redirects=True)
    html_ana = client.get("/").get_data(as_text=True)
    assert "Asistencia empleados" not in html_ana
    assert "Dashboard empleados" not in html_ana
    resp_ana_403 = client.get("/__solo_test__/supervision")
    assert resp_ana_403.status_code == 403
    assert "Acceso denegado" in resp_ana_403.get_data(as_text=True)

    # Cambio dinámico en caliente de boss_id: promover E003 sin re-login.
    with app.app_context():
        db.session.add(
            EmpleadoRegistroModel(
                emp_num="E012",
                emp_reg="MX",
                emp_fname="Luis",
                emp_lname="Paz",
                emp_pos="Practicante",
                is_active=True,
                boss_id="E003",
            )
        )
        db.session.commit()

    assert "Asistencia empleados" in client.get("/").get_data(as_text=True)
    assert client.get("/__solo_test__/supervision").status_code == 200

    # Retirar reporte a E003: vuelve a rol regular sin re-login.
    with app.app_context():
        e012 = db.session.execute(
            select(EmpleadoRegistroModel).where(
                EmpleadoRegistroModel.emp_num == "E012"
            )
        ).scalar_one()
        e012.boss_id = "E002"
        db.session.commit()

    assert "Asistencia empleados" not in client.get("/").get_data(as_text=True)
    assert client.get("/__solo_test__/supervision").status_code == 403

    csrf = _extraer_csrf(client.get("/").get_data(as_text=True))
    client.post("/logout", data={"csrf_token": csrf})

    # Supervisor con único reporte inactivo -> supervisor=True.
    _hacer_login(client, "hector.salas", follow_redirects=True)
    html_hector = client.get("/").get_data(as_text=True)
    assert "Asistencia empleados" in html_hector
    assert "Dashboard empleados" in html_hector
    assert client.get("/__solo_test__/supervision").status_code == 200


def test_exigir_gestion_sobre_helper_rbac(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Helper reutilizable exigir_gestion_sobre bloquea autogestión y ajenos."""
    _poblar_dev(app)
    autorizacion = AutorizacionJerarquia(
        RepositorioEmpleadosRegistroSQLAlchemy()
    )

    @app.route("/__solo_test__/gestion/<emp_num>", methods=["GET"])
    def _vista_gestion_test(emp_num: str):
        _, objetivo = exigir_gestion_sobre(autorizacion, emp_num)
        return f"OK:{objetivo.emp_num}", 200

    _hacer_login(client, "carlos.rivera", follow_redirects=True)
    assert client.get("/__solo_test__/gestion/E003").status_code == 200
    assert client.get("/__solo_test__/gestion/E002").status_code == 403
    assert client.get("/__solo_test__/gestion/E001").status_code == 403
    assert client.get("/__solo_test__/gestion/E999").status_code == 404

    csrf = _extraer_csrf(client.get("/").get_data(as_text=True))
    client.post("/logout", data={"csrf_token": csrf})

    _hacer_login(client, "laura.mendoza", follow_redirects=True)
    # E003 reporta a E002, no directamente a E001.
    assert client.get("/__solo_test__/gestion/E003").status_code == 403


def test_sesion_baja_en_caliente_y_contacto_ti(
    app: Flask,
    client: FlaskClient,
) -> None:
    """Baja en caliente invalida sesión en / y en GET/POST /contacto-ti."""
    _poblar_dev(app)

    def _set_activa(valor: bool) -> None:
        with app.app_context():
            ana = db.session.execute(
                select(EmpleadoRegistroModel).where(
                    EmpleadoRegistroModel.emp_num == "E003"
                )
            ).scalar_one()
            ana.is_active = valor
            db.session.commit()

    # Invalida GET /.
    _hacer_login(client, "ana.lopez", follow_redirects=True)
    _set_activa(False)
    resp_home = client.get("/", follow_redirects=False)
    assert resp_home.status_code == 302
    assert urlsplit(resp_home.headers["Location"]).path == "/login"
    html_login = client.get("/login").get_data(as_text=True)
    assert "Tu sesión fue cerrada porque la cuenta ya no está activa." in (
        html_login
    )

    # Invalida GET /contacto-ti.
    _set_activa(True)
    _hacer_login(client, "ana.lopez", follow_redirects=True)
    _set_activa(False)
    resp_get_ti = client.get("/contacto-ti", follow_redirects=False)
    assert resp_get_ti.status_code == 302
    assert urlsplit(resp_get_ti.headers["Location"]).path == "/login"

    # En POST /contacto-ti: CSRF malo sigue dando 403; CSRF válido redirige
    # a /login sin degradar silenciosamente a f_by=None.
    _set_activa(True)
    _hacer_login(client, "ana.lopez", follow_redirects=True)
    csrf_valido = _extraer_csrf(
        client.get("/contacto-ti").get_data(as_text=True)
    )
    _set_activa(False)

    resp_csrf_malo = client.post(
        "/contacto-ti",
        data={
            "csrf_token": "malo",
            "mensaje": "No debería pasar",
        },
    )
    assert resp_csrf_malo.status_code == 403

    resp_post_ti = client.post(
        "/contacto-ti",
        data={
            "csrf_token": csrf_valido,
            "mensaje": "No debería degradarse a anónimo",
        },
        follow_redirects=False,
    )
    assert resp_post_ti.status_code == 302
    assert urlsplit(resp_post_ti.headers["Location"]).path == "/login"
    with client.session_transaction() as sess:
        assert "emp_num" not in sess

    factos_ti = [
        f
        for f in _obtener_factos(app)
        if f.f_action == int(AccionId.REQUEST_CONT)
    ]
    assert factos_ti == []


def test_revalidacion_sesion_fail_closed_503(
    app: Flask,
    client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ErrorPersistencia al revalidar la sesión responde 503 fail-closed."""
    _poblar_dev(app)
    _hacer_login(client, "laura.mendoza", follow_redirects=True)

    def _lectura_falla(self: object, emp_num: str) -> object:
        raise ErrorPersistencia("DB caída temporalmente")

    monkeypatch.setattr(
        RepositorioEmpleadosRegistroSQLAlchemy,
        "obtener_por_emp_num",
        _lectura_falla,
    )

    respuesta = client.get("/")
    html = respuesta.get_data(as_text=True)
    assert respuesta.status_code == 503
    assert "Servicio temporalmente no disponible." in html
    assert "db caída" not in html.lower()


def test_secret_key_y_banderas_cookie(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Valida política de SECRET_KEY y banderas HttpOnly/SameSite/Secure."""
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)

    # TestingConfig: clave fija, HttpOnly, SameSite=Lax, Secure=False.
    app_test = create_app(TestingConfig)
    try:
        assert app_test.config["SECRET_KEY"] == DEFAULT_TEST_SECRET_KEY
        assert app_test.config["SESSION_COOKIE_HTTPONLY"] is True
        assert app_test.config["SESSION_COOKIE_SAMESITE"] == "Lax"
        assert app_test.config["SESSION_COOKIE_SECURE"] is False
        cookies = app_test.test_client().get("/login").headers.getlist(
            "Set-Cookie"
        )
        assert cookies
        cabecera = "; ".join(cookies)
        assert "HttpOnly" in cabecera
        assert "SameSite=Lax" in cabecera
        assert "Secure" not in cabecera
    finally:
        _dispose_app(app_test)

    # DevelopmentConfig sin clave real: emite advertencia y no rompe subclases.
    class DevSinClaveConfig(DevelopmentConfig):
        SQLALCHEMY_DATABASE_URI = (
            f"sqlite:///{(tmp_path / 'dev_warn.db').as_posix()}"
        )
        SEED_DEV_ENABLED = False

    with pytest.warns(RuntimeWarning, match="SECRET_KEY"):
        app_dev = create_app(DevSinClaveConfig)
    try:
        assert app_dev.config["SECRET_KEY"] == DEFAULT_DEV_SECRET_KEY
        assert app_dev.config["SESSION_COOKIE_SECURE"] is False
    finally:
        _dispose_app(app_dev)

    # Producción (not DEBUG and not TESTING): falla sin clave real.
    class ProdConfig(Config):
        SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
        SEED_DEV_ENABLED = False

    for clave_invalida in (
        None,
        "",
        "   ",
        DEFAULT_DEV_SECRET_KEY,
        DEFAULT_TEST_SECRET_KEY,
    ):
        if clave_invalida is None:
            monkeypatch.delenv("SECRET_KEY", raising=False)
        else:
            monkeypatch.setenv("SECRET_KEY", clave_invalida)
        with pytest.raises(ValueError, match="SECRET_KEY"):
            create_app(ProdConfig)

    # Producción con clave real y SESSION_COOKIE_SECURE=true.
    monkeypatch.setenv("SECRET_KEY", "clave-prod-super-segura-2026")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    app_prod = create_app(ProdConfig)
    try:
        assert app_prod.config["SECRET_KEY"] == "clave-prod-super-segura-2026"
        assert app_prod.config["SESSION_COOKIE_SECURE"] is True
        cookies_prod = app_prod.test_client().get("/login").headers.getlist(
            "Set-Cookie"
        )
        assert cookies_prod
        cabecera_prod = "; ".join(cookies_prod)
        assert "HttpOnly" in cabecera_prod
        assert "SameSite=Lax" in cabecera_prod
        assert "Secure" in cabecera_prod
    finally:
        _dispose_app(app_prod)

    # SESSION_COOKIE_SECURE inválido falla explícitamente.
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "quizas")
    with pytest.raises(ValueError, match="SESSION_COOKIE_SECURE"):
        create_app(ProdConfig)
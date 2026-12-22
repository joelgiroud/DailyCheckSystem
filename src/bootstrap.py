"""
Sección: Composición de la aplicación.

Este módulo construye Flask y conecta las implementaciones concretas
de infraestructura con los casos de uso. El dominio y la capa de
aplicación no necesitan conocer este proceso.
"""

import os
import warnings

from flask import Flask

from src.adapters.inbound.web.rutas import crear_blueprint_web
from src.adapters.inbound.web.rutas_equipo import crear_blueprint_equipo
from src.adapters.outbound.persistence.auditoria_models import (
    AccionModel,  # noqa: F401 - Garantiza el registro en db.metadata.
    FactoModel,  # noqa: F401 - Garantiza el registro en db.metadata.
)
from src.adapters.outbound.persistence.database import (
    configurar_sqlite_foreign_keys,
    db,
)
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,  # noqa: F401 - Garantiza el registro en db.metadata.
    UsuarioModel,  # noqa: F401 - Garantiza el registro en db.metadata.
)
from src.adapters.outbound.persistence.marcajes_models import (
    MarcajeModel,  # noqa: F401 - Garantiza el registro en db.metadata.
)
from src.adapters.outbound.persistence.repositorio_auditoria_sqlalchemy import (
    RepositorioAccionesSQLAlchemy,
    RepositorioFactosSQLAlchemy,
)
from src.adapters.outbound.persistence.repositorio_identidad_sqlalchemy import (
    RepositorioEmpleadosRegistroSQLAlchemy,
    RepositorioUsuariosSQLAlchemy,
)
from src.adapters.outbound.persistence.repositorio_marcajes_sqlalchemy import (
    RepositorioMarcajesSQLAlchemy,
)
from src.adapters.outbound.persistence.repositorio_solicitudes_sqlalchemy import (
    RepositorioSolicitudesMarcajeSQLAlchemy,
)
from src.adapters.outbound.persistence.seed import (
    seed_acciones,
    seed_desarrollo,
)
from src.adapters.outbound.persistence.solicitudes_models import (
    SolicitudMarcajeModel,  # noqa: F401 - Garantiza el registro en db.metadata.
)
from src.adapters.outbound.persistence.triggers import (
    configurar_triggers_sqlite,
)
from src.adapters.outbound.security.hasher_werkzeug import HasherWerkzeug
from src.application.use_cases.autorizacion import AutorizacionJerarquia
from src.application.use_cases.crear_cuenta import CrearCuenta
from src.application.use_cases.login import Login
from src.application.use_cases.logout import Logout
from src.application.use_cases.proyeccion_marcajes import (
    ProyectorEventosJornada,
)
from src.application.use_cases.registrar_intento_login import (
    RegistrarIntentoLogin,
)
from src.application.use_cases.registrar_marcaje import RegistrarMarcaje
from src.application.use_cases.solicitar_contacto import SolicitarContactoTI
from src.application.use_cases.solicitudes_marcaje import (
    AprobarSolicitud,
    RechazarSolicitud,
    SolicitarCorreccion,
)
from src.config.settings import (
    CLAVES_INSEGURAS_PRODUCCION,
    DEFAULT_DEV_SECRET_KEY,
    Config,
    DevelopmentConfig,
)
from src.domain.jornada import CalculadorJornada, ReglaJornada

_VALORES_BOOL_TRUE: frozenset[str] = frozenset({"1", "true", "yes", "on"})
_VALORES_BOOL_FALSE: frozenset[str] = frozenset({"0", "false", "no", "off"})


def _resolver_cookie_secure(app: Flask) -> bool:
    """Resuelve SESSION_COOKIE_SECURE desde configuración o entorno."""
    valor_config = app.config.get("SESSION_COOKIE_SECURE")
    if isinstance(valor_config, bool):
        return valor_config
    if valor_config is not None:
        raise ValueError(
            "SESSION_COOKIE_SECURE debe configurarse como booleano o None."
        )

    raw_env = os.environ.get("SESSION_COOKIE_SECURE")
    if raw_env is None or not raw_env.strip():
        return False

    normalizado = raw_env.strip().lower()
    if normalizado in _VALORES_BOOL_TRUE:
        return True
    if normalizado in _VALORES_BOOL_FALSE:
        return False

    raise ValueError(
        "La variable de entorno SESSION_COOKIE_SECURE debe ser booleana "
        "(true/false/1/0)."
    )


def _resolver_secret_key(app: Flask) -> str:
    """
    Valida y resuelve SECRET_KEY sin imprimir nunca su valor.

    - Testing: acepta el valor fijo configurado en TestingConfig.
    - Debug: usa entorno/configuración; si falta o es la clave temporal,
      asigna la clave de desarrollo y emite advertencia explícita.
    - Resto (not DEBUG and not TESTING): falla si no hay clave real.
    """
    es_testing = bool(app.config.get("TESTING", False))
    es_debug = bool(app.config.get("DEBUG", False))

    valor_config = app.config.get("SECRET_KEY")
    candidata = (
        os.environ.get("SECRET_KEY")
        if valor_config is None
        else valor_config
    )

    if es_testing:
        if not isinstance(candidata, str) or not candidata.strip():
            raise ValueError(
                "SECRET_KEY debe configurarse con texto no vacío en pruebas."
            )
        return candidata

    if es_debug:
        if (
            not isinstance(candidata, str)
            or not candidata.strip()
            or candidata.strip() in CLAVES_INSEGURAS_PRODUCCION
        ):
            mensaje = (
                "SECRET_KEY no configurada con un valor real en modo DEBUG; "
                "se utiliza una clave local temporal. Define SECRET_KEY en "
                "el entorno fuera de desarrollo local."
            )
            warnings.warn(mensaje, RuntimeWarning, stacklevel=2)
            app.logger.warning(mensaje)
            if isinstance(candidata, str) and candidata.strip():
                return candidata
            return DEFAULT_DEV_SECRET_KEY
        return candidata

    if (
        not isinstance(candidata, str)
        or not candidata.strip()
        or candidata.strip() in CLAVES_INSEGURAS_PRODUCCION
    ):
        raise ValueError(
            "SECRET_KEY debe configurarse con una clave real mediante "
            "variable de entorno o configuración cuando DEBUG y TESTING "
            "están desactivados."
        )
    return candidata


def create_app(
    config_class: type[Config] = DevelopmentConfig,
) -> Flask:
    """
    Construye y configura una instancia de la aplicación.

    La función actúa como factoría de aplicación y como raíz de
    composición: valida SECRET_KEY y banderas de cookie, inyecta los
    repositorios SQLAlchemy de Identidad/Auditoría/Marcajes/Solicitudes,
    HasherWerkzeug y las reglas de jornada desde settings.py en los
    casos de uso puros (incluido CrearCuenta desde C11), inicializa el
    esquema SQLite y ejecuta los seeds habilitados.
    """
    app = Flask(
        __name__,
        instance_relative_config=True,
        template_folder="../templates",
        static_folder="../static",
    )

    app.config.from_object(config_class)
    app.config["SECRET_KEY"] = _resolver_secret_key(app)
    app.config["SESSION_COOKIE_SECURE"] = _resolver_cookie_secure(app)
    app.config["SESSION_COOKIE_HTTPONLY"] = bool(
        app.config.get("SESSION_COOKIE_HTTPONLY", True)
    )
    app.config["SESSION_COOKIE_SAMESITE"] = (
        app.config.get("SESSION_COOKIE_SAMESITE") or "Lax"
    )

    # Asegura la existencia del directorio instance/ cuando se usa
    # SQLite en archivo (evita crearlo innecesariamente en :memory:).
    uri = str(app.config.get("SQLALCHEMY_DATABASE_URI", ""))
    if uri.startswith("sqlite:///") and not uri.startswith(
        "sqlite:///:memory:"
    ):
        os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)

    # Adaptadores concretos de persistencia y seguridad (C4–C11).
    repositorio_empleados = RepositorioEmpleadosRegistroSQLAlchemy()
    repositorio_usuarios = RepositorioUsuariosSQLAlchemy()
    repositorio_acciones = RepositorioAccionesSQLAlchemy()
    repositorio_factos = RepositorioFactosSQLAlchemy()
    repositorio_marcajes = RepositorioMarcajesSQLAlchemy()
    repositorio_solicitudes = RepositorioSolicitudesMarcajeSQLAlchemy()
    proyector_eventos = ProyectorEventosJornada(
        repositorio_marcajes=repositorio_marcajes,
        repositorio_solicitudes=repositorio_solicitudes,
    )
    hasher = HasherWerkzeug()

    # Reglas y calculador puro de jornada poblados desde settings.py.
    regla_jornada = ReglaJornada(
        timezone=app.config["TIMEZONE"],
        hora_entrada_base=app.config["HORA_ENTRADA_BASE"],
        tolerancia_minutos=app.config["TOLERANCIA_MINUTOS"],
        dias_habiles=app.config["DIAS_HABILES"],
        cortes_quincenales=app.config["CORTES_QUINCENALES"],
    )
    calculador_jornada = CalculadorJornada(regla=regla_jornada)

    # Casos de uso puros para auth, contacto, cuentas, marcajes y solicitudes (C5–C11).
    autorizacion = AutorizacionJerarquia(
        repositorio_empleados=repositorio_empleados,
    )
    registrar_intento_login = RegistrarIntentoLogin(
        repositorio_acciones=repositorio_acciones,
        repositorio_factos=repositorio_factos,
    )
    login = Login(
        repositorio_empleados=repositorio_empleados,
        repositorio_usuarios=repositorio_usuarios,
        repositorio_acciones=repositorio_acciones,
        repositorio_factos=repositorio_factos,
        hasher=hasher,
        registrar_intento_login=registrar_intento_login,
    )
    logout = Logout(
        repositorio_empleados=repositorio_empleados,
        repositorio_usuarios=repositorio_usuarios,
        repositorio_acciones=repositorio_acciones,
        repositorio_factos=repositorio_factos,
    )
    crear_cuenta = CrearCuenta(
        repositorio_empleados=repositorio_empleados,
        repositorio_usuarios=repositorio_usuarios,
        repositorio_acciones=repositorio_acciones,
        repositorio_factos=repositorio_factos,
        hasher=hasher,
    )
    solicitar_contacto = SolicitarContactoTI(
        repositorio_empleados=repositorio_empleados,
        repositorio_acciones=repositorio_acciones,
        repositorio_factos=repositorio_factos,
    )
    registrar_marcaje = RegistrarMarcaje(
        repositorio_empleados=repositorio_empleados,
        repositorio_marcajes=repositorio_marcajes,
        repositorio_acciones=repositorio_acciones,
        repositorio_factos=repositorio_factos,
        debounce_segundos=app.config["DEBOUNCE_SEGUNDOS"],
        timezone=app.config["TIMEZONE"],
        obtener_eventos_dia=proyector_eventos.obtener_eventos_dia,
    )
    solicitar_correccion = SolicitarCorreccion(
        repositorio_empleados=repositorio_empleados,
        repositorio_marcajes=repositorio_marcajes,
        repositorio_solicitudes=repositorio_solicitudes,
        repositorio_acciones=repositorio_acciones,
        repositorio_factos=repositorio_factos,
        timezone=app.config["TIMEZONE"],
    )
    aprobar_solicitud = AprobarSolicitud(
        repositorio_empleados=repositorio_empleados,
        repositorio_marcajes=repositorio_marcajes,
        repositorio_solicitudes=repositorio_solicitudes,
        repositorio_acciones=repositorio_acciones,
        repositorio_factos=repositorio_factos,
        timezone=app.config["TIMEZONE"],
    )
    rechazar_solicitud = RechazarSolicitud(
        repositorio_empleados=repositorio_empleados,
        repositorio_solicitudes=repositorio_solicitudes,
        repositorio_acciones=repositorio_acciones,
        repositorio_factos=repositorio_factos,
    )

    web_equipo = crear_blueprint_equipo(
        autorizacion=autorizacion,
        repositorio_usuarios=repositorio_usuarios,
        repositorio_solicitudes=repositorio_solicitudes,
        proyector_eventos=proyector_eventos,
        registrar_marcaje=registrar_marcaje,
        crear_cuenta=crear_cuenta,
        calculador_jornada=calculador_jornada,
    )
    web = crear_blueprint_web(
        login=login,
        logout=logout,
        solicitar_contacto=solicitar_contacto,
        autorizacion=autorizacion,
        repositorio_empleados=repositorio_empleados,
        repositorio_usuarios=repositorio_usuarios,
        repositorio_marcajes=repositorio_marcajes,
        repositorio_solicitudes=repositorio_solicitudes,
        proyector_eventos=proyector_eventos,
        registrar_marcaje=registrar_marcaje,
        solicitar_correccion=solicitar_correccion,
        aprobar_solicitud=aprobar_solicitud,
        rechazar_solicitud=rechazar_solicitud,
        calculador_jornada=calculador_jornada,
    )

    # Registrar web_equipo antes de web asegura que su verificación CSRF
    # en before_app_request se ejecute antes de la revalidación de sesión.
    app.register_blueprint(web_equipo)
    app.register_blueprint(web)

    # Habilita PRAGMA foreign_keys = ON, crea las tablas definitivas,
    # instala los triggers append-only de Factos/Marcajes y ejecuta seeds.
    with app.app_context():
        configurar_sqlite_foreign_keys(db.engine)
        db.create_all()
        configurar_triggers_sqlite(db.engine)

        if app.config.get("SEED_CATALOGO_ENABLED", True):
            seed_acciones()

        if app.config.get("SEED_DEV_ENABLED", False):
            raw_password = app.config.get("DEV_SEED_PASSWORD")
            if not isinstance(raw_password, str) or not raw_password.strip():
                raise ValueError(
                    "DEV_SEED_PASSWORD debe configurarse con texto no vacío "
                    "cuando SEED_DEV_ENABLED está activo."
                )
            seed_desarrollo(raw_password)

    return app
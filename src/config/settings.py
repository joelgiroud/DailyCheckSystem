"""
Configuraciones disponibles para los distintos entornos del proyecto.

Este módulo solo define valores de configuración. No crea una
aplicación Flask ni inicializa extensiones.
"""

from datetime import time
import os

DEFAULT_DEV_SECRET_KEY = "dev-check-change-me"
DEFAULT_TEST_SECRET_KEY = "test-secret-key"
CLAVES_INSEGURAS_PRODUCCION: frozenset[str] = frozenset(
    {
        DEFAULT_DEV_SECRET_KEY,
        DEFAULT_TEST_SECRET_KEY,
    }
)


class Config:
    """
    Configuración base compartida por los distintos entornos.
    """

    # None indica que create_app() debe leer SECRET_KEY del entorno y
    # fallar explícitamente si DEBUG y TESTING están desactivados.
    SECRET_KEY: str | None = None

    # Banderas seguras de la cookie de sesión firmada.
    # SESSION_COOKIE_SECURE=None permite resolverla dinámicamente desde
    # la variable de entorno SESSION_COOKIE_SECURE en create_app()
    # (valor por defecto: False en entorno local/HTTP).
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"
    SESSION_COOKIE_SECURE: bool | None = None

    # En Flask-SQLAlchemy, esta URI relativa se resuelve respecto del
    # directorio instance de Flask. La ubicación efectiva es:
    # instance/database.db
    SQLALCHEMY_DATABASE_URI = "sqlite:///database.db"

    # Desactiva el seguimiento adicional de objetos de Flask-SQLAlchemy
    # que no se necesita en este proyecto y añade consumo innecesario.
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Control explícito de seeds idempotentes al iniciar create_app().
    # El seed de datos ficticios de desarrollo permanece desactivado
    # por defecto para no contaminar pruebas ni futuros entornos reales.
    SEED_CATALOGO_ENABLED: bool = True
    SEED_DEV_ENABLED: bool = False

    # Constantes provisionales del MVP (antes de turnos versionados).
    TIMEZONE: str = "America/Mexico_City"
    HORA_ENTRADA_BASE: time = time(9, 0)
    TOLERANCIA_MINUTOS: int = 15
    # 0 = lunes ... 4 = viernes (convención de datetime.weekday()).
    DIAS_HABILES: tuple[int, ...] = (0, 1, 2, 3, 4)
    # None representa el último día natural del mes.
    CORTES_QUINCENALES: tuple[tuple[int, int | None], ...] = (
        (1, 15),
        (16, None),
    )
    DEBOUNCE_SEGUNDOS: int = 60


# Para desarrollo local
class DevelopmentConfig(Config):
    DEBUG = True
    SEED_DEV_ENABLED = True
    # Contraseña exclusivamente para usuarios ficticios de desarrollo.
    # Puede sobrescribirse mediante variable de entorno; si queda vacía,
    # el seed falla explícitamente para evitar cuentas sin credencial.
    DEV_SEED_PASSWORD = os.environ.get(
        "CHECK_DEV_SEED_PASSWORD",
        "CheckDev2026!",
    )


# Para pruebas automatizadas
class TestingConfig(Config):
    TESTING = True
    SECRET_KEY = DEFAULT_TEST_SECRET_KEY
    SESSION_COOKIE_SECURE = False
    # Crea una base SQLite temporal en memoria. Sus datos existen
    # únicamente mientras permanezca abierta la conexión utilizada
    # por la prueba.
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SEED_CATALOGO_ENABLED = True
    SEED_DEV_ENABLED = False
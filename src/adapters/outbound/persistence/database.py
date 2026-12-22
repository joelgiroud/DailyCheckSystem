"""
Define la extensión Flask-SQLAlchemy utilizada por los adaptadores
de persistencia, tipos SQLite reutilizables y la activación de FKs.

La extensión se declara sin una aplicación concreta para permitir
que la factoría create_app() decida con qué instancia de Flask y qué
configuración debe inicializarse.
"""

from datetime import datetime, timezone
import sqlite3

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import String, event
from sqlalchemy.engine import Dialect, Engine
from sqlalchemy.types import TypeDecorator

# SQLite trim(x) sin 2.º argumento solo recorta espacio (ASCII 32);
# incluir HT, LF, VT, FF, CR y espacio cubre whitespace ASCII completo.
SQLITE_WHITESPACE = "char(9, 10, 11, 12, 13, 32)"

# La asociación con Flask ocurre posteriormente mediante:
# db.init_app(app)
db = SQLAlchemy()


class UTCDateTime(TypeDecorator):
    """
    Almacena fechas/horas en SQLite preservando zona horaria UTC real.

    SQLAlchemy DateTime(timezone=True) devuelve datetimes naive al leer
    desde SQLite. Este tipo rechaza valores naive, normaliza a UTC en
    formato ISO-8601 ordenable (32 caracteres) y reconstruye siempre un
    datetime aware con tzinfo=timezone.utc.
    """

    impl = String(32)
    cache_ok = True

    def process_bind_param(
        self,
        value: datetime | None,
        dialect: Dialect,
    ) -> str | None:
        """Valida, convierte a UTC y serializa a ISO-8601 fijo."""
        if value is None:
            return None

        if not isinstance(value, datetime):
            raise TypeError("UTCDateTime requiere una instancia de datetime.")

        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(
                "UTCDateTime requiere un datetime con zona horaria (aware)."
            )

        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")

    def process_result_value(
        self,
        value: str | datetime | None,
        dialect: Dialect,
    ) -> datetime | None:
        """Deserializa desde ISO-8601 o datetime asegurando tzinfo UTC."""
        if value is None:
            return None

        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, str):
            parsed = datetime.fromisoformat(value)
        else:
            raise TypeError(
                "UTCDateTime solo deserializa cadenas ISO-8601 o datetime."
            )

        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(
                "El valor almacenado en UTCDateTime carece de zona horaria."
            )

        return parsed.astimezone(timezone.utc)


def _activar_foreign_keys_sqlite(
    dbapi_connection: object,
    _connection_record: object,
) -> None:
    """Ejecuta PRAGMA foreign_keys = ON al abrir cada conexión SQLite."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.close()


def configurar_sqlite_foreign_keys(engine: Engine) -> None:
    """
    Registra el listener de SQLAlchemy que habilita llaves foráneas
    en cada nueva conexión SQLite del engine indicado.

    Es idempotente sobre el mismo engine e inocuo para otros motores.
    """
    if engine.dialect.name != "sqlite":
        return

    if not event.contains(engine, "connect", _activar_foreign_keys_sqlite):
        event.listen(engine, "connect", _activar_foreign_keys_sqlite)
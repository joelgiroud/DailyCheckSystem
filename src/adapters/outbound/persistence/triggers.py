"""
Triggers SQLite que garantizan la inmutabilidad (append-only) de Factos
y Marcajes.

Cada trigger se instala de forma idempotente tanto sobre bases ya
existentes como mediante un listener after_create en cada tabla
(para cubrir recreaciones con db.drop_all() / db.create_all()).
"""

from sqlalchemy import event, inspect
from sqlalchemy.engine import Connection, Engine

from src.adapters.outbound.persistence.auditoria_models import FactoModel
from src.adapters.outbound.persistence.marcajes_models import MarcajeModel

TRIGGER_FACTOS_NO_UPDATE = "trg_factos_no_update"
TRIGGER_FACTOS_NO_DELETE = "trg_factos_no_delete"

TRIGGER_MARCAJES_NO_UPDATE = "trg_marcajes_no_update"
TRIGGER_MARCAJES_NO_DELETE = "trg_marcajes_no_delete"

FACTOS_TRIGGER_DDL: tuple[str, ...] = (
    (
        f"CREATE TRIGGER IF NOT EXISTS {TRIGGER_FACTOS_NO_UPDATE} "
        'BEFORE UPDATE ON "Factos" '
        "BEGIN "
        "SELECT RAISE(ABORT, 'Factos es append-only: UPDATE prohibido'); "
        "END"
    ),
    (
        f"CREATE TRIGGER IF NOT EXISTS {TRIGGER_FACTOS_NO_DELETE} "
        'BEFORE DELETE ON "Factos" '
        "BEGIN "
        "SELECT RAISE(ABORT, 'Factos es append-only: DELETE prohibido'); "
        "END"
    ),
)

MARCAJES_TRIGGER_DDL: tuple[str, ...] = (
    (
        f"CREATE TRIGGER IF NOT EXISTS {TRIGGER_MARCAJES_NO_UPDATE} "
        'BEFORE UPDATE ON "Marcajes" '
        "BEGIN "
        "SELECT RAISE(ABORT, 'Marcajes es append-only: UPDATE prohibido'); "
        "END"
    ),
    (
        f"CREATE TRIGGER IF NOT EXISTS {TRIGGER_MARCAJES_NO_DELETE} "
        'BEFORE DELETE ON "Marcajes" '
        "BEGIN "
        "SELECT RAISE(ABORT, 'Marcajes es append-only: DELETE prohibido'); "
        "END"
    ),
)


def _ejecutar_ddl_triggers(
    connection: Connection,
    sentencias: tuple[str, ...],
) -> None:
    """Ejecuta un bloque de DDL idempotente sobre una conexión SQLite."""
    if connection.dialect.name != "sqlite":
        return

    for sentencia in sentencias:
        connection.exec_driver_sql(sentencia)


def _ejecutar_triggers_factos(connection: Connection) -> None:
    """Ejecuta el DDL idempotente de los triggers de Factos en SQLite."""
    _ejecutar_ddl_triggers(connection, FACTOS_TRIGGER_DDL)


def _ejecutar_triggers_marcajes(connection: Connection) -> None:
    """Ejecuta el DDL idempotente de los triggers de Marcajes en SQLite."""
    _ejecutar_ddl_triggers(connection, MARCAJES_TRIGGER_DDL)


def _crear_triggers_factos(
    _target: object,
    connection: Connection,
    **_kwargs: object,
) -> None:
    """Callback after_create que crea los triggers de Factos en SQLite."""
    _ejecutar_triggers_factos(connection)


def _crear_triggers_marcajes(
    _target: object,
    connection: Connection,
    **_kwargs: object,
) -> None:
    """Callback after_create que crea los triggers de Marcajes en SQLite."""
    _ejecutar_triggers_marcajes(connection)


def configurar_triggers_sqlite(engine: Engine) -> None:
    """
    Registra los listeners after_create de Factos y Marcajes y aplica de
    inmediato los triggers si las tablas ya existen en la base SQLite.

    Es idempotente sobre el mismo engine e inocuo para otros motores.
    """
    if engine.dialect.name != "sqlite":
        return

    tabla_factos = FactoModel.__table__
    if not event.contains(tabla_factos, "after_create", _crear_triggers_factos):
        event.listen(tabla_factos, "after_create", _crear_triggers_factos)

    tabla_marcajes = MarcajeModel.__table__
    if not event.contains(
        tabla_marcajes,
        "after_create",
        _crear_triggers_marcajes,
    ):
        event.listen(tabla_marcajes, "after_create", _crear_triggers_marcajes)

    inspector = inspect(engine)
    aplicar_factos = inspector.has_table(FactoModel.__tablename__)
    aplicar_marcajes = inspector.has_table(MarcajeModel.__tablename__)

    if aplicar_factos or aplicar_marcajes:
        with engine.begin() as connection:
            if aplicar_factos:
                _ejecutar_triggers_factos(connection)
            if aplicar_marcajes:
                _ejecutar_triggers_marcajes(connection)
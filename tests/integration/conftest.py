"""
Fixtures compartidos para las pruebas de integración de Check.

Se mantienen aislados en tests/integration/ para que tests/unit/ no
importe Flask ni SQLAlchemy de forma indirecta.
"""

from collections.abc import Generator

import pytest
from flask import Flask
from flask.testing import FlaskClient

from src.adapters.outbound.persistence.database import db
from src.bootstrap import create_app
from src.config.settings import TestingConfig


@pytest.fixture
def app() -> Generator[Flask, None, None]:
    """Crea una aplicación aislada con SQLite en memoria por prueba."""
    flask_app = create_app(TestingConfig)

    yield flask_app

    with flask_app.app_context():
        db.session.remove()
        with db.engine.connect() as connection:
            if connection.dialect.name == "sqlite":
                # SQLite ignora PRAGMA foreign_keys = OFF dentro de una
                # transacción y falla al hacer DROP TABLE sobre tablas
                # autorreferenciadas con filas (Empleados.boss_id).
                autocommit_conn = connection.execution_options(
                    isolation_level="AUTOCOMMIT"
                )
                autocommit_conn.exec_driver_sql("PRAGMA foreign_keys = OFF")
                try:
                    db.metadata.drop_all(bind=autocommit_conn)
                finally:
                    autocommit_conn.exec_driver_sql("PRAGMA foreign_keys = ON")
            else:
                db.drop_all()
        db.engine.dispose()


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    """Devuelve el cliente HTTP de prueba asociado a la aplicación."""
    return app.test_client()
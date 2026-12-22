"""
Pruebas de integración SQLite del núcleo de Marcajes (C7):
esquema, índice compuesto, FKs RESTRICT, CHECK constraints (GLOB y
SQLITE_WHITESPACE), UTCDateTime, triggers append-only, errores.py,
repositorio SQLAlchemy y flujo completo con RegistrarMarcaje.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from src.adapters.outbound.persistence.auditoria_models import FactoModel
from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.errores import (
    manejar_errores_persistencia,
)
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,
    UsuarioModel,
)
from src.adapters.outbound.persistence.marcajes_models import MarcajeModel
from src.adapters.outbound.persistence.repositorio_auditoria_sqlalchemy import (
    RepositorioAccionesSQLAlchemy,
    RepositorioFactosSQLAlchemy,
)
from src.adapters.outbound.persistence.repositorio_identidad_sqlalchemy import (
    RepositorioEmpleadosRegistroSQLAlchemy,
)
from src.adapters.outbound.persistence.repositorio_marcajes_sqlalchemy import (
    RepositorioMarcajesSQLAlchemy,
)
from src.adapters.outbound.persistence.seed import seed_desarrollo
from src.adapters.outbound.persistence.triggers import (
    TRIGGER_FACTOS_NO_DELETE,
    TRIGGER_FACTOS_NO_UPDATE,
    TRIGGER_MARCAJES_NO_DELETE,
    TRIGGER_MARCAJES_NO_UPDATE,
    configurar_triggers_sqlite,
)
from src.application.exceptions import (
    AuditoriaMarcajeIncompletaError,
    ErrorPersistencia,
    MarcajeDuplicadoRecienteError,
    OperacionNoPermitidaError,
    ReferenciaInexistenteError,
    SecuenciaMarcajeInvalidaError,
)
from src.application.use_cases.registrar_marcaje import RegistrarMarcaje
from src.bootstrap import create_app
from src.config.settings import TestingConfig
from src.domain.acciones import AccionId
from src.domain.marcaje import TIPO_ENTRADA, TIPO_SALIDA, Marcaje

_PASSWORD_DEV = "ClaveDev2026!"
_ZONA_CDMX = ZoneInfo("America/Mexico_City")
_BASE_CDMX = datetime(2026, 12, 21, 9, 0, 0, tzinfo=_ZONA_CDMX)
_BASE_UTC = _BASE_CDMX.astimezone(timezone.utc)


def _triggers_tabla(tabla: str) -> set[str]:
    filas = db.session.execute(
        text(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'trigger' AND tbl_name = :tabla"
        ),
        {"tabla": tabla},
    ).scalars().all()
    return set(filas)


def _poblar_empleados() -> None:
    seed_desarrollo(_PASSWORD_DEV)


def _no_filtra_detalles_internos(mensaje: str) -> None:
    prohibidos = (
        "trg_marcajes",
        "raise(abort",
        "sqlite",
        "select ",
        "update ",
        "delete ",
        "m_emp",
        "m_by",
        "m_type",
        "m_time",
        "m_id",
        "foreign key",
    )
    texto = mensaje.lower()
    for token in prohibidos:
        assert token not in texto, f"Fuga interna '{token}' en: {mensaje}"


def test_esquema_marcajes_columnas_indice_y_fks_restrict(app: Flask) -> None:
    with app.app_context():
        inspector = inspect(db.engine)
        columnas = {col["name"] for col in inspector.get_columns("Marcajes")}
        assert columnas == {"m_id", "m_emp", "m_by", "m_type", "m_time"}
        assert "m_corrected" not in columnas
        assert "fecha_local" not in columnas

        indices = {
            idx["name"]: idx["column_names"]
            for idx in inspector.get_indexes("Marcajes")
        }
        assert indices["ix_marcajes_emp_time_id"] == [
            "m_emp",
            "m_time",
            "m_id",
        ]
        assert not any("m_type" in cols for cols in indices.values())

        fks = db.session.execute(
            text('PRAGMA foreign_key_list("Marcajes")')
        ).mappings().all()
        fks_por_columna = {fila["from"]: fila for fila in fks}
        assert set(fks_por_columna) == {"m_emp", "m_by"}
        for col in ("m_emp", "m_by"):
            assert fks_por_columna[col]["table"] == "Empleados"
            assert fks_por_columna[col]["to"] == "emp_num"
            assert fks_por_columna[col]["on_delete"] == "RESTRICT"
            assert fks_por_columna[col]["on_update"] == "RESTRICT"

        _poblar_empleados()
        db.session.add(
            MarcajeModel(
                m_emp="E003",
                m_by="E002",
                m_type=TIPO_ENTRADA,
                m_time=_BASE_UTC,
            )
        )
        db.session.commit()

        # DELETE y UPDATE sobre Empleados referenciados fallan por RESTRICT.
        for sql in (
            "DELETE FROM Empleados WHERE emp_num = 'E003'",
            "UPDATE Empleados SET emp_num = 'E033' WHERE emp_num = 'E003'",
            "DELETE FROM Empleados WHERE emp_num = 'E002'",
            "UPDATE Empleados SET emp_num = 'E022' WHERE emp_num = 'E002'",
        ):
            with pytest.raises(IntegrityError):
                db.session.execute(text(sql))
                db.session.commit()
            db.session.rollback()


def test_marcajes_checks_glob_whitespace_y_utcdatetime(app: Flask) -> None:
    with app.app_context():
        _poblar_empleados()

        # Tipos futuros válidos se aceptan en DB.
        for tipo_valido in (
            "entrada",
            "salida",
            "comida_inicio",
            "comida_fin",
            "a" * 50,
        ):
            db.session.add(
                MarcajeModel(
                    m_emp="E003",
                    m_by="E003",
                    m_type=tipo_valido,
                    m_time=_BASE_UTC,
                )
            )
        db.session.commit()

        # CHECKs de m_type (GLOB + SQLITE_WHITESPACE + longitud).
        for tipo_invalido in (
            "",
            "   ",
            "\t\n",
            " entrada",
            "entrada ",
            "Entrada",
            "comida-inicio",
            "1entrada",
            "_entrada",
            "a" * 51,
        ):
            with pytest.raises(IntegrityError) as exc_info:
                db.session.execute(
                    text(
                        'INSERT INTO "Marcajes" (m_emp, m_by, m_type, m_time) '
                        "VALUES ('E003', 'E003', :m_type, :m_time)"
                    ),
                    {
                        "m_type": tipo_invalido,
                        "m_time": _BASE_UTC.isoformat(timespec="microseconds"),
                    },
                )
                db.session.commit()
            assert "check constraint failed" in str(exc_info.value.orig).lower()
            db.session.rollback()

        # CHECKs de m_emp, m_by y m_time.
        for sql in (
            'INSERT INTO "Marcajes" (m_emp, m_by, m_type, m_time) '
            "VALUES ('e003', 'E003', 'entrada', '2026-12-21T15:00:00.000000+00:00')",
            'INSERT INTO "Marcajes" (m_emp, m_by, m_type, m_time) '
            "VALUES (' E003', 'E003', 'entrada', '2026-12-21T15:00:00.000000+00:00')",
            'INSERT INTO "Marcajes" (m_emp, m_by, m_type, m_time) '
            "VALUES ('E003', '   ', 'entrada', '2026-12-21T15:00:00.000000+00:00')",
            'INSERT INTO "Marcajes" (m_emp, m_by, m_type, m_time) '
            "VALUES ('E003', 'e003', 'entrada', '2026-12-21T15:00:00.000000+00:00')",
            'INSERT INTO "Marcajes" (m_emp, m_by, m_type, m_time) '
            "VALUES ('E003', 'E003', 'entrada', char(9, 10, 32))",
        ):
            with pytest.raises(IntegrityError) as exc_info:
                db.session.execute(text(sql))
                db.session.commit()
            assert "check constraint failed" in str(exc_info.value.orig).lower()
            db.session.rollback()

        # UTCDateTime: rechaza naive/no-datetime y normaliza CDMX -> UTC.
        repo = RepositorioMarcajesSQLAlchemy()
        with pytest.raises(ValueError):
            with manejar_errores_persistencia():
                db.session.add(
                    MarcajeModel(
                        m_emp="E003",
                        m_by="E003",
                        m_type=TIPO_ENTRADA,
                        m_time=datetime(2026, 12, 21, 9, 0, 0),
                    )
                )
                db.session.commit()
        with pytest.raises(TypeError):
            with manejar_errores_persistencia():
                db.session.add(
                    MarcajeModel(
                        m_emp="E003",
                        m_by="E003",
                        m_type=TIPO_ENTRADA,
                        m_time="no-es-datetime",  # type: ignore[arg-type]
                    )
                )
                db.session.commit()

        guardado = repo.registrar(
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=_BASE_CDMX,
            )
        )
        assert guardado.m_time == _BASE_UTC
        assert guardado.m_time.tzinfo == timezone.utc


def test_triggers_marcajes_errores_idempotencia_y_drop_create(
    app: Flask,
) -> None:
    with app.app_context():
        _poblar_empleados()
        assert {
            TRIGGER_MARCAJES_NO_UPDATE,
            TRIGGER_MARCAJES_NO_DELETE,
        }.issubset(_triggers_tabla("Marcajes"))

        modelo = MarcajeModel(
            m_emp="E003",
            m_by="E003",
            m_type=TIPO_ENTRADA,
            m_time=_BASE_UTC,
        )
        db.session.add(modelo)
        db.session.commit()
        m_id = modelo.m_id

        # Bloqueo ORM y traducción vía errores.py sin filtrar detalles.
        with pytest.raises(OperacionNoPermitidaError) as exc_upd:
            with manejar_errores_persistencia():
                modelo.m_type = TIPO_SALIDA
                db.session.commit()
        _no_filtra_detalles_internos(str(exc_upd.value))

        # Bloqueo SQL crudo (UPDATE y DELETE).
        for sql in (
            f'UPDATE "Marcajes" SET m_type = \'salida\' WHERE m_id = {m_id}',
            f'DELETE FROM "Marcajes" WHERE m_id = {m_id}',
        ):
            with pytest.raises(OperacionNoPermitidaError) as exc_raw:
                with manejar_errores_persistencia():
                    db.session.execute(text(sql))
                    db.session.commit()
            _no_filtra_detalles_internos(str(exc_raw.value))

        # Sesión sigue usable tras rollback().
        assert db.session.get(MarcajeModel, m_id) is not None

        # Llamadas repetidas son idempotentes.
        configurar_triggers_sqlite(db.engine)
        configurar_triggers_sqlite(db.engine)

        # Recreación con drop_all() / create_all() restaura triggers.
        db.session.remove()
        with db.engine.connect() as connection:
            autocommit_conn = connection.execution_options(
                isolation_level="AUTOCOMMIT"
            )
            autocommit_conn.exec_driver_sql("PRAGMA foreign_keys = OFF")
            try:
                db.metadata.drop_all(bind=autocommit_conn)
            finally:
                autocommit_conn.exec_driver_sql("PRAGMA foreign_keys = ON")
        db.create_all()

        assert {
            TRIGGER_FACTOS_NO_UPDATE,
            TRIGGER_FACTOS_NO_DELETE,
        }.issubset(_triggers_tabla("Factos"))
        assert {
            TRIGGER_MARCAJES_NO_UPDATE,
            TRIGGER_MARCAJES_NO_DELETE,
        }.issubset(_triggers_tabla("Marcajes"))


def test_repositorio_marcajes_append_only_orden_y_errores(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = RepositorioMarcajesSQLAlchemy()
    for nombre in dir(repo):
        assert not any(
            p in nombre.lower()
            for p in ("update", "actualizar", "delete", "eliminar", "borrar")
        )

    with app.app_context():
        _poblar_empleados()

        with pytest.raises(ValueError):
            repo.registrar(
                Marcaje(
                    m_id=5,
                    m_emp="E003",
                    m_by="E003",
                    m_type=TIPO_ENTRADA,
                    m_time=_BASE_UTC,
                )
            )

        # FK inexistente traducida a ReferenciaInexistenteError.
        with pytest.raises(ReferenciaInexistenteError) as exc_fk:
            repo.registrar(
                Marcaje(
                    m_emp="E999",
                    m_by="E003",
                    m_type=TIPO_ENTRADA,
                    m_time=_BASE_UTC,
                )
            )
        _no_filtra_detalles_internos(str(exc_fk.value))

        # Desempate determinista con mismo m_time.
        m1 = repo.registrar(
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_ENTRADA,
                m_time=_BASE_UTC,
            )
        )
        m2 = repo.registrar(
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type="comida_inicio",
                m_time=_BASE_UTC,
            )
        )
        fin_exacto = _BASE_UTC + timedelta(hours=8)
        m3 = repo.registrar(
            Marcaje(
                m_emp="E003",
                m_by="E003",
                m_type=TIPO_SALIDA,
                m_time=fin_exacto,
            )
        )

        assert repo.obtener_por_id(m1.m_id or 0) == m1
        assert repo.obtener_por_id(9999) is None
        assert repo.obtener_ultimo_por_empleado("e003") == m3
        assert (
            repo.obtener_ultimo_por_empleado("E003", m_type=TIPO_ENTRADA) == m1
        )

        # Rango semiabierto [desde_utc, hasta_utc): excluye fin_exacto.
        en_rango = repo.listar_por_empleado_en_rango(
            "E003",
            _BASE_UTC,
            fin_exacto,
        )
        assert [m.m_id for m in en_rango] == [m1.m_id, m2.m_id]

        # Validaciones de rango.
        with pytest.raises(ValueError):
            repo.listar_por_empleado_en_rango("E003", _BASE_UTC, _BASE_UTC)
        with pytest.raises(ValueError):
            repo.listar_por_empleado_en_rango(
                "E003",
                datetime(2026, 12, 21, 9, 0),
                fin_exacto,
            )

        # Error SQLAlchemy genérico hace rollback y no filtra detalles.
        def _fallar_commit() -> None:
            raise SQLAlchemyError("INTERNAL TABLE Marcajes BOOM")

        monkeypatch.setattr(db.session, "commit", _fallar_commit)
        with pytest.raises(ErrorPersistencia) as exc_db:
            repo.registrar(
                Marcaje(
                    m_emp="E004",
                    m_by="E004",
                    m_type=TIPO_ENTRADA,
                    m_time=_BASE_UTC,
                )
            )
        _no_filtra_detalles_internos(str(exc_db.value))
        monkeypatch.undo()
        assert repo.obtener_por_id(m1.m_id or 0) == m1


def test_flujo_registrar_marcaje_sqlite_y_fallo_parcial_factos(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with app.app_context():
        _poblar_empleados()
        repo_emp = RepositorioEmpleadosRegistroSQLAlchemy()
        repo_marcajes = RepositorioMarcajesSQLAlchemy()
        repo_acc = RepositorioAccionesSQLAlchemy()
        repo_factos = RepositorioFactosSQLAlchemy()

        instante_actual = [_BASE_CDMX]
        caso_uso = RegistrarMarcaje(
            repositorio_empleados=repo_emp,
            repositorio_marcajes=repo_marcajes,
            repositorio_acciones=repo_acc,
            repositorio_factos=repo_factos,
            reloj=lambda: instante_actual[0],
        )

        # Entrada propia -> Marcajes + Factos (acción 3).
        r1 = caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)
        assert r1.accion_id == int(AccionId.REG_ENTR)

        # Doble clic < 60 s cambiando tipo -> antirrebote global.
        instante_actual[0] = _BASE_CDMX + timedelta(seconds=30)
        with pytest.raises(MarcajeDuplicadoRecienteError):
            caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_SALIDA)

        # Salida por supervisor tras > 60 s -> Marcajes + Factos (acción 4).
        instante_actual[0] = _BASE_CDMX + timedelta(hours=8)
        r2 = caso_uso.ejecutar(
            actor_emp_num="E002",
            target_emp_num="E003",
            m_type=TIPO_SALIDA,
        )
        assert r2.accion_id == int(AccionId.REG_EXIT)
        assert r2.por_supervisor is True

        # 3er marcaje en mismo día local -> secuencia inválida.
        instante_actual[0] = _BASE_CDMX + timedelta(hours=9)
        with pytest.raises(SecuenciaMarcajeInvalidaError):
            caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)

        # Fallo parcial en Factos deja Marcajes confirmado en SQLite.
        instante_actual[0] = _BASE_CDMX + timedelta(days=1)

        def _fallar_facto(_facto: object) -> None:
            raise ErrorPersistencia("error simulado en Factos")

        monkeypatch.setattr(repo_factos, "registrar", _fallar_facto)
        with pytest.raises(AuditoriaMarcajeIncompletaError) as exc_parcial:
            caso_uso.ejecutar(actor_emp_num="E003", m_type=TIPO_ENTRADA)

        assert exc_parcial.value.m_id is not None
        assert repo_marcajes.obtener_por_id(exc_parcial.value.m_id) is not None
        factos_e003 = repo_factos.listar(f_affected="E003")
        assert len(factos_e003) == 2


def test_bootstrap_no_destructivo_sobre_db_archivo_preexistente(
    tmp_path: Path,
) -> None:
    ruta_db = tmp_path / "database_pre_c7.db"

    class _ArchivoConfig(TestingConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{ruta_db.as_posix()}"

    app_previa = create_app(_ArchivoConfig)
    try:
        with app_previa.app_context():
            _poblar_empleados()
            db.session.add(
                FactoModel(
                    f_action=int(AccionId.LOGIN),
                    f_by="E001",
                    f_affected="E001",
                    f_time=_BASE_UTC,
                    f_detail='{"origen":"pre_c7"}',
                )
            )
            db.session.commit()
            MarcajeModel.__table__.drop(bind=db.engine)
            assert not inspect(db.engine).has_table("Marcajes")
    finally:
        with app_previa.app_context():
            db.session.remove()
            db.engine.dispose()

    app_actual = create_app(_ArchivoConfig)
    try:
        with app_actual.app_context():
            assert inspect(db.engine).has_table("Marcajes")
            assert {
                TRIGGER_MARCAJES_NO_UPDATE,
                TRIGGER_MARCAJES_NO_DELETE,
            }.issubset(_triggers_tabla("Marcajes"))
            assert db.session.query(EmpleadoRegistroModel).count() == 5
            assert db.session.query(UsuarioModel).count() == 3
            assert db.session.query(FactoModel).count() == 1
    finally:
        with app_actual.app_context():
            db.session.remove()
            db.engine.dispose()
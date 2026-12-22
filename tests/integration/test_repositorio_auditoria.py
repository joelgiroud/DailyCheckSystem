"""
Pruebas de integración para los repositorios SQLAlchemy de Auditoría.

Cubre Acciones (1–11 solo lectura), Factos append-only, triggers SQLite,
UTCDateTime, filtros/orden, CHECK trim endurecido, excepciones tipadas
y rollback() garantizado.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from flask import Flask
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from src.adapters.outbound.persistence.auditoria_models import (
    AccionModel,
    FactoModel,
)
from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.errores import (
    manejar_errores_persistencia,
)
from src.adapters.outbound.persistence.repositorio_auditoria_sqlalchemy import (
    RepositorioAccionesSQLAlchemy,
    RepositorioFactosSQLAlchemy,
)
from src.adapters.outbound.persistence.seed import (
    CATALOGO_ACCIONES,
    seed_desarrollo,
)
from src.adapters.outbound.persistence.triggers import (
    TRIGGER_FACTOS_NO_DELETE,
    TRIGGER_FACTOS_NO_UPDATE,
)
from src.application.exceptions import (
    ErrorPersistencia,
    OperacionNoPermitidaError,
    ReferenciaInexistenteError,
)
from src.application.ports.auditoria import (
    RepositorioAcciones,
    RepositorioFactos,
)
from src.domain.auditoria import Accion, Facto


def _no_filtra_detalles(mensaje: str, prohibidos: tuple[str, ...]) -> None:
    texto = mensaje.lower()
    for termino in prohibidos:
        assert termino.lower() not in texto


def test_acciones_catalogo_completo_y_solo_lectura(app: Flask) -> None:
    """Confirma catálogo 1–11 exacto, casing estricto y ausencia de escritura."""
    with app.app_context():
        repo = RepositorioAccionesSQLAlchemy()
        assert isinstance(repo, RepositorioAcciones)

        for nombre in (
            "guardar",
            "crear",
            "insertar",
            "actualizar",
            "update",
            "eliminar",
            "borrar",
            "delete",
            "registrar",
        ):
            assert not hasattr(RepositorioAcciones, nombre)
            assert not hasattr(repo, nombre)

        listado = repo.listar()
        assert all(isinstance(item, Accion) for item in listado)
        assert [
            (item.acc_ID, item.acc_name, item.acc_desc)
            for item in listado
        ] == list(CATALOGO_ACCIONES)

        accept = repo.obtener_por_id(6)
        assert accept == Accion(
            acc_ID=6,
            acc_name="Accept_corr",
            acc_desc="Aceptar corrección",
        )
        assert repo.obtener_por_id(99) is None

        login_attempt = repo.obtener_por_nombre("  Login_attempt \t")
        assert login_attempt is not None and login_attempt.acc_ID == 11
        assert repo.obtener_por_nombre("login_attempt") is None


def test_acciones_validacion_de_parametros(app: Flask) -> None:
    """Rechaza IDs no positivos/bool y nombres vacíos o excedidos."""
    with app.app_context():
        repo = RepositorioAccionesSQLAlchemy()

        for id_invalido in (0, -2, True):
            with pytest.raises(ValueError):
                repo.obtener_por_id(id_invalido)

        for nombre_invalido in ("", "   ", "a" * 51):
            with pytest.raises(ValueError):
                repo.obtener_por_nombre(nombre_invalido)


def test_factos_es_append_only_sin_metodos_mutables() -> None:
    """Verifica que Factos no expone métodos update ni delete."""
    repo = RepositorioFactosSQLAlchemy()
    assert isinstance(repo, RepositorioFactos)

    for nombre in (
        "update",
        "actualizar",
        "modificar",
        "editar",
        "delete",
        "eliminar",
        "borrar",
        "purge",
    ):
        assert not hasattr(RepositorioFactos, nombre)
        assert not hasattr(repo, nombre)


def test_factos_registrar_nulos_cdmx_a_utc_filtros_y_orden(
    app: Flask,
) -> None:
    """Valida FKs nulas, UTCDateTime CDMX->UTC, orden DESC y filtros."""
    with app.app_context():
        seed_desarrollo("ClaveSeedDev2026!")
        repo = RepositorioFactosSQLAlchemy()

        hora_cdmx = datetime(
            2026,
            12,
            20,
            10,
            0,
            tzinfo=ZoneInfo("America/Mexico_City"),
        )
        f1 = repo.registrar(
            Facto(
                f_action=11,
                f_time=hora_cdmx,
                f_by=None,
                f_affected=None,
                f_detail='{"usr":"desconocido"}',
            )
        )
        assert isinstance(f1, Facto)
        assert f1.f_id is not None and f1.f_id >= 1
        assert f1.f_time == datetime(2026, 12, 20, 16, 0, tzinfo=timezone.utc)
        assert f1.f_time.tzinfo == timezone.utc

        crudo = db.session.execute(
            text('SELECT f_time FROM "Factos" WHERE f_id = :fid'),
            {"fid": f1.f_id},
        ).scalar_one()
        assert len(crudo) == 32 and crudo.endswith("+00:00")

        mismo_instante = datetime(2026, 12, 20, 17, 0, tzinfo=timezone.utc)
        f2 = repo.registrar(
            Facto(
                f_action=9,
                f_time=mismo_instante,
                f_by=None,
                f_affected=None,
                f_detail="No puedo iniciar sesión",
            )
        )
        f3 = repo.registrar(
            Facto(
                f_action=5,
                f_time=mismo_instante,
                f_by=" e001 ",
                f_affected=" e002 ",
                f_detail='{"emp_num":"E002"}',
            )
        )

        assert repo.obtener_por_id(f3.f_id) == f3  # type: ignore[arg-type]
        assert repo.obtener_por_id(9999) is None

        assert [f.f_id for f in repo.listar()] == [f3.f_id, f2.f_id, f1.f_id]
        assert [f.f_id for f in repo.listar(f_action=5)] == [f3.f_id]
        assert [f.f_id for f in repo.listar(f_by=" e001 ")] == [f3.f_id]
        assert [f.f_id for f in repo.listar(f_affected=" e002 ")] == [f3.f_id]
        assert [f.f_id for f in repo.listar(limite=2)] == [f3.f_id, f2.f_id]

        with pytest.raises(ValueError):
            repo.obtener_por_id(0)
        with pytest.raises(ValueError):
            repo.listar(f_action=0)
        with pytest.raises(ValueError):
            repo.listar(f_by="   ")
        with pytest.raises(ValueError):
            repo.listar(limite=0)
        with pytest.raises(ValueError):
            repo.listar(limite=True)
        with pytest.raises(TypeError):
            repo.registrar("no-es-facto")  # type: ignore[arg-type]


def test_factos_fk_inexistentes_traducidas_y_triggers_vigentes(
    app: Flask,
) -> None:
    """Valida ReferenciaInexistenteError, triggers append-only y RESTRICT."""
    with app.app_context():
        seed_desarrollo("ClaveSeedDev2026!")
        repo = RepositorioFactosSQLAlchemy()
        triggers = set(
            db.session.execute(
                text(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'trigger' AND tbl_name = 'Factos'"
                )
            ).scalars().all()
        )
        assert {
            TRIGGER_FACTOS_NO_UPDATE,
            TRIGGER_FACTOS_NO_DELETE,
        }.issubset(triggers)

        terminos = ("sqlite", "foreign key", "factos", "append-only")
        for facto_roto in (
            Facto(f_action=999),
            Facto(f_action=11, f_by="E999"),
            Facto(f_action=11, f_affected="E999"),
        ):
            with pytest.raises(ReferenciaInexistenteError) as exc_fk:
                repo.registrar(facto_roto)
            assert exc_fk.value.__suppress_context__ is True
            _no_filtra_detalles(str(exc_fk.value), terminos)

        valido = repo.registrar(
            Facto(f_action=11, f_by="E001", f_detail="original")
        )

        # UPDATE y DELETE directos bloqueados por triggers SQLite.
        with pytest.raises(IntegrityError):
            db.session.execute(
                text('UPDATE "Factos" SET f_detail = :d WHERE f_id = :fid'),
                {"d": "alterado", "fid": valido.f_id},
            )
            db.session.commit()
        db.session.rollback()

        with pytest.raises(IntegrityError):
            db.session.execute(
                text('DELETE FROM "Factos" WHERE f_id = :fid'),
                {"fid": valido.f_id},
            )
            db.session.commit()
        db.session.rollback()

        # Traducción de triggers a OperacionNoPermitidaError en el adaptador.
        with pytest.raises(OperacionNoPermitidaError) as exc_upd:
            with manejar_errores_persistencia():
                db.session.execute(
                    text('UPDATE "Factos" SET f_detail = :d WHERE f_id = :fid'),
                    {"d": "alterado", "fid": valido.f_id},
                )
                db.session.commit()
        assert exc_upd.value.__suppress_context__ is True
        _no_filtra_detalles(str(exc_upd.value), terminos)

        with pytest.raises(OperacionNoPermitidaError) as exc_del:
            with manejar_errores_persistencia():
                db.session.execute(
                    text('DELETE FROM "Factos" WHERE f_id = :fid'),
                    {"fid": valido.f_id},
                )
                db.session.commit()
        assert exc_del.value.__suppress_context__ is True
        _no_filtra_detalles(str(exc_del.value), terminos)

        # ON DELETE RESTRICT vigente en Empleados y Acciones.
        with pytest.raises(IntegrityError):
            db.session.execute(
                text('DELETE FROM "Empleados" WHERE emp_num = :num'),
                {"num": "E001"},
            )
            db.session.commit()
        db.session.rollback()

        with pytest.raises(IntegrityError):
            db.session.execute(
                text('DELETE FROM "Acciones" WHERE acc_ID = :acc'),
                {"acc": 11},
            )
            db.session.commit()
        db.session.rollback()


def test_auditoria_check_trim_whitespace_endurecido(app: Flask) -> None:
    """Comprueba que Acciones y Factos rechazan whitespace ASCII completo."""
    with app.app_context():
        for valor in ("\t\n", " \t ", "\tTest", "Test\n", "\x0b\x0c"):
            db.session.add(
                AccionModel(
                    acc_ID=90,
                    acc_name=valor,
                    acc_desc="Descripción válida",
                )
            )
            with pytest.raises(IntegrityError):
                db.session.commit()
            db.session.rollback()

            db.session.add(
                AccionModel(
                    acc_ID=91,
                    acc_name="Accion_test",
                    acc_desc=valor,
                )
            )
            with pytest.raises(IntegrityError):
                db.session.commit()
            db.session.rollback()

        for tiempo_invalido in ("\t\n", " \t ", "\x0b\x0c"):
            with pytest.raises(IntegrityError):
                db.session.execute(
                    text(
                        'INSERT INTO "Factos" (f_action, f_time) '
                        "VALUES (:acc, :f_time)"
                    ),
                    {"acc": 11, "f_time": tiempo_invalido},
                )
                db.session.commit()
            db.session.rollback()


def test_factos_error_sqlalchemy_y_utcdatetime_rollback(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valida desempaque de UTCDateTime naive y rollback ante OperationalError."""
    with app.app_context():
        rollback_original = db.session.rollback
        llamadas_rollback = 0

        def _rollback_espia() -> None:
            nonlocal llamadas_rollback
            llamadas_rollback += 1
            rollback_original()

        monkeypatch.setattr(db.session, "rollback", _rollback_espia)

        with pytest.raises(ValueError, match="aware"):
            with manejar_errores_persistencia():
                db.session.add(
                    FactoModel(
                        f_action=11,
                        f_time=datetime(2026, 12, 20, 10, 0),
                        f_detail="naive",
                    )
                )
                db.session.commit()
        assert llamadas_rollback == 1

        llamadas_rollback = 0

        def _commit_falla() -> None:
            raise OperationalError(
                "INSERT INTO Factos SECRET_SQL",
                {},
                Exception("disk full internal detail"),
            )

        monkeypatch.setattr(db.session, "commit", _commit_falla)
        repo = RepositorioFactosSQLAlchemy()

        with pytest.raises(ErrorPersistencia) as exc_info:
            repo.registrar(Facto(f_action=11, f_detail="fallo"))

        assert llamadas_rollback == 1
        assert exc_info.value.__suppress_context__ is True
        _no_filtra_detalles(
            str(exc_info.value),
            ("insert", "factos", "secret_sql", "disk full"),
        )

        monkeypatch.undo()
        assert repo.registrar(Facto(f_action=11, f_detail="ok")).f_id == 1
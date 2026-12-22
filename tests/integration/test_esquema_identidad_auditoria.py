"""
Pruebas de integración del esquema SQLite: Empleados, Usuarios,
Acciones (1–11), Factos, triggers append-only, UTCDateTime, seeds,
retiro de empleados_legacy y PRAGMA foreign_keys = ON idempotente.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask
import pytest
from sqlalchemy import event, inspect, select, text
from sqlalchemy.exc import IntegrityError, StatementError
from werkzeug.security import check_password_hash, generate_password_hash

from src.adapters.outbound.persistence.auditoria_models import (
    AccionModel,
    FactoModel,
)
from src.adapters.outbound.persistence.database import (
    _activar_foreign_keys_sqlite,
    configurar_sqlite_foreign_keys,
    db,
)
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,
    UsuarioModel,
)
from src.adapters.outbound.persistence.seed import (
    CATALOGO_ACCIONES,
    normalizar_emp_num,
    normalizar_usr_name,
    seed_acciones,
    seed_desarrollo,
)
from src.adapters.outbound.persistence.triggers import (
    TRIGGER_FACTOS_NO_DELETE,
    TRIGGER_FACTOS_NO_UPDATE,
    configurar_triggers_sqlite,
)
from src.bootstrap import create_app
from src.config.settings import DevelopmentConfig


def _crear_empleado(
    emp_num: str,
    *,
    emp_reg: str = "MX",
    emp_fname: str = "Laura",
    emp_lname: str = "Mendoza",
    emp_pos: str = "Analista",
    is_active: bool = True,
    boss_id: str | None = None,
) -> EmpleadoRegistroModel:
    return EmpleadoRegistroModel(
        emp_num=emp_num,
        emp_reg=emp_reg,
        emp_fname=emp_fname,
        emp_lname=emp_lname,
        emp_pos=emp_pos,
        is_active=is_active,
        boss_id=boss_id,
    )


def _triggers_factos_actuales() -> set[str]:
    filas = db.session.execute(
        text(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'trigger' AND tbl_name = 'Factos'"
        )
    ).scalars().all()
    return set(filas)


def test_tablas_definitivas_sin_legacy_y_foreign_keys_activas(
    app: Flask,
) -> None:
    """Confirma retiro de empleados_legacy, columnas de Acciones y FKs."""
    with app.app_context():
        tablas = set(inspect(db.engine).get_table_names())
        assert {
            "Empleados",
            "Usuarios",
            "Acciones",
            "Factos",
        }.issubset(tablas)
        assert "empleados_legacy" not in tablas
        assert "empleados" not in tablas
        assert "empleados_legacy" not in db.metadata.tables

        columnas_acciones = [
            col["name"]
            for col in inspect(db.engine).get_columns("Acciones")
        ]
        assert columnas_acciones == ["acc_ID", "acc_name", "acc_desc"]

        fk_activo = db.session.execute(
            text("PRAGMA foreign_keys")
        ).scalar_one()
        assert fk_activo == 1


def test_foreign_keys_activas_idempotentes_y_exigen_integridad(
    app: Flask,
) -> None:
    """Comprueba PRAGMA foreign_keys=1, listener idempotente y FK real."""
    with app.app_context():
        assert (
            db.session.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
        )

        # Llamadas repetidas no deben duplicar el listener ni desactivar FKs.
        configurar_sqlite_foreign_keys(db.engine)
        configurar_sqlite_foreign_keys(db.engine)

        assert event.contains(
            db.engine,
            "connect",
            _activar_foreign_keys_sqlite,
        )
        assert (
            db.session.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
        )

        db.session.execute(
            text("CREATE TABLE padres_fk_test (id INTEGER PRIMARY KEY)")
        )
        db.session.execute(
            text(
                "CREATE TABLE hijos_fk_test ("
                "id INTEGER PRIMARY KEY, "
                "padre_id INTEGER NOT NULL REFERENCES padres_fk_test(id)"
                ")"
            )
        )
        db.session.commit()

        try:
            with pytest.raises(IntegrityError):
                db.session.execute(
                    text("INSERT INTO hijos_fk_test (padre_id) VALUES (999)")
                )
                db.session.commit()
            db.session.rollback()
        finally:
            db.session.execute(text("DROP TABLE IF EXISTS hijos_fk_test"))
            db.session.execute(text("DROP TABLE IF EXISTS padres_fk_test"))
            db.session.commit()


def test_empleados_jerarquia_unicidad_autojefe_y_checks(app: Flask) -> None:
    """Valida jerarquía boss_id, unicidad, autojefe y CHECK constraints."""
    with app.app_context():
        raiz = _crear_empleado("E001", emp_pos="Directora", boss_id=None)
        db.session.add(raiz)
        db.session.commit()
        assert raiz.is_active is True

        subordinado = _crear_empleado("E002", boss_id="E001")
        db.session.add(subordinado)
        db.session.commit()
        assert subordinado.boss_id == "E001"

        # boss_id inexistente.
        db.session.add(_crear_empleado("E003", boss_id="E999"))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        # Autojefe prohibido.
        db.session.add(_crear_empleado("E003", boss_id="E003"))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        # emp_num duplicado.
        db.session.add(_crear_empleado("E001"))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        # Formato inválido en emp_num.
        for emp_num_invalido in ("", "   ", " E004", "e004"):
            db.session.add(_crear_empleado(emp_num_invalido))
            with pytest.raises(IntegrityError):
                db.session.commit()
            db.session.rollback()

        # Campos obligatorios vacíos o solo espacios.
        for kwargs in (
            {"emp_reg": "   "},
            {"emp_fname": ""},
            {"emp_lname": " \t "},
            {"emp_pos": ""},
        ):
            db.session.add(_crear_empleado("E005", **kwargs))
            with pytest.raises(IntegrityError):
                db.session.commit()
            db.session.rollback()


def test_usuarios_fk_unicidad_checks_y_hash_werkzeug(app: Flask) -> None:
    """Valida relación 1:1 con Empleados, unicidad, CHECKs y hash Werkzeug."""
    with app.app_context():
        db.session.add_all([_crear_empleado("E001"), _crear_empleado("E002")])
        db.session.commit()

        # usr_empnum inexistente.
        db.session.add(
            UsuarioModel(
                usr_name="fantasma",
                usr_pwd=generate_password_hash("Clave123!"),
                usr_empnum="E999",
            )
        )
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        # Alta válida con hash verificable.
        usuario = UsuarioModel(
            usr_name="laura.mendoza",
            usr_pwd=generate_password_hash("ClaveSegura123!"),
            usr_empnum="E001",
        )
        db.session.add(usuario)
        db.session.commit()

        assert usuario.usr_pwd != "ClaveSegura123!"
        assert check_password_hash(usuario.usr_pwd, "ClaveSegura123!") is True

        # Segunda cuenta para el mismo empleado (viola 1:1 UNIQUE).
        db.session.add(
            UsuarioModel(
                usr_name="laura.dup",
                usr_pwd=generate_password_hash("OtraClave123!"),
                usr_empnum="E001",
            )
        )
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        # usr_name duplicado.
        db.session.add(
            UsuarioModel(
                usr_name="laura.mendoza",
                usr_pwd=generate_password_hash("OtraClave123!"),
                usr_empnum="E002",
            )
        )
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        # usr_name inválido y usr_pwd vacío.
        for usr_name_invalido in ("", " carlos", "Carlos"):
            db.session.add(
                UsuarioModel(
                    usr_name=usr_name_invalido,
                    usr_pwd=generate_password_hash("Clave123!"),
                    usr_empnum="E002",
                )
            )
            with pytest.raises(IntegrityError):
                db.session.commit()
            db.session.rollback()

        db.session.add(
            UsuarioModel(
                usr_name="carlos.rivera",
                usr_pwd="   ",
                usr_empnum="E002",
            )
        )
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_acciones_catalogo_completo_y_seed_idempotente(app: Flask) -> None:
    """Confirma catálogo 1–11 exacto, idempotencia y CHECK acc_ID >= 1."""
    with app.app_context():
        filas = db.session.execute(
            select(AccionModel).order_by(AccionModel.acc_ID)
        ).scalars().all()
        actuales = [
            (fila.acc_ID, fila.acc_name, fila.acc_desc)
            for fila in filas
        ]
        assert actuales == list(CATALOGO_ACCIONES)
        assert seed_acciones() == 0

        db.session.add(
            AccionModel(
                acc_ID=0,
                acc_name="Invalida",
                acc_desc="ID no positivo",
            )
        )
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_factos_nulabilidad_y_foreign_keys(app: Flask) -> None:
    """Valida inserciones con FKs nulas/pobladas y rechazo de referencias rotas."""
    with app.app_context():
        db.session.add_all([_crear_empleado("E001"), _crear_empleado("E002")])
        db.session.commit()

        f_login = FactoModel(
            f_action=11,
            f_by=None,
            f_affected=None,
            f_detail='{"usr":"desconocido"}',
        )
        f_contacto = FactoModel(
            f_action=9,
            f_by=None,
            f_affected=None,
            f_detail="No puedo iniciar sesión",
        )
        f_cuenta = FactoModel(
            f_action=5,
            f_by="E001",
            f_affected="E002",
            f_detail='{"emp_num":"E002"}',
        )
        db.session.add_all([f_login, f_contacto, f_cuenta])
        db.session.commit()

        assert f_login.f_time.tzinfo == timezone.utc
        assert f_login.f_id is not None

        for kwargs in (
            {"f_action": 999, "f_by": None, "f_affected": None},
            {"f_action": 11, "f_by": "E999", "f_affected": None},
            {"f_action": 11, "f_by": None, "f_affected": "E999"},
        ):
            db.session.add(FactoModel(**kwargs))
            with pytest.raises(IntegrityError):
                db.session.commit()
            db.session.rollback()


def test_factos_triggers_impiden_update_y_delete_orm_y_sql(app: Flask) -> None:
    """Verifica triggers append-only en Factos y ON DELETE RESTRICT."""
    with app.app_context():
        assert {
            TRIGGER_FACTOS_NO_UPDATE,
            TRIGGER_FACTOS_NO_DELETE,
        }.issubset(_triggers_factos_actuales())

        db.session.add(_crear_empleado("E001"))
        db.session.commit()

        facto = FactoModel(
            f_action=11,
            f_by="E001",
            f_affected="E001",
            f_detail="inicial",
        )
        db.session.add(facto)
        db.session.commit()
        facto_id = facto.f_id

        # UPDATE vía ORM.
        facto.f_detail = "alterado_orm"
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        assert db.session.get(FactoModel, facto_id).f_detail == "inicial"

        # UPDATE vía SQL crudo.
        with pytest.raises(IntegrityError):
            db.session.execute(
                text(
                    'UPDATE "Factos" SET f_detail = :d WHERE f_id = :fid'
                ),
                {"d": "alterado_sql", "fid": facto_id},
            )
            db.session.commit()
        db.session.rollback()
        assert db.session.get(FactoModel, facto_id).f_detail == "inicial"

        # DELETE vía ORM.
        facto_actual = db.session.get(FactoModel, facto_id)
        db.session.delete(facto_actual)
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        assert db.session.get(FactoModel, facto_id) is not None

        # DELETE vía SQL crudo.
        with pytest.raises(IntegrityError):
            db.session.execute(
                text('DELETE FROM "Factos" WHERE f_id = :fid'),
                {"fid": facto_id},
            )
            db.session.commit()
        db.session.rollback()
        assert db.session.get(FactoModel, facto_id) is not None

        # ON DELETE RESTRICT impide borrar Empleado y Accion referenciados.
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


def test_triggers_persisten_tras_drop_create_y_llamadas_repetidas(
    app: Flask,
) -> None:
    """Confirma que los triggers se recrean con after_create e idempotencia."""
    with app.app_context():
        configurar_triggers_sqlite(db.engine)
        configurar_triggers_sqlite(db.engine)

        db.drop_all()
        db.create_all()
        assert {
            TRIGGER_FACTOS_NO_UPDATE,
            TRIGGER_FACTOS_NO_DELETE,
        }.issubset(_triggers_factos_actuales())

        seed_acciones()
        facto = FactoModel(f_action=11, f_detail="post_recreate")
        db.session.add(facto)
        db.session.commit()
        facto_id = facto.f_id

        with pytest.raises(IntegrityError):
            db.session.execute(
                text('DELETE FROM "Factos" WHERE f_id = :fid'),
                {"fid": facto_id},
            )
            db.session.commit()
        db.session.rollback()


def test_utc_datetime_rechaza_naive_y_normaliza_cdmx_a_utc(
    app: Flask,
) -> None:
    """Exige datetimes aware y convierte zonas locales a UTC ISO-8601."""
    with app.app_context():
        db.session.add(
            FactoModel(
                f_action=11,
                f_time=datetime(2026, 12, 20, 10, 0),
                f_detail="naive",
            )
        )
        with pytest.raises((ValueError, StatementError)) as exc_info:
            db.session.commit()
        assert (
            isinstance(exc_info.value, ValueError)
            or isinstance(exc_info.value.orig, ValueError)
        )
        db.session.rollback()

        hora_cdmx = datetime(
            2026,
            12,
            20,
            10,
            0,
            tzinfo=ZoneInfo("America/Mexico_City"),
        )
        facto = FactoModel(
            f_action=11,
            f_time=hora_cdmx,
            f_detail="cdmx",
        )
        db.session.add(facto)
        db.session.commit()
        facto_id = facto.f_id

        crudo = db.session.execute(
            text('SELECT f_time FROM "Factos" WHERE f_id = :fid'),
            {"fid": facto_id},
        ).scalar_one()
        assert len(crudo) == 32
        assert crudo.endswith("+00:00")

        db.session.expire_all()
        leido = db.session.get(FactoModel, facto_id)
        assert leido.f_time.tzinfo == timezone.utc
        assert leido.f_time.utcoffset() == timedelta(0)
        assert leido.f_time == datetime(2026, 12, 20, 16, 0, tzinfo=timezone.utc)


def test_testing_config_solo_carga_catalogo_acciones(app: Flask) -> None:
    """TestingConfig carga únicamente Acciones (11) sin poblar datos dev."""
    with app.app_context():
        assert len(
            db.session.execute(select(AccionModel)).scalars().all()
        ) == 11
        assert db.session.execute(
            select(EmpleadoRegistroModel)
        ).scalars().all() == []
        assert db.session.execute(select(UsuarioModel)).scalars().all() == []
        assert db.session.execute(select(FactoModel)).scalars().all() == []


def test_development_config_seed_jerarquia_e_idempotencia_en_archivo(
    tmp_path: Path,
) -> None:
    """Verifica seed dev completo, jerarquía boss_id e idempotencia."""
    db_path = tmp_path / "dev_check.db"
    uri = f"sqlite:///{db_path.as_posix()}"

    class DevTempConfig(DevelopmentConfig):
        SQLALCHEMY_DATABASE_URI = uri
        DEV_SEED_PASSWORD = "SeedPassword123!"

    with pytest.warns(RuntimeWarning, match="SECRET_KEY"):
        app1 = create_app(DevTempConfig)
    with app1.app_context():
        empleados = {
            e.emp_num: e
            for e in db.session.execute(
                select(EmpleadoRegistroModel)
            ).scalars().all()
        }
        usuarios = {
            u.usr_empnum: u
            for u in db.session.execute(select(UsuarioModel)).scalars().all()
        }
        assert len(
            db.session.execute(select(AccionModel)).scalars().all()
        ) == 11
        assert set(empleados) == {"E001", "E002", "E003", "E004", "E005"}
        assert empleados["E001"].boss_id is None
        assert empleados["E002"].boss_id == "E001"
        assert empleados["E003"].boss_id == "E002"
        assert empleados["E004"].boss_id == "E002"
        assert empleados["E005"].boss_id == "E001"
        assert empleados["E005"].is_active is False

        assert set(usuarios) == {"E001", "E002", "E003"}
        assert "E004" not in usuarios
        assert "E005" not in usuarios
        assert usuarios["E001"].usr_name == "laura.mendoza"
        hash_laura = usuarios["E001"].usr_pwd
        assert hash_laura != "SeedPassword123!"
        assert check_password_hash(hash_laura, "SeedPassword123!") is True
        assert db.session.execute(select(FactoModel)).scalars().all() == []

        db.session.remove()
        db.engine.dispose()

    class DevTempConfigV2(DevelopmentConfig):
        SQLALCHEMY_DATABASE_URI = uri
        DEV_SEED_PASSWORD = "OtraPassword456!"

    with pytest.warns(RuntimeWarning, match="SECRET_KEY"):
        app2 = create_app(DevTempConfigV2)
    with app2.app_context():
        assert len(
            db.session.execute(select(AccionModel)).scalars().all()
        ) == 11
        assert len(
            db.session.execute(select(EmpleadoRegistroModel)).scalars().all()
        ) == 5
        assert len(
            db.session.execute(select(UsuarioModel)).scalars().all()
        ) == 3

        laura = db.session.execute(
            select(UsuarioModel).where(UsuarioModel.usr_empnum == "E001")
        ).scalar_one()
        assert laura.usr_pwd == hash_laura
        assert seed_desarrollo("OtraPassword456!") == (0, 0)

        db.session.remove()
        db.engine.dispose()


@pytest.mark.parametrize("password_invalida", ["", "   ", None])
def test_seed_dev_con_password_vacia_falla_explicitamente(
    password_invalida: str | None,
) -> None:
    """Falla de forma explícita si SEED_DEV_ENABLED=True sin password válida."""

    class DevSinPassword(DevelopmentConfig):
        SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
        DEV_SEED_PASSWORD = password_invalida

    with (
        pytest.warns(RuntimeWarning, match="SECRET_KEY"),
        pytest.raises(ValueError, match="DEV_SEED_PASSWORD"),
    ):
        create_app(DevSinPassword)


def test_helpers_normalizacion_emp_num_y_usr_name() -> None:
    """Verifica normalización trim/upper para emp_num y trim/lower para usr_name."""
    assert normalizar_emp_num("  e001 \t") == "E001"
    assert normalizar_usr_name("  Laura.Mendoza \n") == "laura.mendoza"

    for invalido in ("", "   ", "E" * 51):
        with pytest.raises(ValueError):
            normalizar_emp_num(invalido)

    for invalido in ("", "   ", "u" * 81):
        with pytest.raises(ValueError):
            normalizar_usr_name(invalido)
"""
Pruebas de integración para los repositorios SQLAlchemy de Identidad.

Cubre solo lectura en Empleados, consultas de jerarquía boss_id para C5,
alta/consultas 1:1 en Usuarios, excepciones tipadas, rollback() y no
filtración de detalles internos.
"""

from flask import Flask
import pytest
from sqlalchemy.exc import OperationalError
from werkzeug.security import check_password_hash, generate_password_hash

from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.errores import (
    manejar_errores_persistencia,
)
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,
    UsuarioModel,
)
from src.adapters.outbound.persistence.repositorio_identidad_sqlalchemy import (
    RepositorioEmpleadosRegistroSQLAlchemy,
    RepositorioUsuariosSQLAlchemy,
)
from src.adapters.outbound.persistence.seed import seed_desarrollo
from src.application.exceptions import (
    ErrorIntegridadDatos,
    ErrorPersistencia,
    ReferenciaInexistenteError,
    UsuarioEmpleadoDuplicadoError,
    UsuarioNombreDuplicadoError,
)
from src.application.ports.identidad import (
    RepositorioEmpleadosRegistro,
    RepositorioUsuarios,
)
from src.domain.identidad import EmpleadoRegistro, Usuario


def _no_filtra_detalles(mensaje: str, prohibidos: tuple[str, ...]) -> None:
    texto = mensaje.lower()
    for termino in prohibidos:
        assert termino.lower() not in texto


def test_empleados_registro_es_solo_lectura() -> None:
    """Confirma que el puerto y adaptador Empleados no exponen escritura."""
    repo = RepositorioEmpleadosRegistroSQLAlchemy()
    assert isinstance(repo, RepositorioEmpleadosRegistro)

    for nombre in (
        "guardar",
        "crear",
        "insertar",
        "actualizar",
        "update",
        "eliminar",
        "borrar",
        "delete",
    ):
        assert not hasattr(RepositorioEmpleadosRegistro, nombre)
        assert not hasattr(repo, nombre)


def test_empleados_obtener_listar_y_filtros_solo_activos(app: Flask) -> None:
    """Valida lectura de Empleados dev, orden ascendente y filtro activo."""
    with app.app_context():
        seed_desarrollo("ClaveSeedDev2026!")
        repo = RepositorioEmpleadosRegistroSQLAlchemy()

        carlos = repo.obtener_por_emp_num("  e002 \t")
        assert isinstance(carlos, EmpleadoRegistro)
        assert carlos.emp_ID is not None and carlos.emp_ID >= 1
        assert carlos.emp_num == "E002"
        assert carlos.boss_id == "E001"
        assert carlos.is_active is True

        assert repo.obtener_por_emp_num("E999") is None
        assert [e.emp_num for e in repo.listar()] == [
            "E001",
            "E002",
            "E003",
            "E004",
            "E005",
        ]
        assert [e.emp_num for e in repo.listar(solo_activos=True)] == [
            "E001",
            "E002",
            "E003",
            "E004",
        ]


def test_empleados_reportes_directos_para_c5(app: Flask) -> None:
    """Verifica listado y verificación ligera de reportes por boss_id."""
    with app.app_context():
        seed_desarrollo("ClaveSeedDev2026!")
        # Caso específico donde el único reporte directo está inactivo.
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
        db.session.add(
            EmpleadoRegistroModel(
                emp_num="E011",
                emp_reg="MX",
                emp_fname="Marta",
                emp_lname="Ríos",
                emp_pos="Ex-analista",
                is_active=False,
                boss_id="E010",
            )
        )
        db.session.commit()

        repo = RepositorioEmpleadosRegistroSQLAlchemy()

        assert [e.emp_num for e in repo.listar_reportes_directos(" e001 ")] == [
            "E002",
            "E005",
        ]
        assert [
            e.emp_num
            for e in repo.listar_reportes_directos("E001", solo_activos=True)
        ] == ["E002"]
        assert [e.emp_num for e in repo.listar_reportes_directos("E002")] == [
            "E003",
            "E004",
        ]
        assert repo.listar_reportes_directos("E003") == []

        assert repo.tiene_reportes_directos("E001") is True
        assert repo.tiene_reportes_directos("E001", solo_activos=True) is True
        assert repo.tiene_reportes_directos("E003") is False
        assert repo.tiene_reportes_directos("E010", solo_activos=False) is True
        assert repo.tiene_reportes_directos("E010", solo_activos=True) is False


def test_empleados_validacion_de_parametros(app: Flask) -> None:
    """Rechaza identificadores vacíos y filtros booleanos inválidos."""
    with app.app_context():
        repo = RepositorioEmpleadosRegistroSQLAlchemy()

        with pytest.raises(ValueError):
            repo.obtener_por_emp_num("   ")

        with pytest.raises(ValueError):
            repo.listar(solo_activos="si")  # type: ignore[arg-type]

        with pytest.raises(ValueError):
            repo.tiene_reportes_directos(
                "E001",
                solo_activos=1,  # type: ignore[arg-type]
            )


def test_usuarios_guardar_consultas_y_orden(app: Flask) -> None:
    """Persiste cuenta 1:1 en E004 y verifica consultas normalizadas."""
    with app.app_context():
        seed_desarrollo("ClaveSeedDev2026!")
        repo = RepositorioUsuariosSQLAlchemy()
        assert isinstance(repo, RepositorioUsuarios)

        hash_diego = generate_password_hash("ClaveDiego2026!")
        guardado = repo.guardar(
            Usuario(
                usr_name="  Diego.Torres ",
                usr_pwd=hash_diego,
                usr_empnum=" e004 ",
            )
        )

        assert isinstance(guardado, Usuario)
        assert guardado.usr_ID is not None and guardado.usr_ID >= 1
        assert guardado.usr_name == "diego.torres"
        assert guardado.usr_empnum == "E004"
        assert check_password_hash(guardado.usr_pwd, "ClaveDiego2026!") is True

        por_nombre = repo.obtener_por_usr_name("  DIEGO.TORRES \n")
        por_emp = repo.obtener_por_emp_num(" e004 ")
        assert por_nombre == guardado
        assert por_emp == guardado
        assert repo.obtener_por_usr_name("no.existe") is None
        assert repo.obtener_por_emp_num("E999") is None

        assert [u.usr_name for u in repo.listar()] == [
            "ana.lopez",
            "carlos.rivera",
            "diego.torres",
            "laura.mendoza",
        ]

        with pytest.raises(TypeError):
            repo.guardar("no-es-usuario")  # type: ignore[arg-type]


def test_usuarios_errores_integridad_traducidos_y_sesion_usable(
    app: Flask,
) -> None:
    """Traduce duplicados/FK sin filtrar SQLite y deja la sesión usable."""
    with app.app_context():
        seed_desarrollo("ClaveSeedDev2026!")
        repo = RepositorioUsuariosSQLAlchemy()
        hash_ok = generate_password_hash("OtraClave2026!")
        terminos = ("sqlite", "unique constraint", "foreign key", "select", "insert")

        with pytest.raises(UsuarioNombreDuplicadoError) as exc_usr:
            repo.guardar(
                Usuario(
                    usr_name="laura.mendoza",
                    usr_pwd=hash_ok,
                    usr_empnum="E004",
                )
            )
        assert exc_usr.value.__suppress_context__ is True
        assert exc_usr.value.__cause__ is None
        _no_filtra_detalles(str(exc_usr.value), terminos)
        assert len(repo.listar()) == 3

        with pytest.raises(UsuarioEmpleadoDuplicadoError) as exc_emp:
            repo.guardar(
                Usuario(
                    usr_name="laura.dup",
                    usr_pwd=hash_ok,
                    usr_empnum="E001",
                )
            )
        assert exc_emp.value.__suppress_context__ is True
        _no_filtra_detalles(str(exc_emp.value), terminos)
        assert len(repo.listar()) == 3

        with pytest.raises(ReferenciaInexistenteError) as exc_fk:
            repo.guardar(
                Usuario(
                    usr_name="fantasma",
                    usr_pwd=hash_ok,
                    usr_empnum="E999",
                )
            )
        assert exc_fk.value.__suppress_context__ is True
        _no_filtra_detalles(str(exc_fk.value), terminos)

        # La sesión permanece limpia para persistir E004.
        nuevo = repo.guardar(
            Usuario(
                usr_name="diego.torres",
                usr_pwd=hash_ok,
                usr_empnum="E004",
            )
        )
        assert nuevo.usr_empnum == "E004"


def test_identidad_error_integridad_generico_check(app: Flask) -> None:
    """Traduce CHECK de Usuarios a ErrorIntegridadDatos sin filtrar detalle."""
    with app.app_context():
        seed_desarrollo("ClaveSeedDev2026!")

        with pytest.raises(ErrorIntegridadDatos) as exc_info:
            with manejar_errores_persistencia():
                db.session.add(
                    UsuarioModel(
                        usr_name="diego.torres",
                        usr_pwd="   ",
                        usr_empnum="E004",
                    )
                )
                db.session.commit()

        assert exc_info.value.__suppress_context__ is True
        _no_filtra_detalles(
            str(exc_info.value),
            ("check constraint", "sqlite", "usr_pwd"),
        )


def test_repositorio_identidad_error_sqlalchemy_ejecuta_rollback_y_no_filtra(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simula OperationalError en escritura y lectura validando rollback."""
    with app.app_context():
        seed_desarrollo("ClaveSeedDev2026!")
        repo_usuarios = RepositorioUsuariosSQLAlchemy()
        repo_empleados = RepositorioEmpleadosRegistroSQLAlchemy()

        rollback_original = db.session.rollback
        llamadas_rollback = 0

        def _rollback_espia() -> None:
            nonlocal llamadas_rollback
            llamadas_rollback += 1
            rollback_original()

        def _commit_falla() -> None:
            raise OperationalError(
                "INSERT INTO Usuarios SECRET_SQL",
                {},
                Exception("disk full internal detail"),
            )

        monkeypatch.setattr(db.session, "rollback", _rollback_espia)
        monkeypatch.setattr(db.session, "commit", _commit_falla)

        with pytest.raises(ErrorPersistencia) as exc_write:
            repo_usuarios.guardar(
                Usuario(
                    usr_name="diego.torres",
                    usr_pwd=generate_password_hash("ClaveDiego2026!"),
                    usr_empnum="E004",
                )
            )

        assert llamadas_rollback == 1
        assert exc_write.value.__suppress_context__ is True
        _no_filtra_detalles(
            str(exc_write.value),
            ("insert", "usuarios", "secret_sql", "disk full"),
        )

        monkeypatch.undo()
        llamadas_rollback = 0

        def _execute_falla(*_args: object, **_kwargs: object) -> None:
            raise OperationalError(
                "SELECT * FROM Empleados SECRET_SQL",
                {},
                Exception("database locked"),
            )

        monkeypatch.setattr(db.session, "rollback", _rollback_espia)
        monkeypatch.setattr(db.session, "execute", _execute_falla)

        with pytest.raises(ErrorPersistencia) as exc_read:
            repo_empleados.obtener_por_emp_num("E001")

        assert llamadas_rollback == 1
        assert exc_read.value.__suppress_context__ is True
        _no_filtra_detalles(
            str(exc_read.value),
            ("select", "empleados", "secret_sql", "locked"),
        )

        monkeypatch.undo()
        assert repo_empleados.obtener_por_emp_num("E001") is not None
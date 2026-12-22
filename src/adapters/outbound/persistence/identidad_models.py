"""
Modelos ORM SQLite del núcleo de Identidad: Empleados y Usuarios.

Pertenecen exclusivamente al adaptador de persistencia. Las entidades
y casos de uso de src/domain/ y src/application/ no deben importarlos.
"""

from sqlalchemy import text

from src.adapters.outbound.persistence.database import (
    SQLITE_WHITESPACE,
    db,
)


class EmpleadoRegistroModel(db.Model):
    """
    Representación SQLAlchemy de la tabla definitiva Empleados.

    emp_num actúa como llave de negocio referenciada por boss_id,
    Usuarios.usr_empnum, Factos y (en C7/C9) Marcajes/Solicitudes_marcaje.
    """

    __tablename__ = "Empleados"
    __table_args__ = (
        db.CheckConstraint(
            f"length(trim(emp_num, {SQLITE_WHITESPACE})) > 0",
            name="ck_empleados_emp_num_no_vacio",
        ),
        db.CheckConstraint(
            f"emp_num = trim(emp_num, {SQLITE_WHITESPACE})",
            name="ck_empleados_emp_num_trim",
        ),
        db.CheckConstraint(
            "emp_num = upper(emp_num)",
            name="ck_empleados_emp_num_upper",
        ),
        db.CheckConstraint(
            f"length(trim(emp_reg, {SQLITE_WHITESPACE})) > 0",
            name="ck_empleados_emp_reg_no_vacio",
        ),
        db.CheckConstraint(
            f"length(trim(emp_fname, {SQLITE_WHITESPACE})) > 0",
            name="ck_empleados_emp_fname_no_vacio",
        ),
        db.CheckConstraint(
            f"length(trim(emp_lname, {SQLITE_WHITESPACE})) > 0",
            name="ck_empleados_emp_lname_no_vacio",
        ),
        db.CheckConstraint(
            f"length(trim(emp_pos, {SQLITE_WHITESPACE})) > 0",
            name="ck_empleados_emp_pos_no_vacio",
        ),
        db.CheckConstraint(
            "is_active IN (0, 1)",
            name="ck_empleados_is_active_bool",
        ),
        db.CheckConstraint(
            "boss_id IS NULL OR boss_id <> emp_num",
            name="ck_empleados_sin_autojefe",
        ),
        {"sqlite_autoincrement": True},
    )

    emp_ID = db.Column(
        db.Integer,
        primary_key=True,
        autoincrement=True,
    )

    emp_num = db.Column(
        db.String(50),
        nullable=False,
        unique=True,
        index=True,
    )

    emp_reg = db.Column(
        db.String(50),
        nullable=False,
    )

    emp_fname = db.Column(
        db.String(100),
        nullable=False,
    )

    emp_lname = db.Column(
        db.String(100),
        nullable=False,
    )

    emp_pos = db.Column(
        db.String(100),
        nullable=False,
    )

    is_active = db.Column(
        db.Boolean,
        nullable=False,
        default=True,
        server_default=text("1"),
    )

    boss_id = db.Column(
        db.String(50),
        db.ForeignKey(
            "Empleados.emp_num",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=True,
        index=True,
    )

    def __repr__(self) -> str:
        return (
            f"<EmpleadoRegistroModel emp_ID={self.emp_ID!r} "
            f"emp_num={self.emp_num!r} is_active={self.is_active!r}>"
        )


class UsuarioModel(db.Model):
    """
    Representación SQLAlchemy de la tabla Usuarios (relación 1:1 con Empleados).

    usr_pwd almacena exclusivamente el hash generado por Werkzeug.
    """

    __tablename__ = "Usuarios"
    __table_args__ = (
        db.CheckConstraint(
            f"length(trim(usr_name, {SQLITE_WHITESPACE})) > 0",
            name="ck_usuarios_usr_name_no_vacio",
        ),
        db.CheckConstraint(
            f"usr_name = trim(usr_name, {SQLITE_WHITESPACE})",
            name="ck_usuarios_usr_name_trim",
        ),
        db.CheckConstraint(
            "usr_name = lower(usr_name)",
            name="ck_usuarios_usr_name_lower",
        ),
        db.CheckConstraint(
            f"length(trim(usr_pwd, {SQLITE_WHITESPACE})) > 0",
            name="ck_usuarios_usr_pwd_no_vacio",
        ),
        {"sqlite_autoincrement": True},
    )

    usr_ID = db.Column(
        db.Integer,
        primary_key=True,
        autoincrement=True,
    )

    usr_name = db.Column(
        db.String(80),
        nullable=False,
        unique=True,
        index=True,
    )

    usr_pwd = db.Column(
        db.String(255),
        nullable=False,
    )

    usr_empnum = db.Column(
        db.String(50),
        db.ForeignKey(
            "Empleados.emp_num",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=False,
        unique=True,
        index=True,
    )

    def __repr__(self) -> str:
        return (
            f"<UsuarioModel usr_ID={self.usr_ID!r} "
            f"usr_name={self.usr_name!r} usr_empnum={self.usr_empnum!r}>"
        )
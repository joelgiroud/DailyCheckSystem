"""
Modelos ORM SQLite del núcleo de Auditoría: Acciones y Factos.

Factos es una tabla protegida de solo inserción (append-only); su
inmutabilidad física en SQLite se refuerza mediante los triggers
definidos en triggers.py.
"""

from datetime import datetime, timezone

from src.adapters.outbound.persistence.database import (
    SQLITE_WHITESPACE,
    UTCDateTime,
    db,
)


class AccionModel(db.Model):
    """
    Catálogo fijo de acciones auditables registradas en Factos.

    En el MVP contiene los IDs 1 al 11 cargados por seed_acciones().
    """

    __tablename__ = "Acciones"
    __table_args__ = (
        db.CheckConstraint(
            "acc_ID >= 1",
            name="ck_acciones_acc_ID_positivo",
        ),
        db.CheckConstraint(
            f"length(trim(acc_name, {SQLITE_WHITESPACE})) > 0",
            name="ck_acciones_acc_name_no_vacio",
        ),
        db.CheckConstraint(
            f"acc_name = trim(acc_name, {SQLITE_WHITESPACE})",
            name="ck_acciones_acc_name_trim",
        ),
        db.CheckConstraint(
            f"length(trim(acc_desc, {SQLITE_WHITESPACE})) > 0",
            name="ck_acciones_acc_desc_no_vacio",
        ),
        db.CheckConstraint(
            f"acc_desc = trim(acc_desc, {SQLITE_WHITESPACE})",
            name="ck_acciones_acc_desc_trim",
        ),
    )

    acc_ID = db.Column(
        db.Integer,
        primary_key=True,
        autoincrement=False,
    )

    acc_name = db.Column(
        db.String(50),
        nullable=False,
        unique=True,
        index=True,
    )

    acc_desc = db.Column(
        db.String(150),
        nullable=False,
    )

    def __repr__(self) -> str:
        return (
            f"<AccionModel acc_ID={self.acc_ID!r} "
            f"acc_name={self.acc_name!r}>"
        )


class FactoModel(db.Model):
    """
    Registro histórico inmutable (append-only) de eventos del sistema.

    f_by y f_affected son nulables para admitir eventos sin actor o sin
    afectado (por ejemplo Login_attempt y Request_cont).
    """

    __tablename__ = "Factos"
    __table_args__ = (
        db.CheckConstraint(
            f"length(trim(f_time, {SQLITE_WHITESPACE})) > 0",
            name="ck_factos_f_time_no_vacio",
        ),
        {"sqlite_autoincrement": True},
    )

    f_id = db.Column(
        db.Integer,
        primary_key=True,
        autoincrement=True,
    )

    f_action = db.Column(
        db.Integer,
        db.ForeignKey(
            "Acciones.acc_ID",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=False,
        index=True,
    )

    f_by = db.Column(
        db.String(50),
        db.ForeignKey(
            "Empleados.emp_num",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=True,
        index=True,
    )

    f_time = db.Column(
        UTCDateTime(),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    f_affected = db.Column(
        db.String(50),
        db.ForeignKey(
            "Empleados.emp_num",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=True,
        index=True,
    )

    f_detail = db.Column(
        db.Text,
        nullable=True,
    )

    def __repr__(self) -> str:
        return (
            f"<FactoModel f_id={self.f_id!r} "
            f"f_action={self.f_action!r} f_by={self.f_by!r}>"
        )
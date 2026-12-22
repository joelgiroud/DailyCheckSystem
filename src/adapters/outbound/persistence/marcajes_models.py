"""
Modelo ORM SQLite de la tabla operativa append-only Marcajes.

No incluye columnas calculadas ni mutables (sin m_corrected ni fecha_local):
las correcciones u olvidos aprobados se proyectarán en lectura desde C9, y
la fecha laboral se deriva siempre de m_time (UTC) en la zona horaria local.
"""

from datetime import datetime, timezone

from src.adapters.outbound.persistence.database import (
    SQLITE_WHITESPACE,
    UTCDateTime,
    db,
)


class MarcajeModel(db.Model):
    """Registro histórico inmutable (append-only) de asistencias crudas."""

    __tablename__ = "Marcajes"
    __table_args__ = (
        db.CheckConstraint(
            f"length(trim(m_emp, {SQLITE_WHITESPACE})) > 0",
            name="ck_marcajes_m_emp_no_vacio",
        ),
        db.CheckConstraint(
            f"m_emp = trim(m_emp, {SQLITE_WHITESPACE})",
            name="ck_marcajes_m_emp_trim",
        ),
        db.CheckConstraint(
            "m_emp = upper(m_emp)",
            name="ck_marcajes_m_emp_upper",
        ),
        db.CheckConstraint(
            f"length(trim(m_by, {SQLITE_WHITESPACE})) > 0",
            name="ck_marcajes_m_by_no_vacio",
        ),
        db.CheckConstraint(
            f"m_by = trim(m_by, {SQLITE_WHITESPACE})",
            name="ck_marcajes_m_by_trim",
        ),
        db.CheckConstraint(
            "m_by = upper(m_by)",
            name="ck_marcajes_m_by_upper",
        ),
        db.CheckConstraint(
            f"length(trim(m_type, {SQLITE_WHITESPACE})) > 0",
            name="ck_marcajes_m_type_no_vacio",
        ),
        db.CheckConstraint(
            f"m_type = trim(m_type, {SQLITE_WHITESPACE})",
            name="ck_marcajes_m_type_trim",
        ),
        db.CheckConstraint(
            "m_type = lower(m_type)",
            name="ck_marcajes_m_type_lower",
        ),
        db.CheckConstraint(
            "length(m_type) <= 50",
            name="ck_marcajes_m_type_largo",
        ),
        # GLOB en SQLite es nativo y case-sensitive: ^[a-z][a-z0-9_]{0,49}$.
        # Admite tipos futuros ("comida_inicio"/"comida_fin") sin abrir basura.
        db.CheckConstraint(
            "m_type GLOB '[a-z]*' AND m_type NOT GLOB '*[^a-z0-9_]*'",
            name="ck_marcajes_m_type_formato",
        ),
        db.CheckConstraint(
            f"length(trim(m_time, {SQLITE_WHITESPACE})) > 0",
            name="ck_marcajes_m_time_no_vacio",
        ),
        # Cubre consultas por rango [desde_utc, hasta_utc) y antirrebote global
        # por m_emp (m_time DESC, m_id DESC LIMIT 1).
        db.Index("ix_marcajes_emp_time_id", "m_emp", "m_time", "m_id"),
        {"sqlite_autoincrement": True},
    )

    m_id = db.Column(
        db.Integer,
        primary_key=True,
        autoincrement=True,
    )
    m_emp = db.Column(
        db.String(50),
        db.ForeignKey(
            "Empleados.emp_num",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=False,
    )
    m_by = db.Column(
        db.String(50),
        db.ForeignKey(
            "Empleados.emp_num",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    m_type = db.Column(
        db.String(50),
        nullable=False,
    )
    m_time = db.Column(
        UTCDateTime(),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    def __repr__(self) -> str:
        """Representación compacta para depuración."""
        return (
            f"<MarcajeModel m_id={self.m_id!r} "
            f"m_emp={self.m_emp!r} m_type={self.m_type!r}>"
        )
"""
Modelo ORM SQLAlchemy para la tabla operativa Solicitudes_marcaje.

No lleva triggers append-only: permite exactamente una transición desde
'pending' hacia 'approved' o 'refused'. Protege en SQLite la regla
cruzada sol_event_id IS NULL <-> sol_prevtime IS NULL, la unicidad sin
reintentos (incluyendo rechazadas), el formato UTC fijo y la ausencia de
autoaprobación.
"""

from sqlalchemy import CheckConstraint, Index, text

from src.adapters.outbound.persistence.database import (
    SQLITE_WHITESPACE,
    UTCDateTime,
    db,
)
from src.domain.solicitud_marcaje import (
    MAX_LONGITUD_SOL_DESCRIPTION,
    EstadoSolicitud,
)

DATE_ISO_GLOB = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
UTC_ISO_GLOB = (
    "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
    "T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9][0-9][0-9][0-9]+00:00"
)


class SolicitudMarcajeModel(db.Model):
    """
    Representación SQLAlchemy de la tabla operativa Solicitudes_marcaje.

    Las llaves foráneas aplican RESTRICT en borrado y actualización,
    coherente con el registro externo Empleados y Marcajes inmutable.
    """

    __tablename__ = "Solicitudes_marcaje"

    sol_ID = db.Column(
        db.Integer,
        primary_key=True,
        autoincrement=True,
    )

    sol_event_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "Marcajes.m_id",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=True,
    )

    sol_requester_id = db.Column(
        db.String(50),
        db.ForeignKey(
            "Empleados.emp_num",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=False,
    )

    sol_approver_id = db.Column(
        db.String(50),
        db.ForeignKey(
            "Empleados.emp_num",
            ondelete="RESTRICT",
            onupdate="RESTRICT",
        ),
        nullable=True,
        index=True,
    )

    sol_status = db.Column(
        db.String(20),
        nullable=False,
        default=EstadoSolicitud.PENDIENTE.value,
        server_default=text(f"'{EstadoSolicitud.PENDIENTE.value}'"),
        index=True,
    )

    sol_description = db.Column(
        db.String(MAX_LONGITUD_SOL_DESCRIPTION),
        nullable=False,
    )

    sol_prevtime = db.Column(
        UTCDateTime(),
        nullable=True,
    )

    sol_newtime = db.Column(
        UTCDateTime(),
        nullable=False,
    )

    sol_fecha_local = db.Column(
        db.Date(),
        nullable=False,
    )

    sol_eventtype = db.Column(
        db.String(50),
        nullable=False,
    )

    # Sin default automático en columna para que las pruebas de esquema
    # puedan confirmar el NOT NULL explícito al insertar por SQL crudo.
    sol_created_at = db.Column(
        UTCDateTime(),
        nullable=False,
    )

    sol_decided_at = db.Column(
        UTCDateTime(),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint(
            "(sol_event_id IS NULL AND sol_prevtime IS NULL) OR "
            "(sol_event_id IS NOT NULL AND sol_prevtime IS NOT NULL)",
            name="ck_solicitudes_marcaje_event_prev_pair",
        ),
        CheckConstraint(
            "sol_event_id IS NULL OR sol_event_id >= 1",
            name="ck_solicitudes_marcaje_event_id_positivo",
        ),
        CheckConstraint(
            "sol_prevtime IS NULL OR sol_newtime <> sol_prevtime",
            name="ck_solicitudes_marcaje_new_ne_prev",
        ),
        CheckConstraint(
            "sol_status IN ('pending', 'approved', 'refused')",
            name="ck_solicitudes_marcaje_status",
        ),
        CheckConstraint(
            "(sol_status = 'pending' AND sol_approver_id IS NULL "
            "AND sol_decided_at IS NULL) OR "
            "(sol_status IN ('approved', 'refused') "
            "AND sol_approver_id IS NOT NULL "
            "AND sol_decided_at IS NOT NULL)",
            name="ck_solicitudes_marcaje_decision_coherente",
        ),
        CheckConstraint(
            "sol_approver_id IS NULL OR sol_approver_id <> sol_requester_id",
            name="ck_solicitudes_marcaje_sin_autoaprobacion",
        ),
        CheckConstraint(
            "sol_decided_at IS NULL OR sol_decided_at >= sol_created_at",
            name="ck_solicitudes_marcaje_decided_ge_created",
        ),
        CheckConstraint(
            f"length(trim(sol_requester_id, {SQLITE_WHITESPACE})) > 0 AND "
            f"sol_requester_id = trim(sol_requester_id, {SQLITE_WHITESPACE}) "
            f"AND sol_requester_id = upper(sol_requester_id)",
            name="ck_solicitudes_marcaje_requester_norm",
        ),
        CheckConstraint(
            f"sol_approver_id IS NULL OR ("
            f"length(trim(sol_approver_id, {SQLITE_WHITESPACE})) > 0 AND "
            f"sol_approver_id = trim(sol_approver_id, {SQLITE_WHITESPACE}) "
            f"AND sol_approver_id = upper(sol_approver_id))",
            name="ck_solicitudes_marcaje_approver_norm",
        ),
        CheckConstraint(
            f"length(trim(sol_description, {SQLITE_WHITESPACE})) > 0 AND "
            f"sol_description = trim(sol_description, {SQLITE_WHITESPACE}) "
            f"AND length(sol_description) <= {MAX_LONGITUD_SOL_DESCRIPTION}",
            name="ck_solicitudes_marcaje_description",
        ),
        CheckConstraint(
            f"length(trim(sol_eventtype, {SQLITE_WHITESPACE})) > 0 AND "
            f"sol_eventtype = lower(sol_eventtype) AND "
            f"sol_eventtype = trim(sol_eventtype, {SQLITE_WHITESPACE}) AND "
            f"sol_eventtype NOT GLOB '*[^a-z0-9_]*'",
            name="ck_solicitudes_marcaje_eventtype",
        ),
        CheckConstraint(
            f"sol_fecha_local GLOB '{DATE_ISO_GLOB}'",
            name="ck_solicitudes_marcaje_fecha_local",
        ),
        CheckConstraint(
            f"sol_newtime GLOB '{UTC_ISO_GLOB}'",
            name="ck_solicitudes_marcaje_newtime_utc",
        ),
        CheckConstraint(
            f"sol_created_at GLOB '{UTC_ISO_GLOB}'",
            name="ck_solicitudes_marcaje_created_utc",
        ),
        CheckConstraint(
            f"sol_prevtime IS NULL OR sol_prevtime GLOB '{UTC_ISO_GLOB}'",
            name="ck_solicitudes_marcaje_prevtime_utc",
        ),
        CheckConstraint(
            f"sol_decided_at IS NULL OR sol_decided_at GLOB '{UTC_ISO_GLOB}'",
            name="ck_solicitudes_marcaje_decided_utc",
        ),
        # Máximo 1 solicitud por marcaje en cualquier estado (sin reintentos).
        Index(
            "uq_solicitudes_marcaje_event_id",
            "sol_event_id",
            unique=True,
            sqlite_where=text("sol_event_id IS NOT NULL"),
        ),
        # Máximo 1 olvido por (empleado, fecha local, tipo) en cualquier estado.
        Index(
            "uq_solicitudes_marcaje_olvido",
            "sol_requester_id",
            "sol_fecha_local",
            "sol_eventtype",
            unique=True,
            sqlite_where=text("sol_event_id IS NULL"),
        ),
        Index(
            "ix_solicitudes_marcaje_req_created_id",
            "sol_requester_id",
            "sol_created_at",
            "sol_ID",
        ),
        Index(
            "ix_solicitudes_marcaje_req_status_newtime",
            "sol_requester_id",
            "sol_status",
            "sol_newtime",
            "sol_ID",
        ),
        Index(
            "ix_solicitudes_marcaje_req_status_prevtime",
            "sol_requester_id",
            "sol_status",
            "sol_prevtime",
            "sol_ID",
        ),
    )
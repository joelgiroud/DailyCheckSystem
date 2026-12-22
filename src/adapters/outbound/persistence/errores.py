"""
Traducción centralizada de errores SQLAlchemy/SQLite en persistencia.

Este módulo evita que excepciones de infraestructura, sentencias SQL o
nombres internos de tablas/columnas se propaguen hacia src/application/
o hacia los adaptadores de entrada.
"""

from collections.abc import Iterator
from contextlib import contextmanager
import logging

from sqlalchemy.exc import IntegrityError, SQLAlchemyError, StatementError

from src.adapters.outbound.persistence.database import db
from src.application.exceptions import (
    ErrorIntegridadDatos,
    ErrorPersistencia,
    OperacionNoPermitidaError,
    ReferenciaInexistenteError,
    RegistroDuplicadoError,
    SolicitudDuplicadaError,
    UsuarioEmpleadoDuplicadoError,
    UsuarioNombreDuplicadoError,
)

logger = logging.getLogger(__name__)


def _traducir_integrity_error(error: IntegrityError) -> ErrorIntegridadDatos:
    """Convierte un IntegrityError de SQLite/SQLAlchemy a error tipado."""
    orig = error.orig
    mensaje_orig = (
        str(orig).lower().replace('"', "") if orig is not None else ""
    )

    if "unique constraint failed:" in mensaje_orig:
        if "usuarios.usr_name" in mensaje_orig:
            return UsuarioNombreDuplicadoError(
                "El nombre de usuario ya está registrado."
            )
        if "usuarios.usr_empnum" in mensaje_orig:
            return UsuarioEmpleadoDuplicadoError(
                "El empleado ya tiene una cuenta de usuario vinculada."
            )
        if "solicitudes_marcaje.sol_event_id" in mensaje_orig:
            return SolicitudDuplicadaError(
                "Ya existe una solicitud registrada para este marcaje."
            )
        if (
            "solicitudes_marcaje.sol_requester_id" in mensaje_orig
            and "solicitudes_marcaje.sol_fecha_local" in mensaje_orig
            and "solicitudes_marcaje.sol_eventtype" in mensaje_orig
        ):
            return SolicitudDuplicadaError(
                "Ya existe una solicitud de olvido para esta fecha y tipo "
                "de marcaje."
            )
        return RegistroDuplicadoError(
            "Ya existe un registro con los mismos datos únicos."
        )

    if "foreign key constraint failed" in mensaje_orig:
        return ReferenciaInexistenteError(
            "La referencia indicada no existe."
        )

    if "factos es append-only" in mensaje_orig:
        return OperacionNoPermitidaError(
            "Los registros de auditoría no pueden modificarse ni eliminarse."
        )

    if "marcajes es append-only" in mensaje_orig:
        return OperacionNoPermitidaError(
            "Los registros de marcaje no pueden modificarse ni eliminarse."
        )

    return ErrorIntegridadDatos(
        "Los datos no cumplen las restricciones de integridad."
    )


@contextmanager
def manejar_errores_persistencia() -> Iterator[None]:
    """
    Asegura rollback() ante cualquier fallo y traduce errores de
    SQLAlchemy a excepciones tipadas de aplicación sin filtrar detalles.
    """
    try:
        yield
    except IntegrityError as error:
        db.session.rollback()
        logger.warning(
            "Violación de integridad en persistencia (%s).",
            type(error).__name__,
        )
        raise _traducir_integrity_error(error) from None
    except SQLAlchemyError as error:
        db.session.rollback()
        if isinstance(error, StatementError) and isinstance(
            error.orig,
            (ValueError, TypeError),
        ):
            raise error.orig from None
        logger.exception("Error inesperado en la capa de persistencia.")
        raise ErrorPersistencia(
            "No fue posible completar la operación de persistencia."
        ) from None
    except Exception:
        db.session.rollback()
        raise
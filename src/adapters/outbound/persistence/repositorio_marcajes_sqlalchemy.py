"""
Implementación SQLAlchemy estrictamente append-only del puerto
RepositorioMarcajes.

No expone operaciones de actualización ni borrado y valida intervalos
semiabiertos [desde_utc, hasta_utc) en UTC aware antes de consultar SQLite.
"""

from datetime import datetime, timezone

from sqlalchemy import select

from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.errores import (
    manejar_errores_persistencia,
)
from src.adapters.outbound.persistence.marcajes_models import MarcajeModel
from src.application.ports.marcajes import RepositorioMarcajes
from src.domain.marcaje import Marcaje, normalizar_m_type
from src.domain.normalizadores import normalizar_emp_num


def _validar_entero_positivo(valor: int, campo: str) -> None:
    """Exige un entero mayor o igual a 1 descartando booleanos."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El campo ({campo}) debe ser un entero mayor o igual a 1."
        )


def _normalizar_instante_utc(valor: datetime, campo: str) -> datetime:
    """Exige datetime con zona horaria (aware) y lo normaliza a UTC."""
    if not isinstance(valor, datetime):
        raise TypeError(
            f"El parámetro {campo} debe ser una instancia de datetime."
        )
    if valor.tzinfo is None or valor.utcoffset() is None:
        raise ValueError(
            f"El parámetro {campo} debe tener zona horaria (aware)."
        )
    return valor.astimezone(timezone.utc)


class RepositorioMarcajesSQLAlchemy(RepositorioMarcajes):
    """Adaptador estrictamente append-only para la tabla Marcajes."""

    def registrar(self, marcaje: Marcaje) -> Marcaje:
        """Inserta un marcaje crudo nuevo y devuelve la entidad con m_id."""
        if not isinstance(marcaje, Marcaje):
            raise TypeError("Se esperaba una instancia de Marcaje.")
        if marcaje.m_id is not None:
            raise ValueError(
                "No se puede registrar un marcaje que ya tiene m_id asignado."
            )

        modelo = MarcajeModel(
            m_emp=marcaje.m_emp,
            m_by=marcaje.m_by,
            m_type=marcaje.m_type,
            m_time=marcaje.m_time,
        )
        with manejar_errores_persistencia():
            db.session.add(modelo)
            db.session.commit()
            return self._convertir_a_entidad(modelo)

    def obtener_por_id(self, m_id: int) -> Marcaje | None:
        """Devuelve un marcaje por m_id entero >= 1, o None si no existe."""
        _validar_entero_positivo(m_id, "m_id")
        consulta = select(MarcajeModel).where(MarcajeModel.m_id == m_id)

        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()
            return None if modelo is None else self._convertir_a_entidad(modelo)

    def obtener_ultimo_por_empleado(
        self,
        emp_num: str,
        *,
        m_type: str | None = None,
    ) -> Marcaje | None:
        """
        Devuelve el marcaje más reciente del empleado en orden
        m_time DESC, m_id DESC (filtrando por m_type solo si se indica).
        """
        emp_num_norm = normalizar_emp_num(emp_num)
        m_type_norm = None if m_type is None else normalizar_m_type(m_type)

        consulta = select(MarcajeModel).where(
            MarcajeModel.m_emp == emp_num_norm
        )
        if m_type_norm is not None:
            consulta = consulta.where(MarcajeModel.m_type == m_type_norm)

        consulta = consulta.order_by(
            MarcajeModel.m_time.desc(),
            MarcajeModel.m_id.desc(),
        ).limit(1)

        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()
            return None if modelo is None else self._convertir_a_entidad(modelo)

    def listar_por_empleado_en_rango(
        self,
        emp_num: str,
        desde_utc: datetime,
        hasta_utc: datetime,
        *,
        m_type: str | None = None,
    ) -> list[Marcaje]:
        """
        Lista los marcajes del empleado en [desde_utc, hasta_utc) con orden
        determinista m_time ASC, m_id ASC.
        """
        emp_num_norm = normalizar_emp_num(emp_num)
        desde_norm = _normalizar_instante_utc(desde_utc, "desde_utc")
        hasta_norm = _normalizar_instante_utc(hasta_utc, "hasta_utc")
        if desde_norm >= hasta_norm:
            raise ValueError(
                "desde_utc debe ser estrictamente anterior a hasta_utc."
            )
        m_type_norm = None if m_type is None else normalizar_m_type(m_type)

        consulta = select(MarcajeModel).where(
            MarcajeModel.m_emp == emp_num_norm,
            MarcajeModel.m_time >= desde_norm,
            MarcajeModel.m_time < hasta_norm,
        )
        if m_type_norm is not None:
            consulta = consulta.where(MarcajeModel.m_type == m_type_norm)

        consulta = consulta.order_by(
            MarcajeModel.m_time.asc(),
            MarcajeModel.m_id.asc(),
        )

        with manejar_errores_persistencia():
            modelos = db.session.execute(consulta).scalars().all()
            return [self._convertir_a_entidad(modelo) for modelo in modelos]

    @staticmethod
    def _convertir_a_entidad(modelo: MarcajeModel) -> Marcaje:
        """Convierte una fila MarcajeModel a la entidad pura Marcaje."""
        return Marcaje(
            m_id=modelo.m_id,
            m_emp=modelo.m_emp,
            m_by=modelo.m_by,
            m_type=modelo.m_type,
            m_time=modelo.m_time,
        )
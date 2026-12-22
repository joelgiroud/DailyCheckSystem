"""
Implementaciones SQLAlchemy de los puertos de Auditoría.

Acciones es un catálogo fijo de solo lectura (acc_ID 1–11 en el MVP).
Factos es estrictamente append-only: no expone métodos de actualización
ni borrado y se apoya además en los triggers SQLite de triggers.py.
"""

from sqlalchemy import select

from src.adapters.outbound.persistence.auditoria_models import (
    AccionModel,
    FactoModel,
)
from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.errores import (
    manejar_errores_persistencia,
)
from src.application.ports.auditoria import (
    RepositorioAcciones,
    RepositorioFactos,
)
from src.domain.auditoria import (
    MAX_LONGITUD_ACC_NAME,
    Accion,
    Facto,
)
from src.domain.normalizadores import normalizar_emp_num


def _validar_entero_positivo(valor: int, campo: str) -> None:
    """Exige un entero estricto >= 1 (rechaza bool)."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El campo ({campo}) debe ser un entero mayor o igual a 1."
        )


def _normalizar_nombre_accion(acc_name: str) -> str:
    """Recorta extremos validando obligatoriedad y largo sin alterar caso."""
    if not isinstance(acc_name, str):
        raise ValueError("El nombre de acción (acc_name) debe ser texto.")

    recortado = acc_name.strip()
    if not recortado:
        raise ValueError("El nombre de acción (acc_name) es obligatorio.")
    if len(recortado) > MAX_LONGITUD_ACC_NAME:
        raise ValueError(
            f"El nombre de acción (acc_name) no puede exceder "
            f"{MAX_LONGITUD_ACC_NAME} caracteres."
        )
    return recortado


class RepositorioAccionesSQLAlchemy(RepositorioAcciones):
    """Adaptador de solo lectura para el catálogo Acciones."""

    def obtener_por_id(self, acc_id: int) -> Accion | None:
        """Devuelve una acción por acc_ID entero >= 1, o None."""
        _validar_entero_positivo(acc_id, "acc_id")
        consulta = select(AccionModel).where(AccionModel.acc_ID == acc_id)

        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()

        if modelo is None:
            return None

        return self._convertir_a_entidad(modelo)

    def obtener_por_nombre(self, acc_name: str) -> Accion | None:
        """Busca una acción por acc_name respetando mayúsculas/minúsculas."""
        nombre = _normalizar_nombre_accion(acc_name)
        consulta = select(AccionModel).where(AccionModel.acc_name == nombre)

        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()

        if modelo is None:
            return None

        return self._convertir_a_entidad(modelo)

    def listar(self) -> list[Accion]:
        """Lista todas las acciones ordenadas por acc_ID ascendente."""
        consulta = select(AccionModel).order_by(AccionModel.acc_ID.asc())

        with manejar_errores_persistencia():
            modelos = db.session.execute(consulta).scalars().all()

        return [
            self._convertir_a_entidad(modelo)
            for modelo in modelos
        ]

    @staticmethod
    def _convertir_a_entidad(modelo: AccionModel) -> Accion:
        """Convierte un modelo ORM Acciones en entidad pura de dominio."""
        return Accion(
            acc_ID=modelo.acc_ID,
            acc_name=modelo.acc_name,
            acc_desc=modelo.acc_desc,
        )


class RepositorioFactosSQLAlchemy(RepositorioFactos):
    """Adaptador estrictamente append-only para la tabla Factos."""

    def registrar(self, facto: Facto) -> Facto:
        """Inserta un evento inmutable y devuelve la entidad con f_id y UTC."""
        if not isinstance(facto, Facto):
            raise TypeError("Se esperaba una instancia de Facto.")

        modelo = FactoModel(
            f_action=facto.f_action,
            f_by=facto.f_by,
            f_time=facto.f_time,
            f_affected=facto.f_affected,
            f_detail=facto.f_detail,
        )

        with manejar_errores_persistencia():
            db.session.add(modelo)
            db.session.commit()
            return self._convertir_a_entidad(modelo)

    def obtener_por_id(self, f_id: int) -> Facto | None:
        """Devuelve un facto por f_id entero >= 1, o None."""
        _validar_entero_positivo(f_id, "f_id")
        consulta = select(FactoModel).where(FactoModel.f_id == f_id)

        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()

        if modelo is None:
            return None

        return self._convertir_a_entidad(modelo)

    def listar(
        self,
        *,
        f_action: int | None = None,
        f_by: str | None = None,
        f_affected: str | None = None,
        limite: int | None = None,
    ) -> list[Facto]:
        """Lista factos filtrados en orden f_time DESC, f_id DESC."""
        if f_action is not None:
            _validar_entero_positivo(f_action, "f_action")
        f_by_norm = None if f_by is None else normalizar_emp_num(f_by)
        f_affected_norm = (
            None if f_affected is None else normalizar_emp_num(f_affected)
        )
        if limite is not None:
            _validar_entero_positivo(limite, "limite")

        consulta = select(FactoModel)
        if f_action is not None:
            consulta = consulta.where(FactoModel.f_action == f_action)
        if f_by_norm is not None:
            consulta = consulta.where(FactoModel.f_by == f_by_norm)
        if f_affected_norm is not None:
            consulta = consulta.where(FactoModel.f_affected == f_affected_norm)

        consulta = consulta.order_by(
            FactoModel.f_time.desc(),
            FactoModel.f_id.desc(),
        )
        if limite is not None:
            consulta = consulta.limit(limite)

        with manejar_errores_persistencia():
            modelos = db.session.execute(consulta).scalars().all()

        return [
            self._convertir_a_entidad(modelo)
            for modelo in modelos
        ]

    @staticmethod
    def _convertir_a_entidad(modelo: FactoModel) -> Facto:
        """Convierte un modelo ORM Factos en entidad pura de dominio."""
        return Facto(
            f_id=modelo.f_id,
            f_action=modelo.f_action,
            f_by=modelo.f_by,
            f_time=modelo.f_time,
            f_affected=modelo.f_affected,
            f_detail=modelo.f_detail,
        )
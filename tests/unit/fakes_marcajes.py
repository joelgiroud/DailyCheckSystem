"""
Fake en memoria estrictamente append-only para pruebas unitarias de Marcajes.

No importa flask, flask_sqlalchemy, sqlalchemy, sqlite3 ni werkzeug para
preservar la pureza hexagonal de tests/unit/.
"""

from collections.abc import Iterable
from datetime import datetime, timezone

from src.application.ports.marcajes import RepositorioMarcajes
from src.domain.marcaje import Marcaje, normalizar_m_type
from src.domain.normalizadores import normalizar_emp_num


def _validar_entero_positivo(valor: int, campo: str) -> None:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValueError(
            f"El campo ({campo}) debe ser un entero mayor o igual a 1."
        )


def _normalizar_instante_utc(valor: datetime, campo: str) -> datetime:
    if not isinstance(valor, datetime):
        raise TypeError(
            f"El parámetro {campo} debe ser una instancia de datetime."
        )
    if valor.tzinfo is None or valor.utcoffset() is None:
        raise ValueError(
            f"El parámetro {campo} debe tener zona horaria (aware)."
        )
    return valor.astimezone(timezone.utc)


class RepositorioMarcajesEnMemoria(RepositorioMarcajes):
    """Fake en memoria append-only con orden determinista y fallos inyectables."""

    def __init__(self, marcajes: Iterable[Marcaje] = ()) -> None:
        self._marcajes: list[Marcaje] = []
        self._siguiente_id = 1
        self.error_en_registrar: Exception | None = None
        self.error_en_obtener_ultimo: Exception | None = None
        self.error_en_listar_rango: Exception | None = None
        self.llamadas_registrar = 0
        self.llamadas_obtener_ultimo: list[tuple[str, str | None]] = []
        self.llamadas_listar_rango: list[
            tuple[str, datetime, datetime, str | None]
        ] = []

        for marcaje in marcajes:
            if not isinstance(marcaje, Marcaje):
                raise TypeError("Se esperaba una instancia de Marcaje.")
            m_id = (
                marcaje.m_id
                if marcaje.m_id is not None
                else self._siguiente_id
            )
            self._siguiente_id = max(self._siguiente_id, m_id + 1)
            self._marcajes.append(
                Marcaje(
                    m_id=m_id,
                    m_emp=marcaje.m_emp,
                    m_by=marcaje.m_by,
                    m_type=marcaje.m_type,
                    m_time=marcaje.m_time,
                )
            )

    def registrar(self, marcaje: Marcaje) -> Marcaje:
        """Inserta un marcaje crudo nuevo (m_id debe ser None)."""
        self.llamadas_registrar += 1
        if not isinstance(marcaje, Marcaje):
            raise TypeError("Se esperaba una instancia de Marcaje.")
        if marcaje.m_id is not None:
            raise ValueError(
                "No se puede registrar un marcaje que ya tiene m_id asignado."
            )
        if self.error_en_registrar is not None:
            raise self.error_en_registrar

        registrado = Marcaje(
            m_id=self._siguiente_id,
            m_emp=marcaje.m_emp,
            m_by=marcaje.m_by,
            m_type=marcaje.m_type,
            m_time=marcaje.m_time,
        )
        self._siguiente_id += 1
        self._marcajes.append(registrado)
        return registrado

    def obtener_por_id(self, m_id: int) -> Marcaje | None:
        """Devuelve un marcaje por m_id entero >= 1, o None si no existe."""
        _validar_entero_positivo(m_id, "m_id")
        for marcaje in self._marcajes:
            if marcaje.m_id == m_id:
                return marcaje
        return None

    def obtener_ultimo_por_empleado(
        self,
        emp_num: str,
        *,
        m_type: str | None = None,
    ) -> Marcaje | None:
        """Devuelve el último marcaje en orden m_time DESC, m_id DESC."""
        emp_num_norm = normalizar_emp_num(emp_num)
        m_type_norm = None if m_type is None else normalizar_m_type(m_type)
        self.llamadas_obtener_ultimo.append((emp_num_norm, m_type_norm))

        if self.error_en_obtener_ultimo is not None:
            raise self.error_en_obtener_ultimo

        filtrados = [
            marcaje
            for marcaje in self._marcajes
            if marcaje.m_emp == emp_num_norm
            and (m_type_norm is None or marcaje.m_type == m_type_norm)
        ]
        if not filtrados:
            return None

        return max(
            filtrados,
            key=lambda marcaje: (marcaje.m_time, marcaje.m_id or 0),
        )

    def listar_por_empleado_en_rango(
        self,
        emp_num: str,
        desde_utc: datetime,
        hasta_utc: datetime,
        *,
        m_type: str | None = None,
    ) -> list[Marcaje]:
        """Lista marcajes en [desde_utc, hasta_utc) en orden ASC."""
        emp_num_norm = normalizar_emp_num(emp_num)
        desde_norm = _normalizar_instante_utc(desde_utc, "desde_utc")
        hasta_norm = _normalizar_instante_utc(hasta_utc, "hasta_utc")
        if desde_norm >= hasta_norm:
            raise ValueError(
                "desde_utc debe ser estrictamente anterior a hasta_utc."
            )
        m_type_norm = None if m_type is None else normalizar_m_type(m_type)
        self.llamadas_listar_rango.append(
            (emp_num_norm, desde_norm, hasta_norm, m_type_norm)
        )

        if self.error_en_listar_rango is not None:
            raise self.error_en_listar_rango

        filtrados = [
            marcaje
            for marcaje in self._marcajes
            if marcaje.m_emp == emp_num_norm
            and desde_norm <= marcaje.m_time < hasta_norm
            and (m_type_norm is None or marcaje.m_type == m_type_norm)
        ]
        return sorted(
            filtrados,
            key=lambda marcaje: (marcaje.m_time, marcaje.m_id or 0),
        )
"""
Implementaciones SQLAlchemy de los puertos de Identidad.

Empleados es de solo lectura en tiempo de ejecución; Usuarios soporta
alta 1:1 y consultas por usr_name / emp_num listas para C5.
"""

from sqlalchemy import literal, select

from src.adapters.outbound.persistence.database import db
from src.adapters.outbound.persistence.errores import (
    manejar_errores_persistencia,
)
from src.adapters.outbound.persistence.identidad_models import (
    EmpleadoRegistroModel,
    UsuarioModel,
)
from src.application.ports.identidad import (
    RepositorioEmpleadosRegistro,
    RepositorioUsuarios,
)
from src.domain.identidad import EmpleadoRegistro, Usuario
from src.domain.normalizadores import (
    normalizar_emp_num,
    normalizar_usr_name,
)


def _validar_bandera_booleana(valor: bool, nombre: str) -> None:
    """Exige un valor estrictamente booleano para filtros explícitos."""
    if not isinstance(valor, bool):
        raise ValueError(f"El filtro {nombre} debe ser booleano.")


class RepositorioEmpleadosRegistroSQLAlchemy(RepositorioEmpleadosRegistro):
    """Adaptador de solo lectura para la tabla definitiva Empleados."""

    def obtener_por_emp_num(self, emp_num: str) -> EmpleadoRegistro | None:
        """Devuelve un empleado por emp_num normalizado, o None."""
        emp_num_norm = normalizar_emp_num(emp_num)
        consulta = select(EmpleadoRegistroModel).where(
            EmpleadoRegistroModel.emp_num == emp_num_norm
        )

        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()

        if modelo is None:
            return None

        return self._convertir_a_entidad(modelo)

    def listar(self, *, solo_activos: bool = False) -> list[EmpleadoRegistro]:
        """Lista empleados ordenados por emp_num ascendente."""
        _validar_bandera_booleana(solo_activos, "solo_activos")
        consulta = select(EmpleadoRegistroModel)
        if solo_activos:
            consulta = consulta.where(
                EmpleadoRegistroModel.is_active.is_(True)
            )
        consulta = consulta.order_by(EmpleadoRegistroModel.emp_num.asc())

        with manejar_errores_persistencia():
            modelos = db.session.execute(consulta).scalars().all()

        return [
            self._convertir_a_entidad(modelo)
            for modelo in modelos
        ]

    def listar_reportes_directos(
        self,
        boss_emp_num: str,
        *,
        solo_activos: bool = False,
    ) -> list[EmpleadoRegistro]:
        """Lista los reportes directos cuyo boss_id coincide con boss_emp_num."""
        boss_num_norm = normalizar_emp_num(boss_emp_num)
        _validar_bandera_booleana(solo_activos, "solo_activos")

        consulta = select(EmpleadoRegistroModel).where(
            EmpleadoRegistroModel.boss_id == boss_num_norm
        )
        if solo_activos:
            consulta = consulta.where(
                EmpleadoRegistroModel.is_active.is_(True)
            )
        consulta = consulta.order_by(EmpleadoRegistroModel.emp_num.asc())

        with manejar_errores_persistencia():
            modelos = db.session.execute(consulta).scalars().all()

        return [
            self._convertir_a_entidad(modelo)
            for modelo in modelos
        ]

    def tiene_reportes_directos(
        self,
        boss_emp_num: str,
        *,
        solo_activos: bool = False,
    ) -> bool:
        """Verifica con consulta ligera si existe al menos un reporte directo."""
        boss_num_norm = normalizar_emp_num(boss_emp_num)
        _validar_bandera_booleana(solo_activos, "solo_activos")

        consulta = (
            select(literal(1))
            .select_from(EmpleadoRegistroModel)
            .where(EmpleadoRegistroModel.boss_id == boss_num_norm)
        )
        if solo_activos:
            consulta = consulta.where(
                EmpleadoRegistroModel.is_active.is_(True)
            )
        consulta = consulta.limit(1)

        with manejar_errores_persistencia():
            return db.session.execute(consulta).scalar_one_or_none() is not None

    @staticmethod
    def _convertir_a_entidad(
        modelo: EmpleadoRegistroModel,
    ) -> EmpleadoRegistro:
        """Convierte un modelo ORM Empleados en entidad pura de dominio."""
        return EmpleadoRegistro(
            emp_ID=modelo.emp_ID,
            emp_num=modelo.emp_num,
            emp_reg=modelo.emp_reg,
            emp_fname=modelo.emp_fname,
            emp_lname=modelo.emp_lname,
            emp_pos=modelo.emp_pos,
            is_active=bool(modelo.is_active),
            boss_id=modelo.boss_id,
        )


class RepositorioUsuariosSQLAlchemy(RepositorioUsuarios):
    """Adaptador SQLAlchemy para la tabla Usuarios (relación 1:1)."""

    def guardar(self, usuario: Usuario) -> Usuario:
        """Inserta una cuenta y devuelve la entidad con usr_ID asignado."""
        if not isinstance(usuario, Usuario):
            raise TypeError("Se esperaba una instancia de Usuario.")

        modelo = UsuarioModel(
            usr_name=usuario.usr_name,
            usr_pwd=usuario.usr_pwd,
            usr_empnum=usuario.usr_empnum,
        )

        with manejar_errores_persistencia():
            db.session.add(modelo)
            db.session.commit()
            return self._convertir_a_entidad(modelo)

    def obtener_por_usr_name(self, usr_name: str) -> Usuario | None:
        """Busca una cuenta por usr_name normalizado, o None."""
        usr_name_norm = normalizar_usr_name(usr_name)
        consulta = select(UsuarioModel).where(
            UsuarioModel.usr_name == usr_name_norm
        )

        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()

        if modelo is None:
            return None

        return self._convertir_a_entidad(modelo)

    def obtener_por_emp_num(self, emp_num: str) -> Usuario | None:
        """Busca la cuenta vinculada a un emp_num normalizado, o None."""
        emp_num_norm = normalizar_emp_num(emp_num)
        consulta = select(UsuarioModel).where(
            UsuarioModel.usr_empnum == emp_num_norm
        )

        with manejar_errores_persistencia():
            modelo = db.session.execute(consulta).scalar_one_or_none()

        if modelo is None:
            return None

        return self._convertir_a_entidad(modelo)

    def listar(self) -> list[Usuario]:
        """Lista las cuentas registradas ordenadas por usr_name ascendente."""
        consulta = select(UsuarioModel).order_by(UsuarioModel.usr_name.asc())

        with manejar_errores_persistencia():
            modelos = db.session.execute(consulta).scalars().all()

        return [
            self._convertir_a_entidad(modelo)
            for modelo in modelos
        ]

    @staticmethod
    def _convertir_a_entidad(modelo: UsuarioModel) -> Usuario:
        """Convierte un modelo ORM Usuarios en entidad pura de dominio."""
        return Usuario(
            usr_ID=modelo.usr_ID,
            usr_name=modelo.usr_name,
            usr_pwd=modelo.usr_pwd,
            usr_empnum=modelo.usr_empnum,
        )
"""
Puerto ABC para generación y verificación de hashes de contraseña.

Mantiene Werkzeug y cualquier librería criptográfica fuera de
src/domain/ y src/application/.
"""

from abc import ABC, abstractmethod


class HasherContrasenas(ABC):
    """Contrato para derivar y verificar hashes opacos de contraseña."""

    @abstractmethod
    def hashear(self, password_plano: str) -> str:
        """
        Genera un hash salteado apto para persistir en Usuarios.usr_pwd.

        No debe aplicar .strip() sobre la contraseña recibida.
        """
        raise NotImplementedError

    @abstractmethod
    def verificar(
        self,
        password_hash: str,
        password_plano: str,
    ) -> bool:
        """
        Verifica una contraseña plana contra un hash almacenado.

        Devuelve False ante entradas inválidas o hashes malformados, sin
        aplicar .strip() sobre la contraseña plana.
        """
        raise NotImplementedError
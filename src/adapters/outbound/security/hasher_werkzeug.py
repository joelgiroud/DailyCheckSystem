"""
Adaptador concreto del puerto HasherContrasenas basado en Werkzeug.

Reside en src/adapters/outbound/security/ para preservar la pureza
hexagonal de src/domain/, src/application/ y tests/unit/.
"""

from werkzeug.security import check_password_hash, generate_password_hash

from src.application.ports.seguridad import HasherContrasenas
from src.domain.identidad import MAX_LONGITUD_USR_PWD


class HasherWerkzeug(HasherContrasenas):
    """Implementación Werkzeug de hashing salteado y verificación."""

    def __init__(self, method: str = "scrypt") -> None:
        if not isinstance(method, str) or not method.strip():
            raise ValueError("El método de hashing debe ser un texto no vacío.")
        self._method = method.strip()

    def hashear(self, password_plano: str) -> str:
        """
        Genera un hash Werkzeug preservando la contraseña cruda (sin .strip()).
        """
        if not isinstance(password_plano, str):
            raise ValueError("La contraseña debe ser texto.")
        if not password_plano.strip():
            raise ValueError("La contraseña es obligatoria.")

        password_hash = generate_password_hash(
            password_plano,
            method=self._method,
        )
        if len(password_hash) > MAX_LONGITUD_USR_PWD:
            raise ValueError(
                f"El hash generado excede el límite permitido "
                f"({MAX_LONGITUD_USR_PWD} caracteres)."
            )
        return password_hash

    def verificar(
        self,
        password_hash: str,
        password_plano: str,
    ) -> bool:
        """
        Verifica password_plano sin aplicar .strip() contra password_hash.

        Devuelve False ante tipos inválidos, cadenas vacías/solo espacios
        o hashes malformados.
        """
        if not isinstance(password_hash, str) or not isinstance(
            password_plano, str
        ):
            return False
        if not password_hash.strip() or not password_plano.strip():
            return False

        try:
            return bool(check_password_hash(password_hash, password_plano))
        except (TypeError, ValueError):
            return False
"""
Utilidades HTTP de sesión, CSRF, redirección segura y RBAC derivado.

Solo depende de la librería estándar, Flask y contratos puros de la capa
de aplicación/dominio (sin SQLAlchemy, SQLite ni Werkzeug).
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
import hmac
import posixpath
import secrets
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from flask import g, redirect, render_template, request, session, url_for

from src.application.exceptions import PermisoDenegadoError
from src.application.use_cases.autorizacion import AutorizacionJerarquia
from src.domain.identidad import EmpleadoRegistro

CLAVE_SESION_EMP_NUM = "emp_num"
CLAVE_SESION_USR_NAME = "usr_name"
CLAVE_SESION_CSRF = "csrf_token"
CAMPO_CSRF = "csrf_token"

_BYTES_TOKEN_CSRF = 32
_RUTAS_BLOQUEADAS_NEXT: frozenset[str] = frozenset({"/login", "/logout"})


@dataclass(frozen=True)
class UsuarioSesion:
    """Datos seguros del usuario revalidado en DB para el request actual."""

    emp_num: str
    usr_name: str
    emp_fname: str
    emp_lname: str
    emp_pos: str
    emp_reg: str
    boss_id: str | None
    es_supervisor: bool

    @property
    def nombre_completo(self) -> str:
        """Devuelve nombre y apellido combinados para vistas."""
        return f"{self.emp_fname} {self.emp_lname}".strip()


def _es_token_csrf_session_valido(token: object) -> bool:
    """Verifica que el token almacenado en sesión sea ASCII usable."""
    if not isinstance(token, str) or not token.strip():
        return False
    if not token.isascii():
        return False
    return not any(ord(char) < 32 or ord(char) == 127 for char in token)


def obtener_o_crear_csrf_token() -> str:
    """Obtiene el token CSRF vigente de la sesión o genera uno nuevo."""
    actual = session.get(CLAVE_SESION_CSRF)
    if _es_token_csrf_session_valido(actual):
        return actual
    return rotar_csrf_token()


def rotar_csrf_token() -> str:
    """Reemplaza el token CSRF de la sesión por uno aleatorio nuevo."""
    token = secrets.token_urlsafe(_BYTES_TOKEN_CSRF)
    session[CLAVE_SESION_CSRF] = token
    return token


def validar_csrf_token(
    token_esperado: object,
    token_recibido: object,
) -> bool:
    """
    Compara dos tokens CSRF en bytes UTF-8 con tiempo constante.

    Rechaza tipos distintos de str, cadenas vacías o solo espacios y
    cualquier error de codificación sin lanzar TypeError.
    """
    if not isinstance(token_esperado, str) or not isinstance(
        token_recibido,
        str,
    ):
        return False
    if not token_esperado.strip() or not token_recibido.strip():
        return False

    try:
        esperado_bytes = token_esperado.encode("utf-8")
        recibido_bytes = token_recibido.encode("utf-8")
    except UnicodeEncodeError:
        return False

    return hmac.compare_digest(esperado_bytes, recibido_bytes)


def validar_csrf_peticion_actual() -> bool:
    """Valida que exista exactamente un campo csrf_token coincidente."""
    valores = request.form.getlist(CAMPO_CSRF)
    if len(valores) != 1:
        return False
    return validar_csrf_token(session.get(CLAVE_SESION_CSRF), valores[0])


def limpiar_sesion_y_rotar_csrf() -> str:
    """
    Limpia completamente la cookie de sesión y rota el token CSRF.

    Cualquier llamada a flash() debe ejecutarse después de esta función.
    """
    session.clear()
    return rotar_csrf_token()


def obtener_usuario_actual() -> UsuarioSesion | None:
    """Devuelve el usuario revalidado en el request actual o None."""
    usuario = getattr(g, "usuario_actual", None)
    return usuario if isinstance(usuario, UsuarioSesion) else None


def validar_next_url(valor: object) -> str | None:
    """
    Valida que el destino de redirección sea interno y sin bucles.

    Bloquea esquemas externos, autoridades (//, ///), barras invertidas
    (/\\, \\/), caracteres de control ASCII y destinos /login o /logout.
    """
    if not isinstance(valor, str) or not valor:
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in valor):
        return None

    candidato = valor.strip()
    if not candidato or "\\" in candidato:
        return None
    if not candidato.startswith("/") or candidato.startswith("//"):
        return None

    partes = urlsplit(candidato)
    if partes.scheme or partes.netloc:
        return None
    if not partes.path.startswith("/") or partes.path.startswith("//"):
        return None

    ruta_resuelta = posixpath.normpath(partes.path)
    if ruta_resuelta.startswith("//"):
        return None

    ruta_comparacion = ruta_resuelta.rstrip("/").lower() or "/"
    if ruta_comparacion in _RUTAS_BLOQUEADAS_NEXT:
        return None
    if ruta_comparacion.startswith(("/login/", "/logout/")):
        return None

    return urlunsplit(("", "", partes.path, partes.query, ""))


def renderizar_error(
    titulo: str,
    mensaje: str,
    codigo_http: int,
    *,
    mostrar_sidebar: bool | None = None,
) -> tuple[str, int]:
    """Renderiza una vista de error segura sin filtrar detalles internos."""
    if mostrar_sidebar is None:
        mostrar_sidebar = obtener_usuario_actual() is not None
    return (
        render_template(
            "error.html",
            titulo=titulo,
            mensaje=mensaje,
            codigo_http=codigo_http,
            mostrar_sidebar=mostrar_sidebar,
        ),
        codigo_http,
    )


def _redirigir_a_login() -> Any:
    """Redirige a /login preservando next solo en peticiones GET/HEAD."""
    if request.method in ("GET", "HEAD"):
        crudo = (
            request.full_path
            if request.query_string
            else request.path
        )
        next_url = validar_next_url(crudo)
        if next_url and next_url != "/":
            return redirect(url_for("web.login_get", next=next_url))
    return redirect(url_for("web.login_get"))


def proteger_csrf(vista: Callable[..., Any]) -> Callable[..., Any]:
    """Decorador que exige token CSRF válido y responde 403 fijo si falla."""

    @wraps(vista)
    def envuelta(*args: Any, **kwargs: Any) -> Any:
        if not validar_csrf_peticion_actual():
            return renderizar_error(
                "Solicitud no válida",
                "Solicitud inválida o expirada. "
                "Recarga la página e intenta nuevamente.",
                403,
            )
        return vista(*args, **kwargs)

    return envuelta


def requerir_sesion(vista: Callable[..., Any]) -> Callable[..., Any]:
    """Decorador que exige sesión revalidada y activa en el request actual."""

    @wraps(vista)
    def envuelta(*args: Any, **kwargs: Any) -> Any:
        if obtener_usuario_actual() is None:
            return _redirigir_a_login()
        return vista(*args, **kwargs)

    return envuelta


def requerir_supervisor(vista: Callable[..., Any]) -> Callable[..., Any]:
    """
    Decorador RBAC derivado dinámicamente de boss_id.

    Exige sesión activa (302 a /login si falta) y es_supervisor=True
    (lanza PermisoDenegadoError -> 403 si es False).
    """

    @wraps(vista)
    def envuelta(*args: Any, **kwargs: Any) -> Any:
        usuario = obtener_usuario_actual()
        if usuario is None:
            return _redirigir_a_login()
        if usuario.es_supervisor is not True:
            raise PermisoDenegadoError(
                "No tienes permisos para acceder a este recurso."
            )
        return vista(*args, **kwargs)

    return envuelta


def exigir_gestion_sobre(
    autorizacion: AutorizacionJerarquia,
    target_emp_num: str,
) -> tuple[EmpleadoRegistro, EmpleadoRegistro]:
    """
    Helper RBAC reutilizable para futuros endpoints sobre un empleado objetivo.
    """
    usuario = obtener_usuario_actual()
    if usuario is None:
        raise PermisoDenegadoError(
            "Debes iniciar sesión para realizar esta operación."
        )
    return autorizacion.exigir_gestion_sobre_empleado(
        usuario.emp_num,
        target_emp_num,
    )
"""
Helpers puros compartidos por los casos de uso que registran Factos.

Incluyen manejo de reloj UTC aware inyectable, verificación del catálogo
Acciones, serialización JSON determinista y sanitización de texto para
evitar persistir secretos o caracteres de control en auditoría.
"""

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
import json
import re

from src.application.exceptions import AccionNoDisponibleError
from src.application.ports.auditoria import RepositorioAcciones
from src.domain.acciones import NOMBRES_ACCIONES, AccionId
from src.domain.auditoria import Accion
from src.domain.normalizadores import MAX_LONGITUD_USR_NAME

RelojUTC = Callable[[], datetime]

_PATRON_USR_NAME_AUDITORIA = re.compile(
    rf"^[a-z0-9._@-]{{1,{MAX_LONGITUD_USR_NAME}}}$"
)


def reloj_utc_actual() -> datetime:
    """Devuelve la marca de tiempo actual consciente de zona horaria (UTC)."""
    return datetime.now(timezone.utc)


def obtener_instante_utc(reloj: RelojUTC) -> datetime:
    """
    Invoca el reloj inyectado exigiendo una instancia datetime aware.

    Normaliza el instante resultante a UTC antes de construir un Facto.
    """
    if not callable(reloj):
        raise TypeError("El reloj inyectado debe ser invocable.")

    instante = reloj()
    if not isinstance(instante, datetime):
        raise TypeError(
            "El reloj debe devolver una instancia de datetime."
        )
    if instante.tzinfo is None or instante.utcoffset() is None:
        raise ValueError(
            "El reloj debe devolver una marca de tiempo con zona horaria "
            "(aware)."
        )
    return instante.astimezone(timezone.utc)


def resolver_accion(
    repositorio_acciones: RepositorioAcciones,
    accion_id: AccionId,
) -> Accion:
    """
    Verifica que accion_id exista en Acciones y conserve su acc_name esperado.
    """
    if not isinstance(accion_id, AccionId) or accion_id not in NOMBRES_ACCIONES:
        raise AccionNoDisponibleError(
            "La acción solicitada no forma parte del catálogo del MVP."
        )

    nombre_esperado = NOMBRES_ACCIONES[accion_id]
    accion = repositorio_acciones.obtener_por_id(int(accion_id))
    if accion is None:
        raise AccionNoDisponibleError(
            f"La acción {int(accion_id)} ({nombre_esperado}) no está "
            f"disponible en el catálogo."
        )
    if accion.acc_name != nombre_esperado:
        raise AccionNoDisponibleError(
            f"La acción {int(accion_id)} no coincide con el nombre esperado "
            f"({nombre_esperado})."
        )
    return accion


def serializar_detalle_facto(payload: Mapping[str, object]) -> str:
    """Serializa el detalle de Factos como JSON compacto y determinista."""
    return json.dumps(
        dict(payload),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def contiene_caracteres_control(
    texto: str,
    *,
    permitir_saltos_y_tab: bool = False,
) -> bool:
    """Detecta caracteres de control ASCII (0x00–0x1F y 0x7F)."""
    for caracter in texto:
        codigo = ord(caracter)
        if permitir_saltos_y_tab and codigo in (9, 10):
            continue
        if codigo < 32 or codigo == 127:
            return True
    return False


def sanitizar_usr_name_para_auditoria(
    usr_name: object,
    *,
    cuenta_existente: bool = False,
) -> tuple[str | None, bool]:
    """
    Sanitiza usr_name antes de guardarlo en la tabla append-only Factos.

    Devuelve (valor_seguro, fue_redactado). Para cuentas inexistentes solo
    conserva identificadores ASCII simples (^[a-z0-9._@-]{1,80}$) a fin de
    evitar almacenar contraseñas pegadas accidentalmente en el campo usuario.
    """
    if usr_name is None:
        return None, False

    if not isinstance(usr_name, str):
        return None, True

    recortado = usr_name.strip().lower()
    if not recortado:
        return (None, True) if cuenta_existente else (None, False)

    if cuenta_existente:
        if len(recortado) > MAX_LONGITUD_USR_NAME:
            return None, True
        if contiene_caracteres_control(recortado):
            return None, True
        return recortado, False

    if _PATRON_USR_NAME_AUDITORIA.fullmatch(recortado) is None:
        return None, True

    return recortado, False
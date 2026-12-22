"""
Verificación AST de pureza hexagonal en src/domain/, src/application/ y
tests/unit/, más ausencia de SMTP real en SolicitarContactoTI.
"""

import ast
from pathlib import Path

RAIZ_PROYECTO = Path(__file__).resolve().parents[2]
MODULOS_PROHIBIDOS = frozenset(
    {
        "flask",
        "flask_sqlalchemy",
        "sqlalchemy",
        "sqlite3",
        "werkzeug",
    }
)


def _extraer_imports_prohibidos(
    archivo: Path,
    prohibidos: frozenset[str],
) -> list[tuple[int, str]]:
    """Devuelve (línea, módulo) para cualquier import prohibido en el AST."""
    arbol = ast.parse(
        archivo.read_text(encoding="utf-8"),
        filename=str(archivo),
    )
    hallazgos: list[tuple[int, str]] = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            for alias in nodo.names:
                raiz = alias.name.split(".")[0]
                if raiz in prohibidos:
                    hallazgos.append((nodo.lineno, alias.name))
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            raiz = nodo.module.split(".")[0]
            if raiz in prohibidos:
                hallazgos.append((nodo.lineno, nodo.module))
    return hallazgos


def test_pureza_hexagonal_sin_imports_infraestructura() -> None:
    """Cero imports de Flask/SQLAlchemy/SQLite/Werkzeug en núcleo y unit tests."""
    infracciones: list[str] = []
    for relativa in ("src/domain", "src/application", "tests/unit"):
        carpeta = RAIZ_PROYECTO / relativa
        assert carpeta.is_dir(), f"Carpeta no encontrada: {carpeta}"
        for archivo in sorted(carpeta.rglob("*.py")):
            hallazgos = _extraer_imports_prohibidos(
                archivo,
                MODULOS_PROHIBIDOS,
            )
            for linea, modulo in hallazgos:
                ruta_rel = archivo.relative_to(RAIZ_PROYECTO).as_posix()
                infracciones.append(f"{ruta_rel}:{linea} importa '{modulo}'")

    assert not infracciones, (
        "Se encontraron imports prohibidos:\n" + "\n".join(infracciones)
    )


def test_solicitar_contacto_sin_dependencia_smtp() -> None:
    """El caso de uso Request_cont del MVP no importa smtplib."""
    archivo = (
        RAIZ_PROYECTO
        / "src"
        / "application"
        / "use_cases"
        / "solicitar_contacto.py"
    )
    hallazgos = _extraer_imports_prohibidos(archivo, frozenset({"smtplib"}))
    assert hallazgos == []
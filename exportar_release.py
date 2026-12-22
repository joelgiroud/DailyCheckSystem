"""Genera un consolidado Markdown limpio de la release del proyecto Sistema Check.

Guardar FUERA de 'Plantilla flask/' (en la carpeta padre) y ejecutar desde la raíz
del proyecto usando el intérprete del entorno virtual:

    .\env\Scripts\python.exe ..\exportar_release.py
    .\env\Scripts\python.exe ..\exportar_release.py --tag v1.0-MVP --verify --backup
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import re
import subprocess
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

EXCLUDE_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".idea",
    ".vscode",
    "htmlcov",
    ".tox",
    "dist",
    "build",
    "eggs",
    "instance",
    "backups_check",
}

EXCLUDE_FILE_PREFIXES = (
    "contexto_c",
    "consolidado_",
    "snapshot_",
    "release_v",
    "backup_",
)

EXCLUDE_EXACT_FILES = {
    "consolidar.py",
    "preparar_commit.py",
    "exportar_release.py",
    "fase 0 - estructura.txt",
}

SECRET_NAMES = {
    ".env",
    ".env.local",
    ".env.development",
    ".env.production",
    ".env.staging",
}

EXCLUDE_EXTS = {
    ".pyc",
    ".pyo",
    ".pyd",
    ".log",
    ".tmp",
    ".bak",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".db-wal",
    ".db-shm",
    ".sqlite-journal",
    ".zip",
    ".tar",
    ".gz",
    ".7z",
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".webp",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".pem",
    ".key",
    ".pfx",
}

TEXT_EXTS = {
    ".py",
    ".html",
    ".htm",
    ".css",
    ".js",
    ".mjs",
    ".svg",
    ".md",
    ".txt",
    ".ini",
    ".cfg",
    ".toml",
    ".json",
    ".yaml",
    ".yml",
    ".sql",
    ".ps1",
    ".bat",
    ".sh",
}

TEXT_NAMES = {
    ".gitignore",
    ".gitattributes",
    ".env.example",
    "makefile",
    "dockerfile",
    "procfile",
}

LANG_BY_EXT = {
    ".py": "python",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".js": "javascript",
    ".mjs": "javascript",
    ".svg": "xml",
    ".md": "markdown",
    ".ini": "ini",
    ".cfg": "ini",
    ".toml": "toml",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".sql": "sql",
    ".ps1": "powershell",
    ".txt": "text",
}

HEX_FORBIDDEN = {"flask", "flask_sqlalchemy", "sqlalchemy", "sqlite3", "werkzeug"}
HEX_DIRS = ("src/domain", "src/application", "tests/unit")
MAX_FILE_BYTES = 500 * 1024


def es_dir_excluido(nombre: str) -> bool:
    low = nombre.lower()
    if low in EXCLUDE_DIRS:
        return True
    if low.endswith(".egg-info") or low.startswith("_tmp_"):
        return True
    return False


def es_secreto(nombre: str) -> bool:
    low = nombre.lower()
    if low in SECRET_NAMES:
        return True
    if low.startswith(".env.") and low != ".env.example":
        return True
    return False


def motivo_exclusion_archivo(path: Path) -> str | None:
    low = path.name.lower()
    ext = path.suffix.lower()
    if es_secreto(path.name):
        return "secreto (.env)"
    if low in EXCLUDE_EXACT_FILES or any(low.startswith(p) for p in EXCLUDE_FILE_PREFIXES):
        return "herramienta/salida temporal"
    if ext in EXCLUDE_EXTS:
        return f"binario/generado ({ext})"
    if low not in TEXT_NAMES and ext not in TEXT_EXTS:
        return f"extensión no incluida ({ext or 'sin extensión'})"
    return None


def construir_arbol(raiz: Path, prefix: str = "") -> list[str]:
    lineas: list[str] = []
    entradas = []
    for item in raiz.iterdir():
        if item.is_dir():
            if not es_dir_excluido(item.name):
                entradas.append(item)
        else:
            if motivo_exclusion_archivo(item) is None:
                entradas.append(item)

    entradas.sort(key=lambda p: (not p.is_dir(), p.name.lower()))
    total = len(entradas)
    for idx, item in enumerate(entradas):
        es_ultimo = idx == total - 1
        conector = "+-- " if es_ultimo else "|-- "
        siguiente = f"{prefix}{'    ' if es_ultimo else '|   '}"
        if item.is_dir():
            lineas.append(f"{prefix}{conector}{item.name}/")
            lineas.extend(construir_arbol(item, siguiente))
        else:
            kb = item.stat().st_size / 1024
            lineas.append(f"{prefix}{conector}{item.name} ({kb:.1f} KB)")
    return lineas


def clave_orden(rel_posix: str) -> tuple[int, str]:
    if "/" not in rel_posix:
        return (0, rel_posix.lower())
    if rel_posix.startswith("docs/"):
        return (1, rel_posix.lower())
    if rel_posix.startswith("src/config/"):
        return (2, rel_posix.lower())
    if rel_posix.startswith("src/domain/"):
        return (3, rel_posix.lower())
    if rel_posix.startswith("src/application/"):
        return (4, rel_posix.lower())
    if rel_posix.startswith("src/adapters/"):
        return (5, rel_posix.lower())
    if rel_posix.startswith("src/"):
        return (6, rel_posix.lower())
    if rel_posix.startswith("templates/"):
        return (7, rel_posix.lower())
    if rel_posix.startswith("static/"):
        return (8, rel_posix.lower())
    if rel_posix.startswith("tests/"):
        return (9, rel_posix.lower())
    return (10, rel_posix.lower())


def bloque_codigo(contenido: str, lang: str = "") -> str:
    max_ticks = max((len(m.group(0)) for m in re.finditer(r"`+", contenido)), default=0)
    cerca = "`" * max(3, max_ticks + 1)
    cuerpo = contenido if (contenido == "" or contenido.endswith("\n")) else contenido + "\n"
    return f"{cerca}{lang}\n{cuerpo}{cerca}"


def ejecutar(cmd: list[str], cwd: Path) -> tuple[int, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    salida = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()
    return proc.returncode, salida


def checar_pureza_ast(raiz: Path) -> list[str]:
    hallazgos: list[str] = []
    for base in HEX_DIRS:
        carpeta = raiz / base
        if not carpeta.exists():
            continue
        for py in sorted(carpeta.rglob("*.py")):
            rel = py.relative_to(raiz).as_posix()
            try:
                arbol = ast.parse(py.read_text(encoding="utf-8"))
            except Exception as exc:
                hallazgos.append(f"{rel}: error al parsear AST ({exc})")
                continue
            for nodo in ast.walk(arbol):
                if isinstance(nodo, ast.Import):
                    for alias in nodo.names:
                        if alias.name.split(".")[0] in HEX_FORBIDDEN:
                            hallazgos.append(f"{rel}:{nodo.lineno} -> import {alias.name}")
                elif isinstance(nodo, ast.ImportFrom) and nodo.module:
                    if nodo.module.split(".")[0] in HEX_FORBIDDEN:
                        hallazgos.append(f"{rel}:{nodo.lineno} -> from {nodo.module} import ...")
    return hallazgos


def crear_backup_zip(raiz: Path, tag: str, stamp: str) -> Path:
    backup_dir = raiz.parent / "backups_check"
    backup_dir.mkdir(parents=True, exist_ok=True)
    zip_path = backup_dir / f"backup_{tag}_{stamp}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(raiz.rglob("*")):
            if item.is_dir():
                continue
            rel = item.relative_to(raiz)
            if any(es_dir_excluido(parte) for parte in rel.parts[:-1]):
                continue
            if es_secreto(item.name):
                continue
            if item.suffix.lower() in {".pyc", ".pyo", ".pyd"}:
                continue
            zf.write(item, arcname=rel.as_posix())
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Exporta consolidado final del proyecto Check.")
    parser.add_argument("--tag", default="v1.0-MVP", help="Etiqueta de release (default: v1.0-MVP)")
    parser.add_argument("--out", default="", help="Ruta de salida (default: ../release_<tag>_Sistema_Check.md)")
    parser.add_argument("--verify", action="store_true", help="Ejecuta compileall y pytest -q")
    parser.add_argument("--backup", action="store_true", help="Crea respaldo .zip limpio en ../backups_check/")
    args = parser.parse_args()

    raiz = Path.cwd().resolve()
    if not (raiz / "app.py").exists() or not (raiz / "src").is_dir():
        print("ERROR: Ejecuta este script desde la raíz de 'Plantilla flask'.", file=sys.stderr)
        return 1

    ahora = dt.datetime.now()
    stamp = ahora.strftime("%Y%m%d_%H%M%S")
    tag_limpio = re.sub(r"[^A-Za-z0-9._-]+", "_", args.tag)
    out_path = Path(args.out).resolve() if args.out else raiz.parent / f"release_{tag_limpio}_Sistema_Check.md"

    py_exe = Path(sys.executable)
    en_venv = "env" in {p.lower() for p in py_exe.parts} or sys.prefix != sys.base_prefix
    if not en_venv:
        print(
            "AVISO: No parece que estés usando el env\\ virtual; pip freeze podría reflejar el Python global.",
            file=sys.stderr,
        )

    backup_info = "no ejecutado"
    if args.backup:
        zip_path = crear_backup_zip(raiz, tag_limpio, stamp)
        backup_info = f"{zip_path} ({zip_path.stat().st_size / 1024:.1f} KB)"

    # Escaneo de archivos
    incluidos: list[tuple[Path, str, str]] = []
    vacios: list[str] = []
    omitidos: list[tuple[str, str]] = []
    dirs_omitidos: list[str] = []
    resumen_ext: dict[str, list[int]] = defaultdict(lambda: [0, 0])

    for item in sorted(raiz.rglob("*"), key=lambda p: p.as_posix().lower()):
        rel_parts = item.relative_to(raiz).parts
        if item.is_dir():
            if len(rel_parts) == 1 and es_dir_excluido(item.name):
                dirs_omitidos.append(f"{rel_parts[0]}/")
            elif es_dir_excluido(item.name) and not any(es_dir_excluido(p) for p in rel_parts[:-1]):
                dirs_omitidos.append(item.relative_to(raiz).as_posix() + "/")
            continue

        if any(es_dir_excluido(p) for p in rel_parts[:-1]):
            continue

        rel = item.relative_to(raiz).as_posix()
        motivo = motivo_exclusion_archivo(item)
        if motivo is not None:
            omitidos.append((rel, motivo))
            continue

        size = item.stat().st_size
        if size > MAX_FILE_BYTES:
            omitidos.append((rel, f"supera {MAX_FILE_BYTES // 1024} KB ({size} bytes)"))
            continue

        raw = item.read_bytes()
        if b"\x00" in raw:
            omitidos.append((rel, "contiene bytes nulos (binario)"))
            continue

        try:
            texto = raw.decode("utf-8")
        except UnicodeDecodeError:
            omitidos.append((rel, "no es UTF-8 válido"))
            continue

        ext_key = item.suffix.lower() or "(sin extensión)"
        resumen_ext[ext_key][0] += 1
        resumen_ext[ext_key][1] += size

        if size == 0:
            vacios.append(rel)
        else:
            incluidos.append((item, rel, texto))

    incluidos.sort(key=lambda t: clave_orden(t[1]))

    # Dependencias del intérprete activo
    rc_pip, pip_freeze = ejecutar([sys.executable, "-m", "pip", "freeze"], raiz)
    if rc_pip != 0 or not pip_freeze:
        pip_freeze = f"(pip freeze exit={rc_pip})\n{pip_freeze}".strip()

    # Pureza hexagonal
    hallazgos_ast = checar_pureza_ast(raiz)

    # Verificación opcional
    bloque_verificacion: list[str] = []
    if args.verify:
        rc_comp, out_comp = ejecutar([sys.executable, "-m", "compileall", "-q", "src", "app.py", "tests"], raiz)
        bloque_verificacion.append(f"- `compileall`: exit={rc_comp}" + (f" (`{out_comp}`)" if out_comp else " (sin errores)"))
        rc_test, out_test = ejecutar([sys.executable, "-m", "pytest", "-q"], raiz)
        bloque_verificacion.append(f"- `pytest -q`: exit={rc_test}")
        bloque_verificacion.append(bloque_codigo(out_test, "text"))
    else:
        bloque_verificacion.append("- No ejecutado en este script (usa `--verify` para incluir `compileall` y `pytest -q`).")

    # Construcción del Markdown
    md: list[str] = []
    md.append(f"# Sistema Check — Release {args.tag} (Consolidado Final)")
    md.append("")
    md.append(f"- **Generado:** {ahora.strftime('%Y-%m-%d %H:%M:%S')}")
    md.append(f"- **Etiqueta:** `{args.tag}`")
    md.append(f"- **Intérprete:** `{sys.executable}` (Python {sys.version.split()[0]}, venv={'sí' if en_venv else 'NO - verificar'})")
    md.append(f"- **Archivos con contenido incluidos:** {len(incluidos)}")
    md.append(f"- **Archivos vacíos (0 bytes):** {len(vacios)}")
    md.append(f"- **Archivos omitidos:** {len(omitidos)} | **Carpetas omitidas:** {len(dirs_omitidos)}")
    md.append(f"- **Backup .zip:** `{backup_info}`")
    md.append("")

    md.append("## 1. Verificación y pureza hexagonal")
    md.extend(bloque_verificacion)
    if hallazgos_ast:
        md.append(f"- **Pureza AST (`{', '.join(HEX_DIRS)}`):** {len(hallazgos_ast)} hallazgo(s):")
        for h in hallazgos_ast:
            md.append(f"  - `{h}`")
    else:
        md.append(f"- **Pureza AST (`{', '.join(HEX_DIRS)}`):** limpio (0 imports prohibidos).")
    md.append("")

    md.append("## 2. Árbol limpio del directorio")
    arbol_lineas = [f"{raiz.name}/"] + construir_arbol(raiz)
    md.append(bloque_codigo("\n".join(arbol_lineas), "text"))
    md.append("")

    md.append("## 3. Resumen por extensión (archivos incluidos)")
    resumen_lineas = [
        f"{ext:<18} {cnt:>4} archivo(s)   {b / 1024:>8.1f} KB"
        for ext, (cnt, b) in sorted(resumen_ext.items(), key=lambda kv: (-kv[1][0], kv[0]))
    ]
    md.append(bloque_codigo("\n".join(resumen_lineas), "text"))
    md.append("")

    md.append("## 4. Archivos vacíos (0 bytes)")
    if vacios:
        md.extend(f"- `{v}`" for v in vacios)
    else:
        md.append("- (ninguno)")
    md.append("")

    md.append("## 5. Carpetas y archivos omitidos")
    if dirs_omitidos:
        md.append("**Carpetas:** " + ", ".join(f"`{d}`" for d in sorted(dirs_omitidos)))
    if omitidos:
        for rel, motivo in omitidos:
            md.append(f"- `{rel}` — {motivo}")
    elif not dirs_omitidos:
        md.append("- (ninguno)")
    md.append("")

    md.append("## 6. Dependencias (`pip freeze` del intérprete activo)")
    md.append(bloque_codigo(pip_freeze, "text"))
    md.append("")

    md.append("## 7. Índice de archivos incluidos")
    for item, rel, _ in incluidos:
        md.append(f"- `{rel}` ({item.stat().st_size / 1024:.1f} KB)")
    md.append("")

    md.append("## 8. Código y documentación íntegros")
    for item, rel, texto in incluidos:
        ext = item.suffix.lower()
        lang = LANG_BY_EXT.get(ext, "")
        md.append(f"### `{rel}` ({item.stat().st_size / 1024:.1f} KB)")
        md.append(bloque_codigo(texto, lang))
        md.append("")

    contenido_final = "\n".join(md)
    out_path.write_text(contenido_final, encoding="utf-8", newline="\n")
    size_bytes = out_path.stat().st_size
    print(
        f"Listo: {out_path}\n"
        f"Tamaño: {size_bytes / 1024:.1f} KB (~{size_bytes // 4:,} tokens aprox.) | "
        f"Incluidos: {len(incluidos)} | Vacíos: {len(vacios)} | Omitidos: {len(omitidos)} | "
        f"AST: {'limpio' if not hallazgos_ast else f'{len(hallazgos_ast)} hallazgo(s)'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
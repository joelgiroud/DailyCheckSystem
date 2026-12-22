"""
Pruebas aisladas del adaptador HasherWerkzeug y paridad de AccionId con
CATALOGO_ACCIONES de seed.py (sin levantar Flask ni SQLite).
"""

import pytest

from src.adapters.outbound.persistence.seed import CATALOGO_ACCIONES
import src.adapters.outbound.security.hasher_werkzeug as hasher_module
from src.adapters.outbound.security.hasher_werkzeug import HasherWerkzeug
from src.application.ports.seguridad import HasherContrasenas
from src.domain.acciones import NOMBRES_ACCIONES, AccionId
from src.domain.identidad import MAX_LONGITUD_USR_PWD, Usuario


def test_hasher_werkzeug_cumple_puerto_sal_y_longitud() -> None:
    """Verifica contrato ABC, hash salteado scrypt y len <= 255."""
    hasher = HasherWerkzeug()
    assert isinstance(hasher, HasherContrasenas)

    hash_1 = hasher.hashear("ClaveMVP123")
    hash_2 = hasher.hashear("ClaveMVP123")

    assert hash_1 != "ClaveMVP123"
    assert hash_1 != hash_2
    assert hash_1.startswith("scrypt:")
    assert len(hash_1) <= MAX_LONGITUD_USR_PWD
    assert len(hash_2) <= MAX_LONGITUD_USR_PWD

    assert hasher.verificar(hash_1, "ClaveMVP123") is True
    assert hasher.verificar(hash_2, "ClaveMVP123") is True
    assert hasher.verificar(hash_1, "ClaveIncorrecta1") is False

    usuario = Usuario(
        usr_name="diego.torres",
        usr_pwd=hash_1,
        usr_empnum="E004",
    )
    assert hash_1 not in repr(usuario)
    assert "usr_pwd='***'" in repr(usuario)


@pytest.mark.parametrize("longitud", [8, 32, 128])
def test_hasher_werkzeug_respeta_max_longitud_usr_pwd(longitud: int) -> None:
    """Hashes generados para claves de 8, 32 y 128 chars caben en 255."""
    hasher = HasherWerkzeug()
    password = "A" * (longitud - 1) + "1"
    password_hash = hasher.hashear(password)

    assert len(password_hash) <= MAX_LONGITUD_USR_PWD
    assert hasher.verificar(password_hash, password) is True


def test_hasher_werkzeug_no_aplica_strip() -> None:
    """Conserva exactamente espacios iniciales/finales al hashear y verificar."""
    hasher = HasherWerkzeug()
    password_espacios = " ClaveMVP1 "
    password_hash = hasher.hashear(password_espacios)

    assert hasher.verificar(password_hash, password_espacios) is True
    assert hasher.verificar(password_hash, password_espacios.strip()) is False
    assert hasher.verificar(password_hash, " ClaveMVP1") is False


def test_hasher_werkzeug_validaciones_y_hash_malformado(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rechaza entradas inválidas/hash > 255 y devuelve False si malformado."""
    with pytest.raises(ValueError):
        HasherWerkzeug("")
    with pytest.raises(ValueError):
        HasherWerkzeug("   ")

    hasher = HasherWerkzeug()
    for password_invalida in (None, 12345, "", "   "):
        with pytest.raises(ValueError):
            hasher.hashear(password_invalida)  # type: ignore[arg-type]

    monkeypatch.setattr(
        hasher_module,
        "generate_password_hash",
        lambda _pwd, method="scrypt": "x" * (MAX_LONGITUD_USR_PWD + 1),
    )
    with pytest.raises(ValueError, match="255"):
        hasher.hashear("ClaveMVP123")

    monkeypatch.undo()
    hash_valido = hasher.hashear("ClaveMVP123")
    for h_invalido, p_invalida in (
        (None, "ClaveMVP123"),
        (hash_valido, None),
        ("", "ClaveMVP123"),
        ("   ", "ClaveMVP123"),
        (hash_valido, ""),
        (hash_valido, "   "),
        ("hash-malformado", "ClaveMVP123"),
        ("scrypt:32768:8:1$salt", "ClaveMVP123"),
        ("pbkdf2:sha256$corto", "ClaveMVP123"),
    ):
        assert (
            hasher.verificar(
                h_invalido,  # type: ignore[arg-type]
                p_invalida,  # type: ignore[arg-type]
            )
            is False
        )


def test_paridad_accion_id_dominio_con_catalogo_seed() -> None:
    """Garantiza no-deriva entre AccionId/NOMBRES_ACCIONES y seed.py."""
    esperado = [(acc_id, acc_name) for acc_id, acc_name, _ in CATALOGO_ACCIONES]
    actual = [(int(acc_id), NOMBRES_ACCIONES[acc_id]) for acc_id in AccionId]

    assert len(AccionId) == 11
    assert actual == esperado
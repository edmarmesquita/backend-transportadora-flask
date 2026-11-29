"""Fail-closed validation for explicitly isolated application test runs."""

import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url


_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


def _is_test_mode_enabled(environment):
    value = environment.get("ROTANZA_TEST_MODE")
    if value is None or not value.strip():
        return False

    normalized = value.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise RuntimeError("ROTANZA_TEST_MODE deve ser true/false ou 1/0.")


def _canonical_path(value, variable_name):
    if not value or not Path(value).is_absolute():
        raise RuntimeError(f"{variable_name} deve ser um caminho absoluto.")
    return Path(value).resolve(strict=False)


def _is_within(path, parent):
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_test_environment(
    environment=None,
    *,
    database_path,
    sqlalchemy_database_uri,
    upload_folder,
):
    """Validate app configuration before initialization can write anything.

    Production and ordinary development remain unchanged unless
    ROTANZA_TEST_MODE is explicitly enabled.
    """
    environment = os.environ if environment is None else environment
    if not _is_test_mode_enabled(environment):
        return None
    if environment.get("APP_ENV", "").strip().lower() != "test":
        raise RuntimeError("APP_ENV=test é obrigatório em modo de teste isolado.")

    database_url = environment.get("DATABASE_URL", "").strip()
    temporary_root_value = environment.get("ROTANZA_TEST_TEMP_ROOT", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL explícita é obrigatória em modo de teste.")
    if not temporary_root_value:
        raise RuntimeError(
            "ROTANZA_TEST_TEMP_ROOT é obrigatório em modo de teste."
        )
    if not environment.get("UPLOAD_FOLDER", "").strip():
        raise RuntimeError("UPLOAD_FOLDER explícito é obrigatório em modo de teste.")

    temporary_root = _canonical_path(
        temporary_root_value, "ROTANZA_TEST_TEMP_ROOT"
    )
    system_temp_root = Path(tempfile.gettempdir()).resolve(strict=True)
    if not temporary_root.exists() or not temporary_root.is_dir():
        raise RuntimeError("ROTANZA_TEST_TEMP_ROOT deve existir como diretório.")
    if not _is_within(temporary_root, system_temp_root):
        raise RuntimeError(
            "ROTANZA_TEST_TEMP_ROOT deve estar dentro do diretório temporário do sistema."
        )

    try:
        requested_url = make_url(database_url)
        effective_url = make_url(sqlalchemy_database_uri)
    except Exception as error:
        raise RuntimeError("DATABASE_URL inválida para teste isolado.") from error

    if requested_url.get_backend_name() != "sqlite" or requested_url.drivername != "sqlite":
        raise RuntimeError("DATABASE_URL deve usar SQLite sem driver alternativo.")
    if requested_url.username or requested_url.password or requested_url.host:
        raise RuntimeError("DATABASE_URL contém autoridade não autorizada.")
    if requested_url.query or urlsplit(database_url).fragment:
        raise RuntimeError("DATABASE_URL não pode conter opções ou fragmento.")
    if not requested_url.database or requested_url.database == ":memory:":
        raise RuntimeError("DATABASE_URL deve apontar para arquivo SQLite.")

    requested_database = _canonical_path(
        requested_url.database, "DATABASE_URL"
    )
    configured_database = _canonical_path(database_path, "config.DB_PATH")
    effective_database_value = effective_url.database
    if (
        effective_url.get_backend_name() != "sqlite"
        or effective_url.drivername != "sqlite"
        or effective_url.username
        or effective_url.password
        or effective_url.host
        or effective_url.query
        or urlsplit(sqlalchemy_database_uri).fragment
        or not effective_database_value
    ):
        raise RuntimeError("URI efetiva do SQLAlchemy não é SQLite simples.")
    effective_database = _canonical_path(
        effective_database_value, "URI efetiva do SQLAlchemy"
    )

    if not all(
        _is_within(path, temporary_root)
        for path in (requested_database, configured_database, effective_database)
    ):
        raise RuntimeError("Banco de teste deve estar dentro da raiz temporária.")
    if not (
        requested_database == configured_database == effective_database
    ):
        raise RuntimeError(
            "DATABASE_URL, config.DB_PATH e SQLAlchemy apontam para bancos diferentes."
        )
    if requested_database == temporary_root or requested_database.exists():
        raise RuntimeError(
            "O arquivo SQLite temporário deve ser novo e ainda não existir."
        )

    configured_upload = _canonical_path(upload_folder, "UPLOAD_FOLDER")
    environment_upload = _canonical_path(
        environment["UPLOAD_FOLDER"], "UPLOAD_FOLDER"
    )
    if configured_upload != environment_upload:
        raise RuntimeError("UPLOAD_FOLDER efetivo diverge do ambiente.")
    if configured_upload == temporary_root or not _is_within(
        configured_upload, temporary_root
    ):
        raise RuntimeError("UPLOAD_FOLDER deve estar dentro da raiz temporária.")

    return {
        "temporary_root": temporary_root,
        "database_path": requested_database,
        "upload_folder": configured_upload,
    }

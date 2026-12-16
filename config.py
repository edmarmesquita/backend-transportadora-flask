import os
import stat
import ntpath
from datetime import timedelta

from sqlalchemy.engine import make_url
from utils.ambiente_local import carregar_dotenv_local


carregar_dotenv_local()


def _obter_booleano_ambiente(nome, padrao=False):
    valor = os.environ.get(nome)

    if valor is None or not valor.strip():
        return padrao

    valor_normalizado = valor.strip().lower()

    if valor_normalizado in {"1", "true", "yes", "on"}:
        return True

    if valor_normalizado in {"0", "false", "no", "off"}:
        return False

    raise RuntimeError(
        f"{nome} deve ser true/false, 1/0, yes/no ou on/off."
    )


APP_HOST = os.environ.get("APP_HOST", "127.0.0.1").strip()

if not APP_HOST:
    raise RuntimeError("APP_HOST não pode ser vazio.")

_app_port_ambiente = os.environ.get("APP_PORT", "5000").strip()

try:
    APP_PORT = int(_app_port_ambiente)
except ValueError as erro:
    raise RuntimeError("APP_PORT deve ser um número inteiro.") from erro

if not 1 <= APP_PORT <= 65535:
    raise RuntimeError("APP_PORT deve estar entre 1 e 65535.")

FLASK_DEBUG = _obter_booleano_ambiente("FLASK_DEBUG", False)

APP_ENV = os.environ.get(
    "APP_ENV",
    os.environ.get("RAILWAY_ENVIRONMENT_NAME", "development")
).strip().lower()

if APP_ENV not in {"development", "test", "staging", "production"}:
    raise RuntimeError(
        "APP_ENV deve ser development, test, staging ou production."
    )

REDIS_URL = os.environ.get("REDIS_URL", "").strip()
REDIS_RATE_LIMIT_OBRIGATORIO = APP_ENV in {"staging", "production"}

if REDIS_RATE_LIMIT_OBRIGATORIO and not REDIS_URL:
    raise RuntimeError(
        "REDIS_URL é obrigatória em staging e produção."
    )

_trusted_proxy_hops_ambiente = os.environ.get(
    "TRUSTED_PROXY_HOPS",
    "0"
).strip()

try:
    TRUSTED_PROXY_HOPS = int(_trusted_proxy_hops_ambiente)
except ValueError as erro:
    raise RuntimeError(
        "TRUSTED_PROXY_HOPS deve ser um número inteiro."
    ) from erro

if TRUSTED_PROXY_HOPS < 0:
    raise RuntimeError("TRUSTED_PROXY_HOPS não pode ser negativo.")


JWT_SECRET_KEY = os.environ.get(
    "JWT_SECRET_KEY",
    ""
).strip()

if not JWT_SECRET_KEY:
    raise RuntimeError(
        "JWT_SECRET_KEY não configurada."
    )

if len(JWT_SECRET_KEY) < 32:
    raise RuntimeError(
        "JWT_SECRET_KEY deve possuir pelo menos 32 caracteres."
    )

JWT_ACCESS_TOKEN_EXPIRES = timedelta(hours=8)

CORS_ORIGINS_LOCAIS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174"
]

_cors_origins_ambiente = os.environ.get("CORS_ORIGINS")

if _cors_origins_ambiente is None:
    CORS_ORIGINS = CORS_ORIGINS_LOCAIS
else:
    CORS_ORIGINS = list(dict.fromkeys(
        origem.strip()
        for origem in _cors_origins_ambiente.split(",")
        if origem.strip()
    ))

    if not CORS_ORIGINS:
        raise RuntimeError("CORS_ORIGINS não contém origem válida.")

    if "*" in CORS_ORIGINS:
        raise RuntimeError("CORS_ORIGINS não permite wildcard.")

CORS_RESOURCES = {
    r"/api/*": {
        "origins": CORS_ORIGINS
    }
}
CORS_ALLOW_HEADERS = [
    "Content-Type",
    "Authorization"
]
CORS_METHODS = [
    "GET",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
    "OPTIONS"
]

ADMIN_BOOTSTRAP_NOME = os.environ.get(
    "ADMIN_BOOTSTRAP_NOME",
    ""
).strip()
ADMIN_BOOTSTRAP_USUARIO = os.environ.get(
    "ADMIN_BOOTSTRAP_USUARIO",
    ""
).strip()
ADMIN_BOOTSTRAP_EMAIL = os.environ.get(
    "ADMIN_BOOTSTRAP_EMAIL",
    ""
).strip()
ADMIN_BOOTSTRAP_SENHA = os.environ.get(
    "ADMIN_BOOTSTRAP_SENHA",
    ""
).strip()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def _caminho_canonico(path):
    """Canonical path with platform-aware case normalization and link resolution."""
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def _esta_contido(path, parent):
    """Return whether path is inside parent, including Windows case rules."""
    try:
        return os.path.commonpath([_caminho_canonico(path), _caminho_canonico(parent)]) == _caminho_canonico(parent)
    except (OSError, ValueError):
        return False


def _validar_caminho_sem_reparse_point(path):
    """Fail closed if any existing component is a symlink/junction/reparse point."""
    caminho = os.path.abspath(path)
    atual = os.path.splitdrive(caminho)[0] + os.sep
    relativo = caminho[len(atual):] if caminho.startswith(atual) else caminho
    cursor = atual
    for componente in relativo.split(os.sep):
        if not componente:
            continue
        cursor = os.path.join(cursor, componente)
        try:
            info = os.lstat(cursor)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            raise RuntimeError("POD_UPLOAD_FOLDER não pode atravessar symlinks ou pontos de reanálise.")


def _validar_pod_abaixo_localappdata(pod_path, localappdata, path_module=ntpath):
    """Apply the Windows private-root rule using Windows path semantics."""
    pod = path_module.normcase(path_module.realpath(path_module.abspath(pod_path)))
    base = path_module.normcase(path_module.realpath(path_module.abspath(localappdata)))
    try:
        comum = path_module.commonpath([pod, base])
    except (OSError, ValueError) as erro:
        raise RuntimeError("POD_UPLOAD_FOLDER deve estar sob LOCALAPPDATA.") from erro
    if comum != base or pod == base:
        raise RuntimeError("POD_UPLOAD_FOLDER deve estar estritamente sob LOCALAPPDATA.")
    return True


DB_PATH_LOCAL = os.path.join(BASE_DIR, "database.db")
_database_url_ambiente = os.environ.get("DATABASE_URL", "").strip()

if _database_url_ambiente:
    try:
        _database_url_analisada = make_url(_database_url_ambiente)
    except Exception as erro:
        raise RuntimeError("DATABASE_URL inválida.") from erro

    SQLALCHEMY_DATABASE_URI = _database_url_ambiente
else:
    _database_url_analisada = make_url("sqlite:///" + DB_PATH_LOCAL)
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + DB_PATH_LOCAL

if (
    _database_url_analisada.get_backend_name() == "sqlite"
    and _database_url_analisada.database
    and _database_url_analisada.database != ":memory:"
):
    DB_PATH = os.path.abspath(_database_url_analisada.database)
    USAR_COMPATIBILIDADE_SCHEMA_SQLITE = True
else:
    DB_PATH = DB_PATH_LOCAL
    USAR_COMPATIBILIDADE_SCHEMA_SQLITE = False

_upload_folder_ambiente = os.environ.get("UPLOAD_FOLDER", "").strip()

if _upload_folder_ambiente:
    UPLOAD_FOLDER = os.path.abspath(
        os.path.expanduser(_upload_folder_ambiente)
    )
else:
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "uploads")

_pod_upload_folder_ambiente = os.environ.get("POD_UPLOAD_FOLDER", "").strip()
if _pod_upload_folder_ambiente:
    POD_UPLOAD_FOLDER = os.path.abspath(
        os.path.expanduser(_pod_upload_folder_ambiente)
    )
elif os.name == "nt":
    _pod_private_base = os.environ.get(
        "LOCALAPPDATA",
        os.path.join(os.path.expanduser("~"), "AppData", "Local"),
    )
    POD_UPLOAD_FOLDER = os.path.join(
        _pod_private_base, "Rotanza", "POD"
    )
else:
    _pod_private_base = os.environ.get(
        "XDG_DATA_HOME",
        os.path.join(os.path.expanduser("~"), ".local", "share"),
    )
    POD_UPLOAD_FOLDER = os.path.join(
        _pod_private_base, "rotanza", "pod"
    )

POD_UPLOAD_FOLDER = os.path.abspath(POD_UPLOAD_FOLDER)
_validar_caminho_sem_reparse_point(POD_UPLOAD_FOLDER)
POD_UPLOAD_FOLDER = os.path.realpath(POD_UPLOAD_FOLDER)
_pod_forbidden_paths = (
    os.path.abspath(os.path.join(BASE_DIR, "static")),
    os.path.abspath(UPLOAD_FOLDER),
    os.path.abspath(BASE_DIR),
)
for _pod_forbidden_path in _pod_forbidden_paths:
    if _esta_contido(POD_UPLOAD_FOLDER, _pod_forbidden_path) or _esta_contido(
        _pod_forbidden_path, POD_UPLOAD_FOLDER
    ):
        raise RuntimeError(
            "POD_UPLOAD_FOLDER deve ser privado e separado de static, "
            "UPLOAD_FOLDER e do diretÃ³rio do aplicativo."
        )

if os.name == "nt" and APP_ENV != "test":
    _pod_windows_private_base = os.path.abspath(
        os.environ.get(
            "LOCALAPPDATA",
            os.path.join(os.path.expanduser("~"), "AppData", "Local"),
        )
    )
    _validar_caminho_sem_reparse_point(_pod_windows_private_base)
    _pod_windows_private_base = os.path.realpath(_pod_windows_private_base)
    _validar_pod_abaixo_localappdata(
        POD_UPLOAD_FOLDER, _pod_windows_private_base
    )


def validar_raiz_pod_sem_reparse(path):
    """Recheck every existing component before creating or using the POD root."""
    _validar_caminho_sem_reparse_point(path)
    destino = os.path.realpath(os.path.abspath(path))
    for proibido in (
        os.path.join(BASE_DIR, "static"),
        UPLOAD_FOLDER,
        BASE_DIR,
    ):
        if _esta_contido(destino, proibido) or _esta_contido(proibido, destino):
            raise RuntimeError("POD_UPLOAD_FOLDER sobrepõe diretório público ou do aplicativo.")
    if os.name == "nt" and APP_ENV != "test":
        _validar_pod_abaixo_localappdata(destino, _pod_windows_private_base)
    return destino

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "pdf"}
UPLOAD_MAX_FILE_SIZE = 10 * 1024 * 1024
MAX_CONTENT_LENGTH = UPLOAD_MAX_FILE_SIZE + (1024 * 1024)

SQLALCHEMY_TRACK_MODIFICATIONS = False

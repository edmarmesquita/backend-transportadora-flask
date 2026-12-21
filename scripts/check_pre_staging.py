import os
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT.parent / "React_Transportadora"
sys.path.insert(0, str(ROOT / "tests"))
from support.isolated_subprocess import run_isolated_python


def check(condition, message):
    if not condition:
        raise SystemExit(f"FAIL: {message}")
    print(f"OK: {message}")


def report_subprocess_failure(label, result, protected_values=()):
    """Print a useful failure without exposing environment secrets or URLs."""
    diagnostic = result.stderr or result.stdout or "(sem stdout/stderr)"
    for value in sorted(
        {str(value) for value in protected_values if value},
        key=len,
        reverse=True,
    ):
        diagnostic = diagnostic.replace(value, "[REDACTED]")
    diagnostic = re.sub(
        r"(?i)\b(?:https?|redis|postgres(?:ql)?|mysql|sqlite)://[^\s\"'<>]+",
        "[URL REDACTED]",
        diagnostic,
    )
    diagnostic = re.sub(
        r"(?i)\b(password|secret|token|authorization|api[_-]?key)\b"
        r"(\s*[:=]\s*)[^\s,;]+",
        r"\1\2[REDACTED]",
        diagnostic,
    )
    diagnostic = re.sub(
        r"(?i)\bBearer\s+[^\s,;]+|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+",
        "[TOKEN REDACTED]",
        diagnostic,
    )
    lines = diagnostic.splitlines()
    print(f"ERRO: {label}; returncode={result.returncode}")
    print("stderr/stdout filtrado:")
    print("\n".join(lines[-80:])[:12000])


def main():
    check((ROOT / "wsgi.py").is_file(), "wsgi.py existe")
    check((ROOT / "requirements.txt").is_file(), "requirements.txt existe")
    check(
        (FRONTEND / "vercel.ts").is_file(),
        "modulo TypeScript de configuracao Vercel presente (somente presenca; nao confirma aplicacao em producao)",
    )

    required = {
        "JWT_SECRET_KEY": "pre-staging-check-secret-0123456789",
        "FLASK_DEBUG": "false",
        "TRUSTED_PROXY_HOPS": "0",
        "CORS_ORIGINS": "https://staging.example.invalid",
        "ADMIN_BOOTSTRAP_NOME": os.environ.get("ADMIN_BOOTSTRAP_NOME", "Gate"),
        "ADMIN_BOOTSTRAP_USUARIO": os.environ.get("ADMIN_BOOTSTRAP_USUARIO", "gate"),
        "ADMIN_BOOTSTRAP_EMAIL": os.environ.get("ADMIN_BOOTSTRAP_EMAIL", "gate@example.invalid"),
        "ADMIN_BOOTSTRAP_SENHA": os.environ.get("ADMIN_BOOTSTRAP_SENHA", "gate-password"),
    }

    preflight = """
import os, sys
from pathlib import Path
from sqlalchemy.engine import make_url
from services.test_environment_guard import validate_test_environment
root = Path(os.environ["ROTANZA_TEST_TEMP_ROOT"]).resolve(strict=True)
database = Path(make_url(os.environ["DATABASE_URL"]).database).resolve()
uploads = Path(os.environ["UPLOAD_FOLDER"]).resolve()
pod_uploads = Path(os.environ["POD_UPLOAD_FOLDER"]).resolve()
assert os.environ["APP_ENV"] == "test"
assert os.environ["ROTANZA_TEST_MODE"] == "1"
assert os.environ["REDIS_URL"] == ""
assert database.parent == root and not database.exists()
assert uploads.parent == root and pod_uploads.parent == root
validate_test_environment(os.environ, database_path=database,
    sqlalchemy_database_uri=os.environ["DATABASE_URL"], upload_folder=uploads,
    pod_upload_folder=pod_uploads)
assert "app" not in sys.modules
print("STAGING_GUARD_PREFLIGHT_OK")
"""
    result = run_isolated_python(preflight, project_root=ROOT, extra_environment=required)
    check(result.returncode == 0 and "STAGING_GUARD_PREFLIGHT_OK" in result.stdout,
          "preflight da guarda em subprocesso descartavel")

    result = run_isolated_python(
        "import os, app, config, wsgi\n"
        "from pathlib import Path\n"
        "from sqlalchemy.engine import make_url\n"
        "root=Path(os.environ['ROTANZA_TEST_TEMP_ROOT']).resolve()\n"
        "assert os.environ['REDIS_URL']==''\n"
        "with app.app.app_context():\n"
        "    engine_database=Path(make_url(app.db.engine.url).database).resolve()\n"
        "    config_database=Path(config.DB_PATH).resolve()\n"
        "    uploads=Path(app.app.config['UPLOAD_FOLDER']).resolve()\n"
            "    pod_uploads=Path(app.app.config['POD_UPLOAD_FOLDER']).resolve()\n"
        "    assert engine_database==config_database and engine_database.parent==root\n"
            "    assert uploads.parent==root and pod_uploads.parent==root\n"
        "print('STAGING_APP_IMPORT_ISOLATED_OK')",
        project_root=ROOT,
        extra_environment=required,
    )
    if result.returncode != 0:
        report_subprocess_failure(
            "import app e wsgi em subprocesso descartavel",
            result,
            protected_values=(
                *required.values(),
                *(
                    value
                    for key, value in os.environ.items()
                    if re.search(
                        r"SECRET|PASSWORD|TOKEN|CREDENTIAL|AUTH|API_KEY|REDIS_URL|DATABASE_URL",
                        key,
                        re.IGNORECASE,
                    )
                ),
            ),
        )
    check(result.returncode == 0 and "STAGING_APP_IMPORT_ISOLATED_OK" in result.stdout,
          "import app e wsgi em subprocesso descartavel")

    pip_check = subprocess.run(
        [sys.executable, "-m", "pip", "check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    check(pip_check.returncode == 0, "pip check")
    print(pip_check.stdout.strip())

    waiter_check = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import waitress; "
                "print(getattr(waitress, '__version__', 'WAITRESS_OK'))"
            ),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    check(waiter_check.returncode == 0, "Waitress importavel")
    print(waiter_check.stdout.strip())

    frontend_api = FRONTEND / "src" / "services" / "api.ts"
    api_text = frontend_api.read_text(encoding="utf-8")
    check("VITE_API_URL" in api_text, "frontend exige VITE_API_URL em producao")
    check("http://127.0.0.1:5000" in api_text, "fallback localhost restrito ao modo DEV")
    frontend_sources = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for path in (FRONTEND / "src").rglob("*")
        if path.is_file()
    )
    check("/static/uploads" not in frontend_sources, "frontend nao referencia uploads publicos")

    config_text = (ROOT / "config.py").read_text(encoding="utf-8")
    check('FLASK_DEBUG = _obter_booleano_ambiente("FLASK_DEBUG", False)' in config_text, "debug comercial default false")
    check('TRUSTED_PROXY_HOPS' in config_text, "proxy opt-in por hops explicitos")
    print("PRE_STAGING_CONFIG_OK")


if __name__ == "__main__":
    main()

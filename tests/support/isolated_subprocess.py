"""Prepare clean, disposable subprocesses for future app integration tests."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from sqlalchemy.engine import URL


_ISOLATION_VARIABLES = {
    "APP_ENV",
    "DATABASE_URL",
    "ROTANZA_TEST_MODE",
    "ROTANZA_TEST_TEMP_ROOT",
    "REDIS_URL",
    "UPLOAD_FOLDER",
    "POD_UPLOAD_FOLDER",
    "ROTANZA_POD_WORKER",
}


def run_isolated_python(code, *, project_root, extra_environment=None):
    """Run Python with a new temp root and protected isolation variables."""
    extra_environment = extra_environment or {}
    conflicts = _ISOLATION_VARIABLES.intersection(extra_environment)
    if conflicts:
        raise ValueError(
            "Não sobrescreva variáveis de isolamento: "
            + ", ".join(sorted(conflicts))
        )

    with tempfile.TemporaryDirectory(prefix="rotanza-test-") as temporary_root:
        root = Path(temporary_root).resolve(strict=True)
        database = root / "database.db"
        upload_folder = root / "uploads"
        pod_upload_folder = root / "pod-uploads"
        environment = os.environ.copy()
        environment.update(extra_environment)
        environment.update(
            {
                "APP_ENV": "test",
                "DATABASE_URL": URL.create(
                    "sqlite", database=str(database)
                ).render_as_string(hide_password=False),
                "ROTANZA_TEST_MODE": "1",
                "ROTANZA_TEST_TEMP_ROOT": str(root),
                "REDIS_URL": "",
                "UPLOAD_FOLDER": str(upload_folder),
                "POD_UPLOAD_FOLDER": str(pod_upload_folder),
            }
        )
        return subprocess.run(
            [sys.executable, "-c", code],
            cwd=Path(project_root).resolve(strict=True),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )

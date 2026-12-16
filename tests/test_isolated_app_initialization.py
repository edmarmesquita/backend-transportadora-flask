import json
import textwrap
import unittest
from pathlib import Path

from support.isolated_subprocess import run_isolated_python


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP_USER = "rotanza-isolated-admin"


def _test_environment():
    return {
        "JWT_SECRET_KEY": "isolated-test-secret-key-with-32-chars",
        "ADMIN_BOOTSTRAP_NOME": "Isolated Test",
        "ADMIN_BOOTSTRAP_USUARIO": BOOTSTRAP_USER,
        "ADMIN_BOOTSTRAP_EMAIL": "isolated-test@example.invalid",
        "ADMIN_BOOTSTRAP_SENHA": "isolated-password-123",
    }


class IsolatedAppInitializationTests(unittest.TestCase):
    def _assert_guard_preflight_passes(self):
        code = (
            "import os; "
            "from sqlalchemy.engine import make_url; "
            "from services.test_environment_guard import validate_test_environment; "
            "url = os.environ['DATABASE_URL']; "
            "parsed = make_url(url); "
            "validate_test_environment("
            "database_path=parsed.database, "
            "sqlalchemy_database_uri=url, "
            "upload_folder=os.environ['UPLOAD_FOLDER']); "
            "assert 'app' not in __import__('sys').modules; "
            "print('ISOLATION_GUARD_OK')"
        )
        result = run_isolated_python(
            code,
            project_root=PROJECT_ROOT,
            extra_environment=_test_environment(),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ISOLATION_GUARD_OK", result.stdout)

    def test_guard_preflight_passes_without_app_import(self):
        self._assert_guard_preflight_passes()

    def test_app_initializes_schema_and_bootstrap_only_inside_temp_root(self):
        # Never attempt the application import unless the same harness has
        # first passed the guard in a clean process without importing app.py.
        self._assert_guard_preflight_passes()
        code = textwrap.dedent(
            """
            import json
            import os
            from pathlib import Path

            from sqlalchemy import inspect
            from sqlalchemy.engine import make_url

            import app
            import config

            with app.app.app_context():
                root = Path(os.environ["ROTANZA_TEST_TEMP_ROOT"]).resolve()
                engine_url = make_url(app.db.engine.url)
                engine_db = Path(engine_url.database).resolve()
                config_db = Path(config.DB_PATH).resolve()
                uploads = Path(app.app.config["UPLOAD_FOLDER"]).resolve()
                pod_uploads = Path(app.app.config["POD_UPLOAD_FOLDER"]).resolve()
                assert engine_db == config_db
                assert engine_db.is_relative_to(root)
                assert uploads.is_relative_to(root)
                assert pod_uploads.is_relative_to(root)
                assert pod_uploads != uploads

                with app.db.engine.connect() as conn:
                    db_file = Path(
                        conn.exec_driver_sql("PRAGMA database_list").fetchone()[2]
                    ).resolve()
                    assert db_file == engine_db
                    inspector = inspect(conn)
                    tables = inspector.get_table_names()
                    assert "rastreamento" in tables and "log_acao" in tables
                    rastreio = {
                        column["name"]
                        for column in inspector.get_columns("rastreamento")
                    }
                    auditoria = {
                        column["name"]
                        for column in inspector.get_columns("log_acao")
                    }
                    assert "cliente_id" in rastreio
                    assert {"perfil", "antes", "depois"} <= auditoria

                admin = app.UsuarioSistema.query.filter_by(
                    usuario=os.environ["ADMIN_BOOTSTRAP_USUARIO"], ativo=True
                ).first()
                assert admin is not None

            print(
                "ROTANZA_INIT_RESULT="
                + json.dumps(
                    {
                        "root": str(root),
                        "database": str(engine_db),
                        "config_database": str(config_db),
                        "database_file": str(db_file),
                        "uploads": str(uploads),
                        "bootstrap_user": admin.usuario,
                        "tables": len(tables),
                    }
                )
            )
            """
        )
        result = run_isolated_python(
            code,
            project_root=PROJECT_ROOT,
            extra_environment=_test_environment(),
        )

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        result_line = next(
            line
            for line in result.stdout.splitlines()
            if line.startswith("ROTANZA_INIT_RESULT=")
        )
        observed = json.loads(result_line.split("=", 1)[1])
        root = Path(observed["root"])
        self.assertEqual(Path(observed["database"]), Path(observed["config_database"]))
        self.assertEqual(Path(observed["database"]), Path(observed["database_file"]))
        self.assertTrue(Path(observed["database"]).is_relative_to(root))
        self.assertTrue(Path(observed["uploads"]).is_relative_to(root))
        self.assertEqual(observed["bootstrap_user"], BOOTSTRAP_USER)
        self.assertFalse(root.exists(), "TemporaryDirectory não foi limpo")


if __name__ == "__main__":
    unittest.main()

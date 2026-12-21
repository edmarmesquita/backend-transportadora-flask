import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy.engine import make_url

from support.isolated_subprocess import run_isolated_python


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class IsolatedSubprocessHarnessTests(unittest.TestCase):
    def test_subprocess_receives_disposable_environment_and_temp_root_is_cleaned(self):
        code = (
            "import json, os; "
            "print(json.dumps({"
            "'root': os.environ['ROTANZA_TEST_TEMP_ROOT'], "
            "'database_url': os.environ['DATABASE_URL'], "
            "'upload_folder': os.environ['UPLOAD_FOLDER'], "
            "'pod_upload_folder': os.environ['POD_UPLOAD_FOLDER'], "
            "'test_mode': os.environ['ROTANZA_TEST_MODE'], "
            "'app_env': os.environ['APP_ENV'], "
            "'redis_url': os.environ['REDIS_URL'], "
            "'database_exists': os.path.exists("
            "os.environ['ROTANZA_TEST_TEMP_ROOT'] + '/database.db')"
            "}))"
        )
        result = run_isolated_python(code, project_root=PROJECT_ROOT)

        self.assertEqual(result.returncode, 0, result.stderr)
        observed = json.loads(result.stdout.strip())
        root = Path(observed["root"]).resolve(strict=False)
        database = Path(make_url(observed["database_url"]).database)
        upload_folder = Path(observed["upload_folder"])
        pod_upload_folder = Path(observed["pod_upload_folder"])

        self.assertEqual(observed["test_mode"], "1")
        self.assertEqual(observed["app_env"], "test")
        self.assertEqual(observed["redis_url"], "")
        self.assertTrue(database.is_absolute())
        self.assertEqual(database.parent.resolve(), root)
        self.assertFalse(observed["database_exists"])
        self.assertEqual(upload_folder.resolve(), root / "uploads")
        self.assertTrue(upload_folder.is_relative_to(root))
        self.assertEqual(pod_upload_folder.resolve(), root / "pod-uploads")
        self.assertTrue(pod_upload_folder.is_relative_to(root))
        self.assertFalse(root.exists(), "TemporaryDirectory não foi limpo")

    def test_protected_environment_variables_cannot_be_overridden(self):
        protected = (
            "APP_ENV",
            "DATABASE_URL",
            "ROTANZA_TEST_MODE",
            "ROTANZA_TEST_TEMP_ROOT",
            "REDIS_URL",
            "UPLOAD_FOLDER",
            "POD_UPLOAD_FOLDER",
        )
        for name in protected:
            with self.subTest(variable=name):
                with patch("support.isolated_subprocess.subprocess.run") as run:
                    with self.assertRaisesRegex(ValueError, name):
                        run_isolated_python(
                            "pass",
                            project_root=PROJECT_ROOT,
                            extra_environment={name: "unauthorized"},
                        )
                    run.assert_not_called()

    def test_parent_redis_environment_is_unchanged(self):
        parent_redis_url = "redis://redis-parent.invalid:6379/7"
        with patch.dict(os.environ, {"REDIS_URL": parent_redis_url}):
            result = run_isolated_python(
                "import os; print(os.environ['REDIS_URL'])",
                project_root=PROJECT_ROOT,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "")
            self.assertEqual(os.environ["REDIS_URL"], parent_redis_url)


if __name__ == "__main__":
    unittest.main()

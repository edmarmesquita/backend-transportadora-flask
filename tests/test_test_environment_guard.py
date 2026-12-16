import tempfile
import unittest
from pathlib import Path

from sqlalchemy.engine import URL

from services.test_environment_guard import validate_test_environment


class TestEnvironmentGuardTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory(
            prefix="rotanza-guard-"
        )
        self.root = Path(self.temporary_directory.name).resolve(strict=True)
        self.database = self.root / "temporary.sqlite"
        self.uploads = self.root / "uploads"
        self.pod_uploads = self.root / "pod-uploads"
        self.database_url = URL.create(
            "sqlite", database=str(self.database)
        ).render_as_string(hide_password=False)
        self.environment = {
            "APP_ENV": "test",
            "ROTANZA_TEST_MODE": "1",
            "ROTANZA_TEST_TEMP_ROOT": str(self.root),
            "DATABASE_URL": self.database_url,
            "UPLOAD_FOLDER": str(self.uploads),
            "POD_UPLOAD_FOLDER": str(self.pod_uploads),
        }

    def tearDown(self):
        self.temporary_directory.cleanup()

    def validate(self, **overrides):
        environment = {**self.environment, **overrides.pop("environment", {})}
        return validate_test_environment(
            environment,
            database_path=overrides.pop("database_path", self.database),
            sqlalchemy_database_uri=overrides.pop(
                "sqlalchemy_database_uri", self.database_url
            ),
            upload_folder=overrides.pop("upload_folder", self.uploads),
            pod_upload_folder=overrides.pop(
                "pod_upload_folder", self.pod_uploads
            ),
        )

    def test_accepts_new_database_and_upload_paths_inside_temp_root(self):
        result = self.validate()
        self.assertEqual(result["database_path"], self.database)
        self.assertEqual(result["upload_folder"], self.uploads)
        self.assertEqual(result["pod_upload_folder"], self.pod_uploads)
        self.assertFalse(self.database.exists())
        self.assertFalse(self.uploads.exists())
        self.assertFalse(self.pod_uploads.exists())

    def test_production_mode_is_no_op(self):
        result = validate_test_environment(
            {},
            database_path="database.db",
            sqlalchemy_database_uri="not a url",
            upload_folder="uploads",
        )
        self.assertIsNone(result)

    def test_rejects_missing_database_url(self):
        with self.assertRaisesRegex(RuntimeError, "DATABASE_URL explícita"):
            self.validate(environment={"DATABASE_URL": ""})

    def test_rejects_relative_database_path(self):
        relative_url = "sqlite:///relative.db"
        with self.assertRaisesRegex(RuntimeError, "caminho absoluto"):
            self.validate(
                environment={"DATABASE_URL": relative_url},
                sqlalchemy_database_uri=relative_url,
                database_path="relative.db",
            )

    def test_rejects_database_outside_temp_root(self):
        outside = self.root.parent / "unauthorized.sqlite"
        outside_url = URL.create("sqlite", database=str(outside)).render_as_string(
            hide_password=False
        )
        with self.assertRaisesRegex(RuntimeError, "dentro da raiz temporária"):
            self.validate(
                environment={"DATABASE_URL": outside_url},
                sqlalchemy_database_uri=outside_url,
                database_path=outside,
            )

    def test_rejects_config_and_engine_divergence(self):
        other = self.root / "other.sqlite"
        other_url = URL.create("sqlite", database=str(other)).render_as_string(
            hide_password=False
        )
        with self.assertRaisesRegex(RuntimeError, "apontam para bancos diferentes"):
            self.validate(sqlalchemy_database_uri=other_url)

    def test_rejects_existing_database_file(self):
        self.database.touch()
        with self.assertRaisesRegex(RuntimeError, "deve ser novo"):
            self.validate()

    def test_rejects_upload_outside_temp_root(self):
        outside_upload = self.root.parent / "outside-uploads"
        with self.assertRaisesRegex(RuntimeError, "UPLOAD_FOLDER deve estar"):
            self.validate(
                environment={"UPLOAD_FOLDER": str(outside_upload)},
                upload_folder=outside_upload,
            )

    def test_rejects_symlink_escape_when_supported(self):
        link = self.root / "escape"
        try:
            link.symlink_to(self.root.parent, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink indisponível neste ambiente")
        escaped_database = link / "database.sqlite"
        escaped_url = URL.create(
            "sqlite", database=str(escaped_database)
        ).render_as_string(hide_password=False)
        with self.assertRaisesRegex(RuntimeError, "dentro da raiz temporária"):
            self.validate(
                environment={"DATABASE_URL": escaped_url},
                sqlalchemy_database_uri=escaped_url,
                database_path=escaped_database,
            )

    def test_path_comparison_uses_windows_case_rules(self):
        from config import _esta_contido, _caminho_canonico
        from unittest.mock import patch

        with patch("config.os.name", "nt"):
            with patch("config.os.path.realpath", side_effect=lambda value: value):
                with patch("config.os.path.abspath", side_effect=lambda value: value):
                    self.assertEqual(
                        _caminho_canonico("C:\\Users\\ALICE\\AppData\\Local"),
                        "c:\\users\\alice\\appdata\\local",
                    )
            self.assertTrue(_esta_contido("C:\\Users\\ALICE\\AppData\\Local\\Rotanza\\POD", "c:\\users\\alice\\appdata\\local"))
            self.assertFalse(_esta_contido("C:\\Users\\Alice\\AppData\\Locality\\POD", "C:\\Users\\Alice\\AppData\\Local"))

    def test_windows_private_root_must_be_strictly_below_localappdata(self):
        import ntpath
        from config import _validar_pod_abaixo_localappdata

        local = "C:\\Users\\Alice\\AppData\\Local"
        with self.assertRaisesRegex(RuntimeError, "estritamente sob LOCALAPPDATA"):
            _validar_pod_abaixo_localappdata(local, local, ntpath)
        self.assertTrue(
            _validar_pod_abaixo_localappdata(
                local + "\\Rotanza\\POD", local, ntpath
            )
        )
        self.assertTrue(
            _validar_pod_abaixo_localappdata(
                "c:\\users\\ALICE\\appdata\\LOCAL\\Rotanza\\POD",
                local,
                ntpath,
            )
        )
        with self.assertRaises(RuntimeError):
            _validar_pod_abaixo_localappdata(
                "C:\\Users\\Alice\\AppData\\Locality\\POD", local, ntpath
            )

    def test_rejects_pod_path_overlapping_upload_or_static(self):
        overlapping = self.root / "uploads" / "pod"
        with self.assertRaisesRegex(RuntimeError, "separate from UPLOAD_FOLDER"):
            self.validate(
                environment={"POD_UPLOAD_FOLDER": str(overlapping)},
                pod_upload_folder=overlapping,
            )

    def test_rejects_pod_symlink_when_supported(self):
        link = self.root / "pod-link"
        try:
            link.symlink_to(self.root / "pod-uploads", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink indisponível neste ambiente")
        with self.assertRaisesRegex(RuntimeError, "dentro da raiz temporária"):
            self.validate(
                environment={"POD_UPLOAD_FOLDER": str(link)},
                pod_upload_folder=link,
            )


if __name__ == "__main__":
    unittest.main()

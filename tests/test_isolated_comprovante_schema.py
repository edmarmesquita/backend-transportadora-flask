import textwrap
import unittest
from pathlib import Path

from support.isolated_subprocess import run_isolated_python


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class IsolatedComprovanteSchemaTests(unittest.TestCase):
    def test_legacy_schema_is_classified_idempotently_without_data_loss(self):
        code = textwrap.dedent(
            """
            import os
            from pathlib import Path

            from sqlalchemy import create_engine, text
            from sqlalchemy.engine import make_url

            import config
            from services.compatibilidade_schema import (
                adicionar_classificacao_arquivos_comprovante,
            )
            from services.test_environment_guard import validate_test_environment

            root = Path(os.environ["ROTANZA_TEST_TEMP_ROOT"]).resolve(strict=True)
            database = Path(make_url(os.environ["DATABASE_URL"]).database).resolve()
            uploads = Path(os.environ["UPLOAD_FOLDER"]).resolve()
            validate_test_environment(
                os.environ,
                database_path=config.DB_PATH,
                sqlalchemy_database_uri=config.SQLALCHEMY_DATABASE_URI,
                upload_folder=config.UPLOAD_FOLDER,
            )
            assert database.parent == root and not database.exists()
            assert uploads.parent == root
            uploads.mkdir(parents=True)
            physical_file = uploads / "legacy.pdf"
            physical_file.write_bytes(b"legacy file stays intact")

            engine = create_engine(config.SQLALCHEMY_DATABASE_URI)
            try:
                with engine.begin() as connection:
                    connection.exec_driver_sql(
                        "CREATE TABLE arquivo_comprovante_viagem ("
                        "id INTEGER PRIMARY KEY, viagem_id INTEGER NOT NULL, "
                        "nome_arquivo VARCHAR(255) NOT NULL, data_upload DATETIME)"
                    )
                    connection.exec_driver_sql(
                        "INSERT INTO arquivo_comprovante_viagem "
                        "(id, viagem_id, nome_arquivo) VALUES "
                        "(1, 10, 'legacy.pdf'), (2, 11, 'legacy-2.pdf')"
                    )
                    connection.exec_driver_sql(
                        "CREATE TABLE rastreamento (id INTEGER PRIMARY KEY, status TEXT)"
                    )
                    connection.exec_driver_sql(
                        "INSERT INTO rastreamento VALUES (1, 'Em trânsito')"
                    )
                    connection.exec_driver_sql(
                        "CREATE TABLE historico_rastreamento ("
                        "id INTEGER PRIMARY KEY, rastreamento_id INTEGER, "
                        "tipo_evento TEXT, status TEXT, observacao TEXT)"
                    )
                    connection.exec_driver_sql(
                        "INSERT INTO historico_rastreamento VALUES "
                        "(1, 1, 'STATUS_EM_TRANSITO', 'Em trânsito', 'evento existente')"
                    )
                    connection.exec_driver_sql(
                        "CREATE TABLE historico_viagem ("
                        "id INTEGER PRIMARY KEY, viagem_id INTEGER, "
                        "status TEXT, observacao TEXT)"
                    )
                    connection.exec_driver_sql(
                        "INSERT INTO historico_viagem VALUES "
                        "(1, 10, 'Planejada', 'histórico existente')"
                    )
                    adicionar_classificacao_arquivos_comprovante(connection)

                with engine.begin() as connection:
                    rows = connection.execute(text(
                        "SELECT id, viagem_id, nome_arquivo, tipo_arquivo, visibilidade "
                        "FROM arquivo_comprovante_viagem ORDER BY id"
                    )).all()
                    assert [(row.id, row.viagem_id, row.nome_arquivo) for row in rows] == [
                        (1, 10, "legacy.pdf"), (2, 11, "legacy-2.pdf")
                    ]
                    assert all(
                        row.tipo_arquivo == "LEGADO" and row.visibilidade == "INTERNO"
                        for row in rows
                    )
                    connection.execute(text(
                        "UPDATE arquivo_comprovante_viagem "
                        "SET tipo_arquivo='POD_ENTREGA', visibilidade='CLIENTE' WHERE id=1"
                    ))
                    connection.exec_driver_sql(
                        "INSERT INTO arquivo_comprovante_viagem "
                        "(id, viagem_id, nome_arquivo, tipo_arquivo, visibilidade) "
                        "VALUES (3, 12, 'partial.pdf', NULL, NULL)"
                    )
                    adicionar_classificacao_arquivos_comprovante(connection)
                    adicionar_classificacao_arquivos_comprovante(connection)
                    final = connection.execute(text(
                        "SELECT id, tipo_arquivo, visibilidade "
                        "FROM arquivo_comprovante_viagem ORDER BY id"
                    )).all()
                    assert [(row.tipo_arquivo, row.visibilidade) for row in final] == [
                        ("POD_ENTREGA", "CLIENTE"),
                        ("LEGADO", "INTERNO"),
                        ("LEGADO", "INTERNO"),
                    ]
                assert physical_file.read_bytes() == b"legacy file stays intact"
                with engine.connect() as connection:
                    assert connection.exec_driver_sql(
                        "SELECT status FROM rastreamento WHERE id=1"
                    ).scalar_one() == "Em trânsito"
                    assert connection.exec_driver_sql(
                        "SELECT tipo_evento, status, observacao "
                        "FROM historico_rastreamento WHERE id=1"
                    ).one() == ("STATUS_EM_TRANSITO", "Em trânsito", "evento existente")
                    assert connection.exec_driver_sql(
                        "SELECT status, observacao FROM historico_viagem WHERE id=1"
                    ).one() == ("Planejada", "histórico existente")
                assert database.parent == root
                print("ISOLATED_LEGACY_SCHEMA_OK")
            finally:
                engine.dispose()
            """
        )
        result = run_isolated_python(
            code,
            project_root=PROJECT_ROOT,
            extra_environment={
                "JWT_SECRET_KEY": "isolated-schema-test-secret-32chars",
                "FLASK_DEBUG": "false",
                "TRUSTED_PROXY_HOPS": "0",
            },
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("ISOLATED_LEGACY_SCHEMA_OK", result.stdout)

    def test_two_processes_migrate_same_legacy_sqlite_concurrently(self):
        code = textwrap.dedent(
            """
            import os
            import subprocess
            import sys
            import textwrap
            import time
            from pathlib import Path

            from sqlalchemy import create_engine, inspect, text
            from sqlalchemy.engine import make_url

            import config
            from services.test_environment_guard import validate_test_environment

            root = Path(os.environ["ROTANZA_TEST_TEMP_ROOT"]).resolve(strict=True)
            database = Path(make_url(os.environ["DATABASE_URL"]).database).resolve()
            assert os.environ["REDIS_URL"] == ""
            validate_test_environment(
                os.environ,
                database_path=config.DB_PATH,
                sqlalchemy_database_uri=config.SQLALCHEMY_DATABASE_URI,
                upload_folder=config.UPLOAD_FOLDER,
            )
            assert database.parent == root and not database.exists()

            engine = create_engine(config.SQLALCHEMY_DATABASE_URI)
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "CREATE TABLE arquivo_comprovante_viagem ("
                    "id INTEGER PRIMARY KEY, viagem_id INTEGER NOT NULL, "
                    "nome_arquivo VARCHAR(255) NOT NULL)"
                )
                connection.exec_driver_sql(
                    "INSERT INTO arquivo_comprovante_viagem "
                    "(id, viagem_id, nome_arquivo) VALUES "
                    "(1, 101, 'legado-a.pdf'), (2, 102, 'legado-b.pdf')"
                )
            engine.dispose()

            worker = textwrap.dedent('''
                import os
                import sys
                import time
                from pathlib import Path
                from sqlalchemy import create_engine
                from sqlalchemy.engine import make_url
                import config
                from services.compatibilidade_schema import (
                    adicionar_classificacao_arquivos_comprovante,
                )

                root = Path(os.environ["ROTANZA_TEST_TEMP_ROOT"]).resolve(strict=True)
                assert os.environ["REDIS_URL"] == ""
                database = Path(make_url(os.environ["DATABASE_URL"]).database).resolve()
                assert database.parent == root
                assert Path(config.DB_PATH).resolve() == database
                assert Path(make_url(config.SQLALCHEMY_DATABASE_URI).database).resolve() == database
                ready = root / ("worker-" + sys.argv[1] + ".ready")
                ready.write_text("ready", encoding="utf-8")
                deadline = time.monotonic() + 15
                while len(list(root.glob("worker-*.ready"))) < 2:
                    if time.monotonic() > deadline:
                        raise TimeoutError("workers did not reach the barrier")
                    time.sleep(0.01)

                engine = create_engine(config.SQLALCHEMY_DATABASE_URI,
                                       connect_args={"timeout": 15})
                try:
                    with engine.connect() as connection:
                        # Match app startup's bounded wait and schema lock.
                        connection.exec_driver_sql("PRAGMA busy_timeout = 5000")
                        connection.exec_driver_sql("BEGIN IMMEDIATE")
                        adicionar_classificacao_arquivos_comprovante(connection)
                        connection.commit()
                except Exception:
                    engine.dispose()
                    raise
                engine.dispose()
                print("MIGRATION_WORKER_OK")
            ''')

            processes = [
                subprocess.Popen(
                    [sys.executable, "-c", worker, str(index)],
                    cwd=os.getcwd(),
                    env=os.environ.copy(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for index in range(2)
            ]
            results = [process.communicate(timeout=25) for process in processes]
            assert all(process.returncode == 0 for process in processes), results
            assert all("MIGRATION_WORKER_OK" in stdout for stdout, _ in results), results

            engine = create_engine(config.SQLALCHEMY_DATABASE_URI,
                                   connect_args={"timeout": 15})
            try:
                with engine.connect() as connection:
                    columns = [
                        column["name"]
                        for column in inspect(connection).get_columns(
                            "arquivo_comprovante_viagem"
                        )
                    ]
                    assert columns.count("tipo_arquivo") == 1
                    assert columns.count("visibilidade") == 1
                    rows = connection.execute(text(
                        "SELECT id, viagem_id, nome_arquivo, tipo_arquivo, visibilidade "
                        "FROM arquivo_comprovante_viagem ORDER BY id"
                    )).all()
                    assert rows == [
                        (1, 101, "legado-a.pdf", "LEGADO", "INTERNO"),
                        (2, 102, "legado-b.pdf", "LEGADO", "INTERNO"),
                    ]
                    connection.commit()
                with engine.connect() as connection:
                    connection.exec_driver_sql("PRAGMA busy_timeout = 5000")
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                    from services.compatibilidade_schema import (
                        adicionar_classificacao_arquivos_comprovante,
                    )
                    adicionar_classificacao_arquivos_comprovante(connection)
                    connection.commit()
                print("CONCURRENT_SQLITE_MIGRATION_OK")
            finally:
                engine.dispose()
            """
        )
        result = run_isolated_python(
            code,
            project_root=PROJECT_ROOT,
            extra_environment={
                "JWT_SECRET_KEY": "isolated-concurrent-test-secret-32chars",
                "FLASK_DEBUG": "false",
                "TRUSTED_PROXY_HOPS": "0",
            },
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("CONCURRENT_SQLITE_MIGRATION_OK", result.stdout)


if __name__ == "__main__":
    unittest.main()

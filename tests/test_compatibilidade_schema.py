import inspect as python_inspect
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import create_engine, inspect

from services import compatibilidade_schema


class CompatibilidadeSchemaTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory(
            prefix="rotanza-compat-schema-"
        )
        self.database = Path(self.temporary_directory.name) / "isolated.sqlite"
        self.engine = create_engine(f"sqlite:///{self.database}")
        with self.engine.begin() as connection:
            for statement in (
                "CREATE TABLE rastreamento (id INTEGER PRIMARY KEY)",
                "CREATE TABLE historico_rastreamento (id INTEGER PRIMARY KEY)",
                "CREATE TABLE cliente_usuario ("
                "id INTEGER PRIMARY KEY, cliente_id INTEGER, "
                "usuario_sistema_id INTEGER, email TEXT, empresa TEXT)",
                "CREATE UNIQUE INDEX uq_cliente_usuario_email "
                "ON cliente_usuario (email)",
                "CREATE UNIQUE INDEX uq_cliente_usuario_usuario_sistema_id "
                "ON cliente_usuario (usuario_sistema_id)",
                "CREATE TABLE usuario_sistema (id INTEGER PRIMARY KEY)",
                "CREATE TABLE motorista (id INTEGER PRIMARY KEY)",
                "CREATE TABLE carga (id INTEGER PRIMARY KEY)",
                "CREATE TABLE viagem (id INTEGER PRIMARY KEY)",
                "CREATE TABLE log_acao (id INTEGER PRIMARY KEY)",
            ):
                connection.exec_driver_sql(statement)

    def tearDown(self):
        self.engine.dispose()
        self.temporary_directory.cleanup()

    def _run_sqlite_compatibility(self):
        with self.engine.begin() as connection:
            self.assertIs(connection.engine, self.engine)
            compatibilidade_schema.adicionar_colunas_operacionais(connection)
            compatibilidade_schema.adicionar_colunas_auditoria(connection)

    def test_uses_only_supplied_connection_and_has_no_config_path_open(self):
        source = python_inspect.getsource(compatibilidade_schema)
        self.assertNotIn("sqlite3.connect", source)
        self.assertNotIn("from config", source)
        self.assertNotIn("DB_PATH", source)

        self._run_sqlite_compatibility()

        self.assertTrue(self.database.exists())

    def test_operational_and_audit_changes_are_idempotent(self):
        self._run_sqlite_compatibility()
        self._run_sqlite_compatibility()

        inspector = inspect(self.engine)
        operational_columns = {
            column["name"]
            for column in inspector.get_columns("rastreamento")
        }
        self.assertTrue(
            {
                "cliente_id",
                "motorista_id",
                "veiculo_id",
                "rota_id",
                "previsao_entrega",
                "descricao_carga",
                "peso_kg",
                "data_prevista_saida",
                "destino_latitude",
                "destino_longitude",
                "valor_frete",
                "status_pagamento",
            }.issubset(operational_columns)
        )
        self.assertIn(
            "tipo_evento",
            {column["name"] for column in inspector.get_columns("historico_rastreamento")},
        )
        self.assertIn(
            "motorista_id",
            {column["name"] for column in inspector.get_columns("carga")},
        )
        self.assertIn(
            "codigo",
            {column["name"] for column in inspector.get_columns("viagem")},
        )
        self.assertTrue(
            {
                "perfil",
                "modulo",
                "entidade",
                "entidade_id",
                "antes",
                "depois",
            }.issubset(
                {column["name"] for column in inspector.get_columns("log_acao")}
            )
        )
        motorista_indices = inspector.get_indexes("motorista")
        self.assertIn(
            "uq_motorista_usuario_sistema_id",
            {index["name"] for index in motorista_indices},
        )

    def test_event_type_compatibility_accepts_supplied_connection(self):
        with self.engine.begin() as connection:
            compatibilidade_schema.adicionar_tipo_evento_banco_existente(
                connection
            )

        columns = {
            column["name"]
            for column in inspect(self.engine).get_columns("historico_rastreamento")
        }
        self.assertIn("tipo_evento", columns)


if __name__ == "__main__":
    unittest.main()

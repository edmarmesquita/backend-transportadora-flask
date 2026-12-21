from sqlalchemy.exc import SQLAlchemyError


def adicionar_classificacao_arquivos_comprovante(conexao):
    """Adiciona classificacao fail-closed sem alterar dados/arquivos legados."""
    from sqlalchemy import inspect, text

    inspetor = inspect(conexao)
    tabela = "arquivo_comprovante_viagem"
    if not inspetor.has_table(tabela):
        return

    colunas = {coluna["name"] for coluna in inspetor.get_columns(tabela)}
    if "tipo_arquivo" not in colunas:
        conexao.exec_driver_sql(
            f"ALTER TABLE {tabela} ADD COLUMN tipo_arquivo VARCHAR(30)"
        )
    if "visibilidade" not in colunas:
        conexao.exec_driver_sql(
            f"ALTER TABLE {tabela} ADD COLUMN visibilidade VARCHAR(20)"
        )

    conexao.execute(text(
        f"UPDATE {tabela} SET tipo_arquivo = 'LEGADO' "
        "WHERE tipo_arquivo IS NULL"
    ))
    conexao.execute(text(
        f"UPDATE {tabela} SET visibilidade = 'INTERNO' "
        "WHERE visibilidade IS NULL"
    ))


class _CursorCompat:
    """Keep DB-API style fetches while executing through SQLAlchemy."""

    def __init__(self, conexao):
        self.conexao = conexao
        self.resultado = None

    def execute(self, sql):
        self.resultado = self.conexao.exec_driver_sql(sql)
        return self

    def fetchall(self):
        return self.resultado.fetchall()


def adicionar_tipo_evento_banco_existente(conexao):
    """Evolui bancos SQL já criados, sem classificar registros antigos."""
    from sqlalchemy import inspect, text

    inspetor = inspect(conexao)
    if "historico_rastreamento" not in inspetor.get_table_names():
        return
    colunas = {coluna["name"] for coluna in inspetor.get_columns("historico_rastreamento")}
    if "tipo_evento" not in colunas:
        conexao.execute(text(
            "ALTER TABLE historico_rastreamento "
            "ADD COLUMN tipo_evento VARCHAR(50) NOT NULL DEFAULT 'INTERNO'"
        ))


def adicionar_colunas_auditoria(conexao):
    cursor = _CursorCompat(conexao)

    cursor.execute("PRAGMA table_info(log_acao)")
    colunas = [coluna[1] for coluna in cursor.fetchall()]

    novas_colunas = {
        "perfil": "TEXT",
        "modulo": "TEXT",
        "entidade": "TEXT",
        "entidade_id": "INTEGER",
        "antes": "TEXT",
        "depois": "TEXT",
    }

    for nome_coluna, tipo_coluna in novas_colunas.items():
        if nome_coluna not in colunas:
            cursor.execute(
                f"ALTER TABLE log_acao "
                f"ADD COLUMN {nome_coluna} {tipo_coluna}"
            )


def adicionar_colunas_operacionais(conexao):
    cursor = _CursorCompat(conexao)

    try:
        # ==========================
        # TABELA RASTREAMENTO
        # ==========================
        cursor.execute("PRAGMA table_info(rastreamento)")
        colunas_rastreamento = [
            coluna[1] for coluna in cursor.fetchall()
        ]

        if "cliente_id" not in colunas_rastreamento:
            cursor.execute(
                "ALTER TABLE rastreamento "
                "ADD COLUMN cliente_id INTEGER"
            )

        if "motorista_id" not in colunas_rastreamento:
            cursor.execute(
                "ALTER TABLE rastreamento "
                "ADD COLUMN motorista_id INTEGER"
            )

        if "veiculo_id" not in colunas_rastreamento:
            cursor.execute(
                "ALTER TABLE rastreamento "
                "ADD COLUMN veiculo_id INTEGER"
            )

        if "rota_id" not in colunas_rastreamento:
            cursor.execute(
                "ALTER TABLE rastreamento "
                "ADD COLUMN rota_id INTEGER"
            )

        if "previsao_entrega" not in colunas_rastreamento:
            cursor.execute(
                "ALTER TABLE rastreamento "
                "ADD COLUMN previsao_entrega DATETIME"
            )

        novas_colunas_planejamento = {
            "descricao_carga": "TEXT",
            "peso_kg": "REAL",
            "data_prevista_saida": "DATETIME",
        }
        for nome_coluna, tipo_coluna in novas_colunas_planejamento.items():
            if nome_coluna not in colunas_rastreamento:
                cursor.execute(
                    f"ALTER TABLE rastreamento "
                    f"ADD COLUMN {nome_coluna} {tipo_coluna}"
                )

        if "destino_latitude" not in colunas_rastreamento:
            cursor.execute(
                "ALTER TABLE rastreamento "
                "ADD COLUMN destino_latitude TEXT"
            )

        if "destino_longitude" not in colunas_rastreamento:
            cursor.execute(
                "ALTER TABLE rastreamento "
                "ADD COLUMN destino_longitude TEXT"
            )

        if "valor_frete" not in colunas_rastreamento:
            cursor.execute(
                "ALTER TABLE rastreamento "
                "ADD COLUMN valor_frete REAL DEFAULT 0"
            )

        if "status_pagamento" not in colunas_rastreamento:
            cursor.execute(
                "ALTER TABLE rastreamento "
                "ADD COLUMN status_pagamento TEXT "
                "DEFAULT 'Pendente'"
            )

        # ==========================
        # HISTORICO_RASTREAMENTO: legados permanecem internos.
        # ==========================
        cursor.execute("PRAGMA table_info(historico_rastreamento)")
        colunas_historico = [coluna[1] for coluna in cursor.fetchall()]
        if "tipo_evento" not in colunas_historico:
            cursor.execute(
                "ALTER TABLE historico_rastreamento "
                "ADD COLUMN tipo_evento TEXT NOT NULL DEFAULT 'INTERNO'"
            )

        # ==========================
        # TABELA CLIENTE_USUARIO
        # ==========================
        cursor.execute("PRAGMA table_info(cliente_usuario)")
        colunas_cliente_usuario = [
            coluna[1] for coluna in cursor.fetchall()
        ]

        colunas_estruturais_cliente_usuario = {
            "cliente_id",
            "usuario_sistema_id",
        }
        if not colunas_estruturais_cliente_usuario.issubset(
            colunas_cliente_usuario
        ):
            raise RuntimeError(
                "Schema legado de cliente_usuario detectado. "
                "Execute a migração estrutural controlada."
            )

        cursor.execute("PRAGMA index_list(cliente_usuario)")
        indices_cliente_usuario = cursor.fetchall()
        colunas_indices_unicos = {}

        for indice in indices_cliente_usuario:
            nome_indice = indice[1]
            indice_unico = bool(indice[2])

            if not indice_unico:
                continue

            nome_indice_sql = nome_indice.replace('"', '""')
            cursor.execute(
                f'PRAGMA index_info("{nome_indice_sql}")'
            )
            colunas_indices_unicos[nome_indice] = tuple(
                coluna[2] for coluna in cursor.fetchall()
            )

        if (
            ("empresa",) in colunas_indices_unicos.values()
            or ("email",) not in colunas_indices_unicos.values()
            or colunas_indices_unicos.get(
                "uq_cliente_usuario_usuario_sistema_id"
            ) != ("usuario_sistema_id",)
        ):
            raise RuntimeError(
                "Schema legado de cliente_usuario detectado. "
                "Execute a migração estrutural controlada."
            )

        # ==========================
        # TABELA MOTORISTA
        # ==========================
        cursor.execute("PRAGMA table_info(motorista)")
        colunas_motorista = [
            coluna[1] for coluna in cursor.fetchall()
        ]

        if "usuario" not in colunas_motorista:
            cursor.execute(
                "ALTER TABLE motorista "
                "ADD COLUMN usuario TEXT"
            )

        if "senha" not in colunas_motorista:
            cursor.execute(
                "ALTER TABLE motorista "
                "ADD COLUMN senha TEXT"
            )

        if "usuario_sistema_id" not in colunas_motorista:
            cursor.execute(
                "ALTER TABLE motorista "
                "ADD COLUMN usuario_sistema_id INTEGER "
                "REFERENCES usuario_sistema(id)"
            )

        cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS "
            "uq_motorista_usuario_sistema_id "
            "ON motorista (usuario_sistema_id)"
        )

        # ==========================
        # TABELA CARGA
        # ==========================
        cursor.execute("PRAGMA table_info(carga)")
        colunas_carga = [
            coluna[1] for coluna in cursor.fetchall()
        ]

        if "motorista_id" not in colunas_carga:
            cursor.execute(
                "ALTER TABLE carga "
                "ADD COLUMN motorista_id INTEGER"
            )

        # ==========================
        # TABELA VIAGEM
        # ==========================
        cursor.execute("PRAGMA table_info(viagem)")
        colunas_viagem = [
            coluna[1] for coluna in cursor.fetchall()
        ]

        if "codigo" not in colunas_viagem:
            cursor.execute(
                "ALTER TABLE viagem "
                "ADD COLUMN codigo TEXT"
            )

    except SQLAlchemyError as erro:
        print(
            f"Erro ao atualizar colunas operacionais: {erro}"
        )

        raise

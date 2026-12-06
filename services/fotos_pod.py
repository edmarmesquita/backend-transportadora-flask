"""Validação e armazenamento seguro de imagens POD, sem rotas HTTP."""

import hashlib
import io
import logging
import os
import stat
import warnings
from uuid import uuid4

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import text
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from utils.arquivos import ErroValidacaoArquivo
from config import validar_raiz_pod_sem_reparse


EXTENSOES_POD = {"jpg", "jpeg", "png"}
# RGB/RGBA decodificado pode usar até 4 bytes/pixel. O processamento faz
# operações que geram buffers temporários; 8 Mpx limita o pico teórico desses
# buffers a dezenas de MiB, sem constituir garantia absoluta para o Pillow.
MAX_PIXELS_POD = 8_000_000
TAMANHO_BLOCO = 64 * 1024
LOGGER = logging.getLogger(__name__)


class ErroLimpezaFotoPod(OSError):
    """A limpeza não confirmou remoção do mesmo arquivo criado pela operação."""


def _ler_limitado(stream, limite_bytes):
    dados = bytearray()
    while True:
        restante = limite_bytes + 1 - len(dados)
        bloco = stream.read(min(TAMANHO_BLOCO, restante))
        if not bloco:
            break
        dados.extend(bloco)
        if len(dados) > limite_bytes:
            raise ErroValidacaoArquivo("Arquivo excede o limite máximo permitido.", 413)
    if not dados:
        raise ErroValidacaoArquivo("O arquivo está vazio.")
    return bytes(dados)


def preparar_foto_pod(arquivo, limite_bytes, max_pixels=MAX_PIXELS_POD):
    nome_informado = str(getattr(arquivo, "filename", "") or "").strip()
    nome_seguro = secure_filename(nome_informado)
    if not nome_seguro or "." not in nome_seguro:
        raise ErroValidacaoArquivo("Arquivo inválido.")
    extensao = nome_seguro.rsplit(".", 1)[1].lower()
    if extensao not in EXTENSOES_POD:
        raise ErroValidacaoArquivo("Somente imagens JPEG e PNG são permitidas.")
    if extensao in {"jpg", "jpeg"}:
        assinatura, formato, mime, extensao_final = b"\xff\xd8\xff", "JPEG", "image/jpeg", "jpg"
    else:
        assinatura, formato, mime, extensao_final = b"\x89PNG\r\n\x1a\n", "PNG", "image/png", "png"

    try:
        arquivo.stream.seek(0)
        origem = _ler_limitado(arquivo.stream, limite_bytes)
    except (OSError, AttributeError) as erro:
        raise ErroValidacaoArquivo("Não foi possível ler a imagem.") from erro
    finally:
        try:
            arquivo.stream.seek(0)
        except (OSError, AttributeError):
            pass
    if not origem.startswith(assinatura):
        raise ErroValidacaoArquivo("A assinatura não corresponde a JPEG/PNG.")
    mime_recebido = str(getattr(arquivo, "mimetype", "") or "").lower()
    if mime_recebido not in {"", "application/octet-stream", mime}:
        raise ErroValidacaoArquivo("O tipo MIME não corresponde à imagem.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(origem)) as imagem:
                if imagem.format != formato:
                    raise ErroValidacaoArquivo("Formato da imagem inválido.")
                largura, altura = imagem.size
                if largura <= 0 or altura <= 0 or largura * altura > max_pixels:
                    raise ErroValidacaoArquivo("Dimensões da imagem excedem o limite.")
                imagem.verify()
            with Image.open(io.BytesIO(origem)) as imagem:
                if imagem.format != formato:
                    raise ErroValidacaoArquivo("Formato da imagem inválido.")
                imagem.load()
                # Transpose in place where Pillow supports it; conversion writes
                # directly into the sole output buffer, dropping source metadata.
                orientada = ImageOps.exif_transpose(imagem, in_place=True) or imagem
                limpa = orientada.convert("RGB" if formato == "JPEG" else "RGBA")
                saida = io.BytesIO()
                limpa.save(saida, format=formato, optimize=False)
                if saida.tell() > limite_bytes:
                    raise ErroValidacaoArquivo("Imagem normalizada excede o limite.", 413)
                normalizada = saida.getvalue()
    except ErroValidacaoArquivo:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError,
            Image.DecompressionBombWarning, Image.DecompressionBombError) as erro:
        raise ErroValidacaoArquivo("Imagem inválida, truncada ou grande demais.") from erro

    if not normalizada or len(normalizada) > limite_bytes:
        raise ErroValidacaoArquivo("Imagem normalizada excede o limite.", 413)
    nome_base = nome_seguro.rsplit(".", 1)[0].strip("._")[:200] or "foto"
    nome_original = f"{nome_base}.{extensao_final}"
    preparada = FileStorage(stream=io.BytesIO(normalizada), filename=nome_original, content_type=mime)
    return preparada, nome_original, mime, len(normalizada), hashlib.sha256(normalizada).hexdigest()


def diretorio_pod(pod_upload_folder):
    """Ensure the dedicated POD root exists with owner-only POSIX access."""
    destino = validar_raiz_pod_sem_reparse(pod_upload_folder)
    os.makedirs(destino, mode=0o700, exist_ok=True)
    destino = validar_raiz_pod_sem_reparse(destino)
    if os.name != "nt":
        os.chmod(destino, 0o700)
        if os.stat(destino).st_mode & 0o077:
            raise PermissionError("Diretório POD não possui modo privado.")
    return destino


def _identidade(caminho):
    info = os.lstat(caminho)
    if not stat.S_ISREG(info.st_mode):
        raise ErroLimpezaFotoPod("O caminho não é um arquivo regular.")
    return info.st_dev, info.st_ino


def _remover_proprio(caminho, identidade, logger=None):
    try:
        atual = _identidade(caminho)
        if atual != identidade:
            raise ErroLimpezaFotoPod("Arquivo substituído; limpeza recusada.")
        os.unlink(caminho)
    except FileNotFoundError:
        return
    except OSError:
        (logger or LOGGER).exception("Falha ao limpar arquivo POD; reconciliação necessária.")
        raise ErroLimpezaFotoPod(f"Falha ao limpar arquivo criado: {caminho}")


def salvar_foto_pod(arquivo_preparado, diretorio):
    extensao = str(arquivo_preparado.filename or "").rsplit(".", 1)[-1].lower()
    if extensao not in {"jpg", "png"}:
        raise ErroValidacaoArquivo("Extensão normalizada inválida.")
    if os.path.islink(diretorio):
        raise ErroValidacaoArquivo("Diretório POD não pode ser symlink.")
    pasta = diretorio_pod(diretorio)
    for _ in range(10):
        nome = f"{uuid4().hex}.{extensao}"
        caminho = os.path.abspath(os.path.join(pasta, nome))
        if os.path.commonpath([pasta, caminho]) != pasta:
            raise ErroValidacaoArquivo("Caminho de arquivo inválido.")
        criado = False
        identidade = None
        try:
            arquivo_preparado.stream.seek(0)
            fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            criado = True
            try:
                identidade = (os.fstat(fd).st_dev, os.fstat(fd).st_ino)
                with os.fdopen(fd, "wb") as destino:
                    fd = -1
                    while True:
                        bloco = arquivo_preparado.stream.read(TAMANHO_BLOCO)
                        if not bloco:
                            break
                        destino.write(bloco)
                    destino.flush()
                    os.fsync(destino.fileno())
            finally:
                if fd >= 0:
                    os.close(fd)
            arquivo_preparado.stream.seek(0)
            return nome, caminho, identidade
        except FileExistsError:
            continue
        except Exception:
            if criado:
                _remover_proprio(caminho, identidade)
            raise
    raise RuntimeError("Não foi possível reservar nome UUID para a imagem.")


def limpar_arquivos_criados(arquivos, logger=None):
    """Recebe apenas tuplas (caminho, identidade) retornadas no salvamento."""
    for caminho, identidade in tuple(arquivos or ()):
        _remover_proprio(caminho, identidade, logger)


def executar_reserva_pod_sqlite(
    engine, *, status_sql, status_params, contagem_sql, contagem_params,
    insercao_sql, insercao_params, maximo,
):
    """Executa três instruções Core na única conexão que mantém o lock.

    As instruções de status e contagem devem ser SELECTs; insercao_sql deve
    ser um INSERT. Esta API não aceita callback, Session ORM ou efeitos
    colaterais Python. Ela é a única responsável por commit/rollback.
    """
    if engine.dialect.name != "sqlite":
        raise ValueError("Este helper de reserva foi projetado para SQLite.")
    with engine.connect() as connection:
        if connection.in_transaction():
            raise RuntimeError("Conexão já possui transação; reserva POD recusada.")
        connection.exec_driver_sql("PRAGMA busy_timeout = 10000")
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            status = connection.execute(text(status_sql), status_params).scalar_one_or_none()
            if status is None:
                raise LookupError("Viagem não autorizada para reserva POD.")
            if not status:
                raise ValueError("Status da viagem não permite anexar POD.")
            total = connection.execute(text(contagem_sql), contagem_params).scalar_one()
            if total >= maximo:
                connection.rollback()
                return False
            resultado = connection.execute(text(insercao_sql), insercao_params)
            connection.commit()
            return resultado.rowcount == 1
        except Exception:
            connection.rollback()
            raise


def salvar_com_registro_pod(arquivo_preparado, diretorio, persistir):
    """Compensa a gravação se a persistência da linha falhar.

    `persistir(nome, identidade)` precisa usar a API transacional Core e
    propagar erros. Falha na limpeza também é propagada e registrada.
    """
    nome, caminho, identidade = salvar_foto_pod(arquivo_preparado, diretorio)
    try:
        persistir(nome, identidade)
    except Exception:
        limpar_arquivos_criados(((caminho, identidade),))
        raise
    return nome, caminho

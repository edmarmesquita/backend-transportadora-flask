import os
import re
import stat
import ctypes

from flask import Blueprint, current_app, jsonify, request, send_from_directory, Response
from flask_jwt_extended import get_jwt_identity, jwt_required

from extensions import db
from models.comprovantes import ArquivoComprovanteViagem
from models.usuarios import UsuarioSistema
from services.autorizacao_comprovantes import (
    arquivo_pod_visivel_cliente,
    cliente_pode_acessar_viagem,
    motorista_pode_acessar_viagem,
)
from werkzeug.wsgi import wrap_file


comprovantes_bp = Blueprint("comprovantes", __name__)


def _canonical_path(path):
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def _path_is_within(path, parent):
    try:
        return os.path.commonpath([_canonical_path(path), _canonical_path(parent)]) == _canonical_path(parent)
    except (OSError, ValueError):
        return False


def _contains_reparse_point(path):
    absolute = os.path.abspath(path)
    drive, tail = os.path.splitdrive(absolute)
    cursor = drive + os.sep if drive else os.sep
    for component in tail.split(os.sep):
        if not component:
            continue
        cursor = os.path.join(cursor, component)
        try:
            info = os.lstat(cursor)
        except FileNotFoundError:
            return False
        attributes = getattr(info, "st_file_attributes", 0)
        if stat.S_ISLNK(info.st_mode) or attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            return True
    return False


def _windows_handle_path(fd):
    import msvcrt

    handle = msvcrt.get_osfhandle(fd)
    get_final_path = ctypes.windll.kernel32.GetFinalPathNameByHandleW
    get_final_path.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_uint]
    get_final_path.restype = ctypes.c_uint
    buffer = ctypes.create_unicode_buffer(32768)
    length = get_final_path(handle, buffer, len(buffer), 0)
    if not length or length >= len(buffer):
        raise OSError("Não foi possível validar o caminho do handle POD.")
    path = buffer.value
    if path.startswith("\\\\?\\UNC\\"):
        path = "\\\\" + path[8:]
    elif path.startswith("\\\\?\\"):
        path = path[4:]
    return path


def _runtime_platform():
    return os.name


def _open_pod_file(path, root):
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    platform = _runtime_platform()
    if platform != "nt":
        flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("O objeto POD aberto não é arquivo regular.")
        if platform == "nt":
            actual_path = _windows_handle_path(fd)
            if not _path_is_within(actual_path, root) or _canonical_path(actual_path) == _canonical_path(root):
                raise OSError("O handle POD aponta para fora da raiz privada.")
        elif _contains_reparse_point(path):
            raise OSError("O caminho POD contém symlink ou reparse point.")
        return os.fdopen(fd, "rb")
    except Exception:
        os.close(fd)
        raise


@comprovantes_bp.route(
    "/api/comprovantes/arquivos/<int:arquivo_id>/download",
    methods=["GET"]
)
@jwt_required()
def api_download_arquivo_comprovante(arquivo_id):
    usuario_id = int(get_jwt_identity())
    usuario = db.session.get(UsuarioSistema, usuario_id)

    if not usuario or not usuario.ativo:
        return jsonify({"erro": "Usuário não autorizado."}), 401

    arquivo = db.session.get(ArquivoComprovanteViagem, arquivo_id)

    if not arquivo or not arquivo.viagem:
        return jsonify({"erro": "Arquivo não encontrado."}), 404

    perfil = str(usuario.perfil).strip().lower()

    if perfil in ["administrador", "operador"]:
        autorizado = True
    elif perfil == "motorista":
        autorizado = motorista_pode_acessar_viagem(
            usuario,
            arquivo.viagem
        )
    elif perfil == "cliente":
        autorizado = (
            arquivo_pod_visivel_cliente(arquivo)
            and cliente_pode_acessar_viagem(usuario, arquivo.viagem)
        )
    else:
        autorizado = False

    if not autorizado:
        return jsonify({"erro": "Acesso não autorizado ao arquivo."}), 403

    nome_arquivo = str(arquivo.nome_arquivo or "").strip()

    if not nome_arquivo or os.path.isabs(nome_arquivo):
        return jsonify({"erro": "Arquivo não encontrado."}), 404

    upload_folder = os.path.abspath(current_app.config["UPLOAD_FOLDER"])
    if arquivo.tipo_arquivo == ArquivoComprovanteViagem.TIPO_POD_ENTREGA:
        if re.fullmatch(r"[0-9a-f]{32}\.(?:jpg|png)", nome_arquivo):
            pod_folder = os.path.abspath(
                current_app.config["POD_UPLOAD_FOLDER"]
            )
            caminho_pod = os.path.abspath(
                os.path.join(pod_folder, nome_arquivo)
            )
            if (
                not _path_is_within(caminho_pod, pod_folder)
                or caminho_pod == pod_folder
                or _contains_reparse_point(caminho_pod)
                or not os.path.isfile(caminho_pod)
            ):
                return jsonify({"erro": "Arquivo não encontrado."}), 404
            try:
                arquivo_pod = _open_pod_file(caminho_pod, pod_folder)
            except (OSError, ValueError):
                return jsonify({"erro": "Arquivo nÃ£o encontrado."}), 404
            resposta = Response(
                wrap_file(request.environ, arquivo_pod),
                mimetype="image/jpeg" if nome_arquivo.endswith(".jpg") else "image/png",
                direct_passthrough=True,
            )
            resposta.call_on_close(arquivo_pod.close)
            resposta.headers["Content-Disposition"] = "inline; filename=" + nome_arquivo
            return resposta

    if os.path.basename(nome_arquivo) != nome_arquivo:
        return jsonify({"erro": "Arquivo não encontrado."}), 404
    caminho_arquivo = os.path.abspath(
        os.path.join(upload_folder, nome_arquivo)
    )

    if (
        os.path.commonpath([upload_folder, caminho_arquivo]) != upload_folder
        or not os.path.isfile(caminho_arquivo)
    ):
        return jsonify({"erro": "Arquivo não encontrado."}), 404

    return send_from_directory(
        upload_folder,
        nome_arquivo,
        as_attachment=False,
        download_name=nome_arquivo
    )

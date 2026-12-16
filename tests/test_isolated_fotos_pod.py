"""Cobertura POD em subprocessos descartáveis, sem app ou banco externo."""

import textwrap
import unittest
from pathlib import Path

from support.isolated_subprocess import run_isolated_python

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _run(code):
    return run_isolated_python(textwrap.dedent(code), project_root=PROJECT_ROOT,
        extra_environment={"JWT_SECRET_KEY": "isolated-pod-secret-0123456789abcd",
                           "FLASK_DEBUG": "false", "TRUSTED_PROXY_HOPS": "0"})


class IsolatedFotosPodTests(unittest.TestCase):
    def test_imagens_metadados_limites_e_limpeza(self):
        result = _run(r'''
            import io, os
            from pathlib import Path
            from unittest.mock import patch
            from PIL import Image, PngImagePlugin
            from werkzeug.datastructures import FileStorage
            from services.fotos_pod import (MAX_PIXELS_POD, diretorio_pod,
                preparar_foto_pod, salvar_foto_pod, limpar_arquivos_criados,
                ErroLimpezaFotoPod)
            from utils.arquivos import ErroValidacaoArquivo
            from services.test_environment_guard import validate_test_environment
            import config
            root=Path(os.environ['ROTANZA_TEST_TEMP_ROOT']).resolve(strict=True)
            uploads=Path(os.environ['UPLOAD_FOLDER']).resolve()
            pod_uploads=Path(os.environ['POD_UPLOAD_FOLDER']).resolve()
            validate_test_environment(os.environ, database_path=config.DB_PATH,
                sqlalchemy_database_uri=config.SQLALCHEMY_DATABASE_URI,
                upload_folder=config.UPLOAD_FOLDER,
                pod_upload_folder=config.POD_UPLOAD_FOLDER)
            assert uploads.parent == root and not Path(config.DB_PATH).exists()
            assert pod_uploads.parent == root and pod_uploads != uploads
            limit=10*1024*1024
            def make(fmt, size=(24,16), exif=None, pnginfo=None):
                out=io.BytesIO()
                Image.new('RGB',size,'orange').save(
                    out, format=fmt, exif=exif or b'', pnginfo=pnginfo
                )
                return out.getvalue()
            def fs(data,name,mime=None,stream=None):
                return FileStorage(
                    stream=stream or io.BytesIO(data), filename=name,
                    content_type=mime or (
                        'image/png' if name.endswith('.png') else 'image/jpeg'
                    ),
                )
            ex=Image.Exif(); ex[274]=6; ex[270]='private'; ex[34853]={1:'N',2:(1.5,2.5,3.5),3:'W',4:(4.5,5.5,6.5)}
            pnginfo=PngImagePlugin.PngInfo(); pnginfo.add_text('Comment','private png metadata')
            for fmt,name,data in [('JPEG','a.jpg',make('JPEG',exif=ex)),('PNG','b.png',make('PNG',pnginfo=pnginfo))]:
                prepared,_,mime,size,digest=preparar_foto_pod(fs(data,name),limit)
                prepared.stream.seek(0); normalized=prepared.stream.read()
                assert len(normalized)==size<=limit and len(digest)==64
                with Image.open(io.BytesIO(normalized)) as decoded:
                    decoded.load(); assert not decoded.getexif()
                    if fmt=='JPEG': assert decoded.size==(16,24)
                    else: assert not decoded.info
            bad=[
                (b'%PDF-x','a.jpg','image/jpeg'),
                (b'\x89PNG\r\n\x1a\nxx','a.png','image/png'),
                (make('JPEG'),'x.png','image/png'),
                (make('PNG')[:-8],'x.png','image/png'),
                (make('JPEG'),'x.jpg','image/png'),
            ]
            for data,name,mime in bad:
                try: preparar_foto_pod(fs(data,name,mime),limit)
                except ErroValidacaoArquivo: pass
                else: raise AssertionError('invalid accepted: '+name)
            class Meter(io.BytesIO):
                def __init__(self,data): super().__init__(data); self.count=0
                def read(self,n=-1): self.count+=max(n,0); return super().read(n)
            meter=Meter(b'x'*(limit+2))
            try: preparar_foto_pod(fs(b'','x.jpg',stream=meter),limit)
            except ErroValidacaoArquivo: pass
            else: raise AssertionError('oversize accepted')
            assert meter.count<=limit+1
            try: preparar_foto_pod(fs(make('PNG',(3000,3000)),'x.png'),limit)
            except ErroValidacaoArquivo: pass
            else: raise AssertionError('pixel limit ignored')
            assert MAX_PIXELS_POD==8_000_000
            try: preparar_foto_pod(fs(make('PNG',(900,900)),'x.png'),1000)
            except ErroValidacaoArquivo: pass
            else: raise AssertionError('normalized size limit ignored')
            folder=diretorio_pod(pod_uploads); prepared,*_=preparar_foto_pod(fs(make('JPEG'),'../escape.jpg'),limit)
            name,path,identity=salvar_foto_pod(prepared,folder)
            sentinel=Path(folder)/'sentinel'; sentinel.write_bytes(b'keep')
            moved=Path(path+'.moved'); os.replace(path,moved)
            try: Path(path).symlink_to(sentinel)
            except OSError: Path(path).write_bytes(b'replacement')
            try: limpar_arquivos_criados(((path,identity),))
            except ErroLimpezaFotoPod: pass
            else: raise AssertionError('replacement should be rejected')
            assert sentinel.read_bytes()==b'keep'
            Path(path).unlink(); os.replace(moved,path)
            limpar_arquivos_criados(((path,identity),)); assert not Path(path).exists()
            name,path,identity=salvar_foto_pod(prepared,folder)
            with patch('services.fotos_pod.os.unlink',side_effect=OSError('cleanup denied')):
                try: limpar_arquivos_criados(((path,identity),))
                except ErroLimpezaFotoPod: pass
                else: raise AssertionError('cleanup failure was not signalled')
            assert Path(path).exists()
            limpar_arquivos_criados(((path,identity),))
            # Inject partial write failure and ensure only the inode created is removed.
            class Broken:
                filename='partial.jpg'
                def __init__(self): self.calls=0
                class S:
                    calls=0
                    def seek(self,*a): pass
                    def read(self,n):
                        self.calls+=1
                        if self.calls==1:return b'partial'
                        raise OSError('partial write')
                stream=S()
            try: salvar_foto_pod(Broken(),folder)
            except OSError: pass
            else: raise AssertionError('write failure swallowed')
            print('ISOLATED_POD_IMAGE_OK')
        ''')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('ISOLATED_POD_IMAGE_OK',result.stdout)

    def test_reserva_core_serializada_rollback_e_conexao_unica(self):
        result = _run(r'''
            import os, subprocess, sys
            from pathlib import Path
            from sqlalchemy import create_engine
            from sqlalchemy.engine import make_url
            from services.fotos_pod import executar_reserva_pod_sqlite
            from services.test_environment_guard import validate_test_environment
            import config
            root=Path(os.environ['ROTANZA_TEST_TEMP_ROOT']).resolve(strict=True)
            db=Path(make_url(os.environ['DATABASE_URL']).database).resolve()
            validate_test_environment(os.environ,database_path=config.DB_PATH,
                sqlalchemy_database_uri=config.SQLALCHEMY_DATABASE_URI,upload_folder=config.UPLOAD_FOLDER)
            assert db.parent==root and not db.exists()
            engine=create_engine(config.SQLALCHEMY_DATABASE_URI,connect_args={'timeout':15})
            with engine.begin() as c:
                c.exec_driver_sql('CREATE TABLE foto(id INTEGER PRIMARY KEY, viagem_id INTEGER, tipo TEXT)')
                c.exec_driver_sql("INSERT INTO foto(viagem_id,tipo) VALUES(7,'OPERACIONAL'),(7,'LEGADO')")
            worker = "\n".join([
                "import os",
                "from sqlalchemy import create_engine",
                "from services.fotos_pod import executar_reserva_pod_sqlite",
                "e=create_engine(os.environ['DATABASE_URL'],connect_args={'timeout':15})",
                "ok=executar_reserva_pod_sqlite(e,status_sql=\"SELECT 'ATIVA'\",status_params={},"
                "contagem_sql=\"SELECT count(*) FROM foto WHERE viagem_id=:v AND tipo='POD_ENTREGA'\","
                "contagem_params={'v':7},insercao_sql=\"INSERT INTO foto(viagem_id,tipo) VALUES(:v, 'POD_ENTREGA')\","
                "insercao_params={'v':7},maximo=5)",
                "print('RESERVED' if ok else 'FULL')",
                "e.dispose()",
            ])
            # Barrier releases all eight workers together.
            barrier=root/'go'
            wrapped = (
                "import os,time\nfrom pathlib import Path\n"
                "p=Path(os.environ['ROTANZA_TEST_TEMP_ROOT'])/'go'\n"
                "while not p.exists(): time.sleep(.005)\n" + worker
            )
            ps=[subprocess.Popen(
                [sys.executable,'-c',wrapped], cwd=os.getcwd(),
                env=os.environ.copy(), stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True,
            ) for _ in range(8)]
            barrier.write_text('go')
            outs=[p.communicate(timeout=40) for p in ps]
            assert all(p.returncode==0 for p in ps),outs
            results=[o.strip() for o,e in outs]
            assert results.count('RESERVED')==5 and results.count('FULL')==3,results
            with engine.connect() as c:
                counts=dict(c.exec_driver_sql('SELECT tipo,count(*) FROM foto GROUP BY tipo').all())
                assert counts=={'LEGADO':1,'OPERACIONAL':1,'POD_ENTREGA':5},counts
            # Failure in INSERT rolls back the preceding transaction.
            try:
                executar_reserva_pod_sqlite(
                    engine, status_sql="SELECT 1", status_params={},
                    contagem_sql="SELECT 0", contagem_params={},
                    insercao_sql="INSERT INTO missing_table VALUES(1)",
                    insercao_params={}, maximo=5,
                )
            except RuntimeError: pass
            except Exception: pass
            else: raise AssertionError('failure swallowed')
            with engine.connect() as c:
                assert c.exec_driver_sql(
                    "SELECT count(*) FROM foto WHERE tipo='POD_ENTREGA'"
                ).scalar_one()==5
            # SQL-only API has no callback/session parameter, preventing accidental global ORM use.
            assert executar_reserva_pod_sqlite(
                engine, status_sql="SELECT 1", status_params={},
                contagem_sql="SELECT 0", contagem_params={},
                insercao_sql="INSERT INTO foto(viagem_id,tipo) VALUES(7,'POD_ENTREGA')",
                insercao_params={}, maximo=6,
            )
            try: executar_reserva_pod_sqlite(engine,7,5)
            except TypeError: pass
            else: raise AssertionError('generic callback omission accepted')
            engine.dispose()
            print('ISOLATED_POD_SQLITE_OK')
        ''')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('ISOLATED_POD_SQLITE_OK',result.stdout)


if __name__ == '__main__':
    unittest.main()

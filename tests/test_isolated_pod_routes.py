"""HTTP POD tests run only in the disposable SQLite/upload harness."""

import textwrap
import unittest
from pathlib import Path

from support.isolated_subprocess import run_isolated_python


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _run(code):
    return run_isolated_python(
        textwrap.dedent(code),
        project_root=PROJECT_ROOT,
        extra_environment={
            "JWT_SECRET_KEY": "isolated-pod-route-secret-0123456789",
            "ADMIN_BOOTSTRAP_NOME": "POD Test Admin",
            "ADMIN_BOOTSTRAP_USUARIO": "pod-test-admin",
            "ADMIN_BOOTSTRAP_EMAIL": "pod-test-admin@example.invalid",
            "ADMIN_BOOTSTRAP_SENHA": "pod-test-admin-password",
            "FLASK_DEBUG": "false",
            "TRUSTED_PROXY_HOPS": "0",
        },
    )


class IsolatedPodRouteTests(unittest.TestCase):
    def test_download_platform_selection_and_no_global_msvcrt_dependency(self):
        result = _run(r'''
            import importlib.abc, os, sys, tempfile
            from pathlib import Path
            from unittest.mock import patch
            class BlockMsvcrt(importlib.abc.MetaPathFinder):
                def find_spec(self, fullname, path=None, target=None):
                    if fullname == 'msvcrt': raise ImportError('blocked msvcrt import')
                    return None
            sys.meta_path.insert(0,BlockMsvcrt())
            import routes.comprovantes as route
            assert 'msvcrt' not in route.__dict__
            root=Path(os.environ['ROTANZA_TEST_TEMP_ROOT'])
            private=root/'pod-uploads'; private.mkdir(exist_ok=True)
            candidate=private/('a'*32+'.jpg'); candidate.write_bytes(b'jpeg-stream')

            # POSIX branch selection is simulated on this Windows host. Real open/fstat still run.
            real_open=os.open
            observed=[]
            def checked_open(path,flags,*args):
                observed.append(flags)
                return real_open(path,flags,*args)
            with patch.object(route,'_runtime_platform',return_value='posix'), patch.object(route.os,'open',side_effect=checked_open), patch.object(route.os,'fstat',wraps=os.fstat) as fstat:
                stream=route._open_pod_file(str(candidate),str(private))
                assert stream.read()==b'jpeg-stream'
                stream.close()
                assert fstat.call_count==1
            expected=os.O_RDONLY|getattr(os,'O_BINARY',0)|getattr(os,'O_NOFOLLOW',0)
            assert observed==[expected],(observed,expected)

            # Windows branch selection is simulated; the final handle path is checked.
            with patch.object(route,'_runtime_platform',return_value='nt'), patch.object(route,'_windows_handle_path',return_value=str(candidate)) as final_path:
                stream=route._open_pod_file(str(candidate),str(private))
                assert stream.read()==b'jpeg-stream'
                stream.close()
                final_path.assert_called_once()
            print('ISOLATED_POD_DOWNLOAD_PORTABILITY_OK')
        ''')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("ISOLATED_POD_DOWNLOAD_PORTABILITY_OK", result.stdout)

    def test_upload_auth_limit_visibility_compensation_and_optional_finish(self):
        result = _run(r'''
            import io, os
            from pathlib import Path
            from unittest.mock import patch
            from PIL import Image
            from sqlalchemy.engine import make_url
            import app
            from extensions import db
            from flask_jwt_extended import create_access_token
            from models.clientes import Cliente, ClienteUsuario
            from models.comprovantes import ArquivoComprovanteViagem
            from models.historicos import HistoricoViagem
            from models.operacao import Rastreamento, Viagem
            from models.recursos import Motorista, Veiculo
            from models.usuarios import UsuarioSistema
            import routes.portal_motorista as motorista_routes

            # O limite do endpoint não faz parte do cenário de regras POD.
            motorista_routes.verificar_limite=lambda regras: None

            root=Path(os.environ['ROTANZA_TEST_TEMP_ROOT']).resolve(strict=True)
            database=Path(make_url(app.app.config['SQLALCHEMY_DATABASE_URI']).database).resolve()
            uploads=Path(app.app.config['UPLOAD_FOLDER']).resolve()
            pod_root=Path(app.app.config['POD_UPLOAD_FOLDER']).resolve()
            assert database.parent==root and uploads.parent==root and pod_root.parent==root
            assert pod_root != uploads and not pod_root.is_relative_to(Path(app.app.static_folder or root/'static'))
            assert os.environ['REDIS_URL']==''

            def jpeg():
                out=io.BytesIO()
                Image.new('RGB',(20,12),'navy').save(out,format='JPEG')
                return out.getvalue()
            def png():
                out=io.BytesIO()
                Image.new('RGB',(20,12),'green').save(out,format='PNG')
                return out.getvalue()

            with app.app.app_context():
                cliente_a=Cliente(razao_social='POD Cliente A')
                cliente_b=Cliente(razao_social='POD Cliente B')
                db.session.add_all([cliente_a,cliente_b]); db.session.flush()
                users=[
                    UsuarioSistema(nome='Motorista A',usuario='pod-driver-a',email='pod-driver-a@example.invalid',senha='x',perfil='motorista',ativo=True),
                    UsuarioSistema(nome='Motorista B',usuario='pod-driver-b',email='pod-driver-b@example.invalid',senha='x',perfil='motorista',ativo=True),
                    UsuarioSistema(nome='Inativo',usuario='pod-driver-inactive',email='pod-driver-inactive@example.invalid',senha='x',perfil='motorista',ativo=True),
                    UsuarioSistema(nome='Operador',usuario='pod-driver-wrong-role',email='pod-driver-role@example.invalid',senha='x',perfil='operador',ativo=True),
                    UsuarioSistema(nome='Cliente A',usuario='pod-client-a',email='pod-client-a@example.invalid',senha='x',perfil='cliente',ativo=True),
                    UsuarioSistema(nome='Cliente B',usuario='pod-client-b',email='pod-client-b@example.invalid',senha='x',perfil='cliente',ativo=True),
                ]
                db.session.add_all(users); db.session.flush()
                drivers=[
                    Motorista(nome='Motorista A',usuario_sistema_id=users[0].id,status='Ativo'),
                    Motorista(nome='Motorista B',usuario_sistema_id=users[1].id,status='Ativo'),
                    Motorista(nome='Inativo',usuario_sistema_id=users[2].id,status='Inativo'),
                    Motorista(nome='Operador',usuario_sistema_id=users[3].id,status='Ativo'),
                ]
                db.session.add_all(drivers); db.session.flush()
                db.session.add_all([
                    ClienteUsuario(cliente_id=cliente_a.id,usuario_sistema_id=users[4].id,nome=users[4].nome,empresa=cliente_a.razao_social,email=users[4].email,senha='x',ativo=True),
                    ClienteUsuario(cliente_id=cliente_b.id,usuario_sistema_id=users[5].id,nome=users[5].nome,empresa=cliente_b.razao_social,email=users[5].email,senha='x',ativo=True),
                ])
                cargas=[
                    Rastreamento(codigo='POD-ROUTE-A',cliente=cliente_a.razao_social,cliente_id=cliente_a.id,status='Saiu para entrega',local_atual='A',destino='B'),
                    Rastreamento(codigo='POD-ROUTE-B',cliente=cliente_b.razao_social,cliente_id=cliente_b.id,status='Em trânsito',local_atual='A',destino='B'),
                    Rastreamento(codigo='POD-FINAL-OPTIONAL',cliente=cliente_b.razao_social,cliente_id=cliente_b.id,status='Saiu para entrega',local_atual='A',destino='B'),
                    Rastreamento(codigo='POD-ROUTE-INACTIVE',cliente=cliente_a.razao_social,cliente_id=cliente_a.id,status='Saiu para entrega',local_atual='A',destino='B'),
                    Rastreamento(codigo='POD-ROUTE-ROLE',cliente=cliente_a.razao_social,cliente_id=cliente_a.id,status='Saiu para entrega',local_atual='A',destino='B'),
                ]
                db.session.add_all(cargas); db.session.flush()
                vehicle=Veiculo(placa='POD-TEST-01',status='Disponível')
                db.session.add(vehicle); db.session.flush()
                trips=[
                    Viagem(rastreamento_id=cargas[0].id,motorista_id=drivers[0].id,origem='A',destino='B',status='Saiu para entrega'),
                    Viagem(rastreamento_id=cargas[1].id,motorista_id=drivers[1].id,origem='A',destino='B',status='Em trânsito'),
                    Viagem(rastreamento_id=cargas[2].id,motorista_id=drivers[1].id,veiculo_id=vehicle.id,origem='A',destino='B',status='Saiu para entrega'),
                    Viagem(rastreamento_id=cargas[3].id,motorista_id=drivers[2].id,origem='A',destino='B',status='Saiu para entrega'),
                    Viagem(rastreamento_id=cargas[4].id,motorista_id=drivers[3].id,origem='A',destino='B',status='Saiu para entrega'),
                ]
                db.session.add_all(trips); db.session.flush()
                operational=ArquivoComprovanteViagem(viagem_id=trips[0].id,nome_arquivo='operacional.pdf',tipo_arquivo='OPERACIONAL',visibilidade='INTERNO')
                db.session.add(operational); db.session.commit()
                ids={'a':trips[0].id,'b':trips[1].id,'finish':trips[2].id,'inactive':trips[3].id,'role':trips[4].id,'carga_a':cargas[0].id,'driver_a':drivers[0].id,'operational':operational.id}
                tokens={name:create_access_token(identity=str(user.id)) for name,user in zip(('a','b','inactive','role','client_a','client_b'),users)}

            client=app.app.test_client()
            endpoint=lambda trip_id:f"/api/motorista/minhas-viagens/{trip_id}/pod/fotos"
            auth=lambda token:{'Authorization':'Bearer '+token}
            def counts(trip_id):
                with app.app.app_context():
                    return (
                        ArquivoComprovanteViagem.query.filter_by(
                            viagem_id=trip_id, tipo_arquivo='POD_ENTREGA'
                        ).count(),
                        HistoricoViagem.query.filter_by(
                            viagem_id=trip_id
                        ).count(),
                        db.session.get(Viagem,trip_id).status,
                    )
            def send(trip_id,token,data=None,name='photo.jpg',mime='image/jpeg',fields=None):
                payload={'arquivo':(io.BytesIO(jpeg() if data is None else data),name,mime)}
                payload.update(fields or {})
                return client.post(endpoint(trip_id),data=payload,headers=auth(token))

            assert client.post(endpoint(ids['a'])).status_code==401
            assert send(ids['role'],tokens['role']).status_code==403
            assert send(ids['inactive'],tokens['inactive']).status_code==403
            assert send(ids['a'],tokens['b']).status_code==404
            assert send(ids['b'],tokens['b']).status_code==409
            assert send(ids['a'],tokens['a'],fields={'tipo_arquivo':'OPERACIONAL'}).status_code==400
            assert send(ids['a'],tokens['a'],data=jpeg(),name='bad.png',mime='image/jpeg').status_code==400
            assert send(ids['a'],tokens['a'],data=jpeg(),name='bad.jpg',mime='image/png').status_code==400
            assert send(ids['a'],tokens['a'],data=b'\xff\xd8\xffbroken').status_code==400
            oversized=send(ids['a'],tokens['a'],data=b'x'*(10*1024*1024+1))
            assert oversized.status_code==413,oversized.status_code

            _,history_before,status_before=counts(ids['a'])
            response=send(ids['a'],tokens['a'])
            assert response.status_code==201,response.get_json()
            response_text=response.get_data(as_text=True)
            assert str(pod_root) not in response_text
            _,history_after,status_after=counts(ids['a'])
            assert status_after==status_before
            assert history_after==history_before
            assert len(list(pod_root.glob('*.jpg')))==1
            with app.app.app_context():
                stored=ArquivoComprovanteViagem.query.filter_by(viagem_id=ids['a'],tipo_arquivo='POD_ENTREGA').one()
                stored_id=stored.id
                stored_name=stored.nome_arquivo
                assert stored.visibilidade=='CLIENTE' and '/' not in stored_name and '\\' not in stored_name
            assert client.get('/static/pod/'+stored_name).status_code==404

            assert send(ids['a'],tokens['a'],data=png(),name='valid.png',mime='image/png').status_code==201
            for _ in range(3): assert send(ids['a'],tokens['a']).status_code==201
            sixth=send(ids['a'],tokens['a'])
            assert sixth.status_code==409,sixth.get_json()
            with app.app.app_context():
                rows=ArquivoComprovanteViagem.query.filter_by(viagem_id=ids['a']).all()
                pod_rows=[(row.id,row.tipo_arquivo) for row in rows]
            pod_rows=[row for row in pod_rows if row[1]=='POD_ENTREGA']
            assert len(pod_rows)==5
            listed=client.get(f"/api/cliente/minhas-cargas/{ids['carga_a']}/comprovantes",headers=auth(tokens['client_a']))
            assert listed.status_code==200
            listed_ids={item['id'] for item in listed.get_json()['arquivos']}
            assert {row[0] for row in pod_rows} <= listed_ids
            assert ids['operational'] not in listed_ids
            own_download=client.get(f"/api/comprovantes/arquivos/{pod_rows[0][0]}/download",headers=auth(tokens['client_a']),buffered=False)
            assert own_download.status_code==200 and own_download.response
            own_download.close()
            foreign_download=client.get(f"/api/comprovantes/arquivos/{pod_rows[0][0]}/download",headers=auth(tokens['client_b']))
            assert foreign_download.status_code==403
            with app.app.app_context():
                stored= db.session.get(ArquivoComprovanteViagem,pod_rows[0][0])
                original_name=stored.nome_arquivo
                stored.nome_arquivo='../'+original_name
                db.session.commit()
            traversal=client.get(f"/api/comprovantes/arquivos/{pod_rows[0][0]}/download",headers=auth(tokens['client_a']))
            assert traversal.status_code==404
            with app.app.app_context():
                stored=db.session.get(ArquivoComprovanteViagem,pod_rows[0][0])
                stored.nome_arquivo=original_name
                db.session.commit()
            # Swap the checked file for a symlink immediately before open; O_NOFOLLOW rejects it.
            import routes.comprovantes as comprovantes_routes
            real_open=os.open
            target=pod_root/'outside-target.jpg'
            target.write_bytes(b'outside')
            pod_file=pod_root/original_name
            saved=pod_root/'saved-original.jpg'
            swapped_link=[False]
            def swap_then_open(path, flags, *args):
                if Path(path)==pod_file:
                    pod_file.rename(saved)
                    try:
                        pod_file.symlink_to(target)
                        swapped_link[0]=True
                    except (OSError,NotImplementedError): saved.rename(pod_file)
                return real_open(path,flags,*args)
            with patch('routes.comprovantes.os.open',side_effect=swap_then_open):
                swapped=client.get(f"/api/comprovantes/arquivos/{pod_rows[0][0]}/download",headers=auth(tokens['client_a']))
            if swapped_link[0]: assert swapped.status_code==404
            else: assert swapped.status_code==200
            if pod_file.is_symlink(): pod_file.unlink()
            if saved.exists(): saved.rename(pod_file)
            target.unlink()
            foreign_list=client.get(f"/api/cliente/minhas-cargas/{ids['carga_a']}/comprovantes",headers=auth(tokens['client_b']))
            assert foreign_list.status_code==404

            # Commit failure rolls back SQLite and compensates only its new file.
            from sqlalchemy.engine import Connection
            before_files=set(pod_root.iterdir())
            with patch.object(Connection,'commit',side_effect=RuntimeError('commit probe')):
                failed=send(ids['finish'],tokens['b'])
            assert failed.status_code==500
            assert counts(ids['finish'])[0]==0
            assert set(pod_root.iterdir())==before_files

            from services.fotos_pod import limpar_arquivos_criados
            from unittest.mock import patch as patch_cleanup
            from services.fotos_pod import ErroLimpezaFotoPod
            orphan=pod_root/'cleanup-probe.jpg'
            orphan.write_bytes(b'probe')
            orphan_identity=(orphan.stat().st_dev,orphan.stat().st_ino)
            with patch_cleanup('services.fotos_pod.os.unlink',side_effect=OSError('cleanup probe')):
                try:
                    limpar_arquivos_criados(((str(orphan),orphan_identity),))
                except ErroLimpezaFotoPod:
                    pass
                else:
                    raise AssertionError('cleanup failure not propagated')
            assert orphan.exists()
            orphan.unlink()

            # Finalization remains possible on a separate trip without any POD photo.
            finished=client.post(
                f"/api/motorista/minhas-viagens/{ids['finish']}/finalizar",
                json={'recebedor':'Recebedor sem foto'},
                headers=auth(tokens['b']),
            )
            assert finished.status_code==201,finished.get_json()
            assert counts(ids['finish'])[0]==0
            assert os.environ['REDIS_URL']==''
            print('ISOLATED_POD_HTTP_OK')
        ''')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("ISOLATED_POD_HTTP_OK", result.stdout)

    def test_concorrencia_http_oito_processos_reserva_no_maximo_cinco(self):
        result = _run(r'''
            import io, os, subprocess, sys, time
            from concurrent.futures import ThreadPoolExecutor
            from unittest.mock import patch
            from pathlib import Path
            from PIL import Image
            import app
            from extensions import db
            from flask_jwt_extended import create_access_token
            from models.comprovantes import ArquivoComprovanteViagem
            from models.operacao import Rastreamento, Viagem
            from models.recursos import Motorista
            from models.usuarios import UsuarioSistema
            import routes.portal_motorista as motorista_routes

            motorista_routes.verificar_limite=lambda regras: None

            root=Path(os.environ['ROTANZA_TEST_TEMP_ROOT']).resolve(strict=True)
            pod_root=Path(app.app.config['POD_UPLOAD_FOLDER']).resolve()
            with app.app.app_context():
                user=UsuarioSistema(nome='Concurrent Driver',usuario='pod-concurrent-driver',email='pod-concurrent@example.invalid',senha='x',perfil='motorista',ativo=True)
                db.session.add(user); db.session.flush()
                driver=Motorista(nome=user.nome,usuario_sistema_id=user.id,status='Ativo')
                carga=Rastreamento(codigo='POD-CONCURRENT',cliente='Temporary',status='Saiu para entrega',local_atual='A',destino='B')
                db.session.add_all([driver,carga]); db.session.flush()
                viagem=Viagem(rastreamento_id=carga.id,motorista_id=driver.id,origem='A',destino='B',status='Saiu para entrega')
                db.session.add(viagem); db.session.commit()
                viagem_id=viagem.id
                token=create_access_token(identity=str(user.id))
            image_path=root/'worker.jpg'
            output=io.BytesIO(); Image.new('RGB',(20,20),'orange').save(output,format='JPEG'); image_path.write_bytes(output.getvalue())
            token_path=root/'worker.token'; token_path.write_text(token)
            ready=root/'ready'; ready.mkdir()
            barrier=root/'release'
            worker_code="\n".join([
                "import io, os, time, traceback",
                "from pathlib import Path",
                "root=Path(os.environ['ROTANZA_TEST_TEMP_ROOT'])",
                "ready=root/'ready'/(str(os.getpid())+'.ready')",
                "try:",
                " import app",
                " ready.write_text('ready')",
                " deadline=time.monotonic()+90",
                " while not (root/'release').exists() and time.monotonic()<deadline: time.sleep(.005)",
                " if not (root/'release').exists(): raise TimeoutError('release barrier timeout')",
                " import routes.portal_motorista as motorista_routes",
                " motorista_routes.verificar_limite=lambda regras: None",
                " client=app.app.test_client()",
                " data={'arquivo':(io.BytesIO((root/'worker.jpg').read_bytes()),'shot.jpg','image/jpeg')}",
                " response=client.post('/api/motorista/minhas-viagens/"+str(viagem_id)+"/pod/fotos',data=data,headers={'Authorization':'Bearer '+(root/'worker.token').read_text()})",
                " print(response.status_code)",
                "except BaseException:",
                " traceback.print_exc()",
                " raise",
            ])
            real_popen=subprocess.Popen
            with patch('subprocess.Popen') as spawn:
                def spawn_process(*args,**kwargs):
                    if hasattr(subprocess,'CREATE_NO_WINDOW'):
                        kwargs['creationflags']=subprocess.CREATE_NO_WINDOW
                    return real_popen(*args,**kwargs)
                spawn.side_effect=spawn_process
                with ThreadPoolExecutor(max_workers=8) as pool:
                    worker_env=os.environ.copy()
                    worker_env['ROTANZA_POD_WORKER']='1'
                    processes=list(pool.map(
                        lambda _: spawn([sys.executable,'-c',worker_code],cwd=os.getcwd(),env=worker_env.copy(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True),
                        range(8),
                    ))
            deadline=time.monotonic()+60
            while len(list(ready.glob('*.ready')))<8 and time.monotonic()<deadline: time.sleep(.02)
            ready_count=len(list(ready.glob('*.ready')))
            if ready_count != 8:
                barrier.write_text('abort')
                outputs=[process.communicate(timeout=110) for process in processes]
                raise AssertionError(f'workers did not reach barrier ({ready_count}/8): {outputs}')
            barrier.write_text('go')
            outputs=[process.communicate(timeout=60) for process in processes]
            assert all(process.returncode==0 for process in processes),outputs
            codes=[int(stdout.strip()) for stdout,stderr in outputs]
            assert codes.count(201)==5 and codes.count(409)==3,codes
            with app.app.app_context():
                assert ArquivoComprovanteViagem.query.filter_by(viagem_id=viagem_id,tipo_arquivo='POD_ENTREGA').count()==5
            assert len(list(pod_root.glob('*')))==5
            print('ISOLATED_POD_HTTP_CONCURRENCY_OK')
        ''')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("ISOLATED_POD_HTTP_CONCURRENCY_OK", result.stdout)


if __name__ == "__main__":
    unittest.main()

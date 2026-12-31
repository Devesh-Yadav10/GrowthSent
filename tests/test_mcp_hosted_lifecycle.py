"""Regression coverage for operator-pinned hosted transport and reversible stdio installs.

TLS integration uses a temporary trusted local certificate, not a production
identity or transport bypass. Nothing is sent outside loopback.
"""
import asyncio
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from fastapi.testclient import TestClient
from growthsent_mcp import __main__ as cli
from growthsent_mcp.installer import plan_install,apply_install,plan_remove,apply_remove
from growthsent_workspace.main import create_app
from growthsent_workspace.storage import initialize

APP='https://founder.example.test'
PID='a'*32

def settings(tmp_path,service,origin=APP):
    repo=tmp_path/'repo';repo.mkdir(exist_ok=True)
    return cli.configure(SimpleNamespace(repo=str(repo),data_home=str(tmp_path/'private'),
        app_origin=origin,service_origin=service))

def test_hosted_dns_names_require_scoped_project_and_exact_host(tmp_path):
    url='https://www.growthsent.com/p/'+PID
    assert settings(tmp_path,url).service==url
    assert settings(tmp_path,url.replace('www.','preview.')).port==443
    for v in ('https://www.growthsent.com','https://example.com/p/'+PID,url+'?a=1',url+'/embed.js',
              'https://www.growthsent.com:444/p/'+PID,'https://user@www.growthsent.com/p/'+PID):
        with pytest.raises(ValueError):settings(tmp_path,v)
    for origin in (APP+'/',APP+'/path','http://localhost:3000'):
        with pytest.raises(ValueError):settings(tmp_path,url,origin)


def test_next_mixed_static_group_and_ignored_dynamic_routes(tmp_path):
    from growthsent_mcp.scanner import scan

    repo = tmp_path / 'next_mixed'
    (repo / 'app').mkdir(parents=True)
    (repo / 'app/layout.tsx').write_text('export default function Root({children}) { return <html><body>{children}</body></html> }')
    # Static route + nested route group route (included)
    for rel in (
        'app/bugs/page.tsx',
        'app/(marketing)/billing/page.tsx',
        'app/settings/privacy/page.tsx',
    ):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('export default function Page(){}')
    # Dynamic, catch-all, private, parallel, and API segments (ignored)
    for rel in (
        'app/[tenant]/billing/page.tsx',
        'app/[...slug]/page.tsx',
        'app/_internal/bugs/page.tsx',
        'app/@modal/privacy/page.tsx',
        'app/api/billing/page.tsx',
    ):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('export default function Ignored(){}')

    first = scan(repo)
    second = scan(repo)
    assert first == second
    assert first['framework'] == 'next-app'
    assert first['spaces'] == ['general', 'bugs', 'billing', 'privacy']
    assert first['rules'] == [
        {'prefix': '/settings/privacy', 'space': 'privacy'},
        {'prefix': '/billing', 'space': 'billing'},
        {'prefix': '/bugs', 'space': 'bugs'},
        {'prefix': '/', 'space': 'general'},
    ]
    evidence = set(first['evidence'])
    assert 'app/(marketing)/billing/page.tsx' in evidence
    assert all('[tenant]' not in e and '[...slug]' not in e and '_internal' not in e and '@modal' not in e and '/api/' not in e for e in evidence)

def test_only_exact_hosted_fallback_can_be_approved(tmp_path,monkeypatch):
    url='https://www.growthsent.com/p/'+PID;cfg=settings(tmp_path,url)
    data={'project':PID,'app_origin':APP,'support_origin':None,'support_page_url':url+'/full/'}
    monkeypatch.setattr(cli,'_request',lambda *a,**kw:(200,json.dumps(data).encode(),{}))
    assert cli.verified_support_origin(cfg,'overlay_and_page')==url+'/full/'
    for bad in (url+'/full/?origin=foo','https://elsewhere.example.test',url+'-other/full/'):
        data['support_page_url']=bad
        with pytest.raises(ValueError):cli.verified_support_origin(cfg,'overlay_and_page')

@pytest.mark.parametrize('source',[
    '<html><body>inline</body></html>',
    '<html>\n<body>\n  Hi\n</body>\n</html>\n',
    '<html>\r\n <body>\r\n  Hi\r\n </body>\r\n</html>\r\n',
])
def test_reversible_if_exact_and_noop_replay(tmp_path,source):
    cfg=settings(tmp_path,'https://www.growthsent.com/p/'+PID)
    target=cfg.repo/'index.html';target.write_bytes(source.encode())
    first=plan_install(cfg.repo,cfg.service)
    apply_install(cfg.repo,cfg.service,first['fingerprint'])
    patch=plan_remove(cfg.repo,cfg.service)
    assert patch['operation']=='remove'
    assert apply_remove(cfg.repo,cfg.service,patch['fingerprint'])['applied']
    assert target.read_bytes()==source.encode()
    empty=plan_remove(cfg.repo,cfg.service)
    assert not empty['changed'] and not apply_remove(cfg.repo,cfg.service,empty['fingerprint'])['applied']

@pytest.mark.parametrize('source',[
    '<!doctype html><HTML><HEAD></HEAD><BODY>Uppercase</BODY></HTML>\n',
    '<!doctype html><hTmL><HeAd></HeAd><bOdY>Mixed case</bOdY></hTmL>\r\n',
])
def test_uppercase_body_entrypoint_install_and_remove_are_byte_exact(tmp_path,source):
    cfg=settings(tmp_path,'https://www.growthsent.com/p/'+PID)
    target=cfg.repo/'index.html';original=source.encode()
    target.write_bytes(original)

    install=plan_install(cfg.repo,cfg.service)
    assert install['framework']=='static'
    assert install['changed']
    assert '</BODY>' in source or '</bOdY>' in source
    assert apply_install(cfg.repo,cfg.service,install['fingerprint'])['applied']

    removal=plan_remove(cfg.repo,cfg.service)
    assert removal['operation']=='remove' and removal['changed']
    assert apply_remove(cfg.repo,cfg.service,removal['fingerprint'])['applied']
    assert target.read_bytes()==original

@pytest.mark.parametrize('source',[
    '<html><body>missing close</html>',
    '<html>missing body</html>',
    '<html><body>first</body><BODY>second</BODY></html>',
    '<html></body><body>out of order</html>',
])
def test_static_entrypoint_rejects_malformed_or_ambiguous_body(tmp_path,source):
    cfg=settings(tmp_path,'https://www.growthsent.com/p/'+PID)
    (cfg.repo/'index.html').write_text(source)
    with pytest.raises(ValueError):
        plan_install(cfg.repo,cfg.service)

def test_new_route_refresh_respects_user_changes(tmp_path):
    cfg=settings(tmp_path,'https://www.growthsent.com/p/'+PID); repo=cfg.repo
    (repo/'app').mkdir(); site=repo/'app/layout.tsx'
    site.write_text('export default function Root({children}) { return <html><body>{children}</body></html> }')
    plan=plan_install(repo,cfg.service);apply_install(repo,cfg.service,plan['fingerprint'])
    (repo/'app/billing').mkdir();(repo/'app/billing/page.tsx').write_text('export default function Billing(){}')
    new=plan_install(repo,cfg.service)
    assert new['changed'] and '/billing' in new['rules'][0]['prefix']
    apply_install(repo,cfg.service,new['fingerprint'])
    assert not plan_install(repo,cfg.service)['changed']
    site.write_text(site.read_text().replace('data-growthsent="1"','data-growthsent="custom"'))
    with pytest.raises(ValueError):plan_remove(repo,cfg.service)

def test_cli_reports_browser_challenge_without_replaying_request(tmp_path,monkeypatch):
    calls=[]
    class C:
        def __init__(self,*args,**kwargs):
            assert args[:2]==('www.growthsent.com',443)
            assert kwargs['context'].check_hostname and kwargs['context'].verify_mode==ssl.CERT_REQUIRED
        def request(self,*args,**kwargs):calls.append(args[:2])
        def getresponse(self):return self
        status=403
        def getheader(self,n,d):return 'challenge'
        def close(self):pass
    monkeypatch.setattr(cli,'HTTPSConnection',C)
    cfg=settings(tmp_path,'https://www.growthsent.com/p/'+PID)
    with pytest.raises(ValueError,match='browser challenge'):cli.verified_support_origin(cfg,'overlay')
    assert calls==[('GET','/p/'+PID+'/install-options')]

HTML=(200,b'<html></html>',{'content-type':'text/html','content-security-policy':'frame-ancestors '+APP})
ASSETS={'embed.js':(200,b'/* launcher.css */',{'content-type':'text/javascript'}),'widget':HTML,'full/':HTML,
        'launcher.css':(200,b'a{}',{'content-type':'text/css'})}

@pytest.fixture
def verify_cli(tmp_path,monkeypatch,capsys):
    """Run the real CLI, stubbing only the plan and the asset responses."""
    cfg=settings(tmp_path,'https://www.growthsent.com/p/'+PID)
    def run(*flags,mode='overlay',changed=False,assets=None,plan_error=None):
        def plan(*args):
            if plan_error:raise plan_error
            return {'changed':changed,'target':'index.html',
                    'support_origin':cfg.service+'/full/' if mode=='overlay_and_page' else None}
        def request(_cfg,method,path,**kwargs):
            answer=(ASSETS|(assets or {}))[path.removeprefix('/p/'+PID+'/')]
            if isinstance(answer,Exception):raise answer
            return answer
        monkeypatch.setattr(cli,'choose_plan',plan);monkeypatch.setattr(cli,'_request',request)
        code=cli.main(['--repo',str(cfg.repo),'--data-home',str(tmp_path/'private'),'--app-origin',APP,
                       '--service-origin',cfg.service,'verify','--mode',mode,*flags])
        printed=capsys.readouterr()
        return code,printed.out,printed.err
    run.cfg=cfg
    return run

@pytest.mark.parametrize('case,failed',[
    ({},set()),
    ({'mode':'overlay_and_page'},set()),
    ({'changed':True},set()),
    ({'assets':{'embed.js':(503,b'unavailable',{'content-type':'text/javascript'})}},{'embed.js'}),
    ({'assets':{'launcher.css':(200,b'a{}',{'content-type':'text/html'})}},{'launcher.css'}),
    ({'assets':{'embed.js':(200,b'',{'content-type':'text/javascript'})}},{'embed.js'}),
    ({'assets':{'widget':(200,b'<html></html>',{'content-type':'text/html',
        'content-security-policy':'frame-ancestors https://other.example.test'})}},{'widget'}),
    ({'assets':{'widget':ValueError('synthetic outage')}},{'widget'}),
    ({'mode':'overlay_and_page','assets':{'full/':(404,b'missing',{'content-type':'text/html'})}},{'full/'}),
],ids=['ready-overlay','ready-full-page','source-mismatch','http-status','content-type','empty-body',
       'frame-ancestors','request-error','full-page-asset'])
def test_verify_check_changes_only_the_exit_status(verify_cli,case,failed):
    ready=not case.get('changed') and not failed
    code,output,error=verify_cli(**case)
    assert (code,error)==(0,'')
    assert verify_cli('--check',**case)==(0 if ready else 1,output,'')
    result=json.loads(output)
    assert result['ready_for_site_test'] is ready
    assert {name for name,ok in result['asset_checks'].items() if not ok}==failed
    # The stubs from the last run are still active: the CLI prints this exact result.
    expected=cli.verify_install(verify_cli.cfg,case.get('mode','overlay'))
    assert output==json.dumps(expected,indent=2,ensure_ascii=False)+'\n'

@pytest.mark.parametrize('flags',[(),('--check',)])
def test_verify_operational_error_has_no_json(verify_cli,flags):
    assert verify_cli(*flags,plan_error=ValueError('synthetic failure'))==(1,'','GrowthSent: synthetic failure\n')

@pytest.mark.parametrize('command',[
    ['scan'],['prepare'],['serve'],['owner-token'],['save-grant'],['plan-remove'],['plan'],['mcp'],
    ['apply','fingerprint','--mode','overlay','--confirm'],['remove','fingerprint','--confirm'],
],ids=lambda command:command[0])
def test_check_is_rejected_by_other_commands(tmp_path,capsys,command):
    with pytest.raises(SystemExit) as stopped:cli.main(['--repo',str(tmp_path),*command,'--check'])
    assert stopped.value.code==2
    assert 'unrecognized arguments: --check' in capsys.readouterr().err

def test_stdio_tls_authenticated_dash_grant_install_verify_remove(tmp_path):
    if not shutil.which('openssl'):pytest.skip('OpenSSL test certificate generator unavailable')
    cert,key=tmp_path/'cert.pem',tmp_path/'key.pem'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),
            '-days','2','-subj','/CN=127.0.0.1','-addext','subjectAltName=IP:127.0.0.1'],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    local='http://127.0.0.1:'+str(port)
    db=tmp_path/'workspace'; initialize(db)
    app=create_app(data_dir=db,base_origin=local)
    email,pw='test@example.invalid','A synthetic local fixture'
    app.state.catalog.add_user(email,pw)
    with TestClient(app,base_url=local) as dashboard:
        assert dashboard.post('/api/workspace/login',json={'email':email,'password':pw}).status_code==200
        project=dashboard.post('/api/workspace/projects',json={'name':'MCP test','origin':APP}).json()['project']['id']
        url='https://127.0.0.1:'+str(port)+'/p/'+project
        cfg=settings(tmp_path,url)
        src='<html><body>synthetic</body></html>'
        target=cfg.repo/'index.html';target.write_text(src)
        grant=tmp_path/'approval';grant.touch(mode=0o600)
        runner=('import uvicorn; from growthsent_workspace.main import create_app;'
            f'uvicorn.run(create_app(data_dir={str(db)!r},base_origin={local!r}),host="127.0.0.1",port={port},'
            f'ssl_keyfile={str(key)!r},ssl_certfile={str(cert)!r},access_log=False)')
        server=subprocess.Popen([sys.executable,'-c',runner],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(80):
                if server.poll() is not None:pytest.fail('local HTTPS workspace failed to start')
                try:
                    with socket.create_connection(('127.0.0.1',port),timeout=.2):break
                except OSError:time.sleep(.05)
            else:pytest.fail('local HTTPS workspace did not start')
            async def run():
                params=StdioServerParameters(command=sys.executable,args=['-m','growthsent_mcp','--repo',str(cfg.repo),
                    '--app-origin',APP,'--service-origin',url,'mcp','--allow-apply'],
                    cwd=Path(__file__).resolve().parents[1],env={'PYTHONPATH':os.environ.get('PYTHONPATH',''),
                    'GROWTHSENT_INSTALL_GRANT_FILE':str(grant),'SSL_CERT_FILE':str(cert)})
                async with stdio_client(params) as pipes,ClientSession(*pipes) as session:
                    await session.initialize()
                    async def call(name,**args):
                        r=await session.call_tool(name,args)
                        if r.isError:pytest.fail('Unexpected MCP failure: '+str(r.content))
                        return r.structuredContent
                    assert (await call('plan_widget_install'))['status']=='choice_required'
                    tools={tool.name:tool for tool in (await session.list_tools()).tools}
                    schema=tools['verify_widget_install'].inputSchema
                    assert set(schema['properties'])=={'mode'} and schema['required']==['mode']
                    unready=await call('verify_widget_install',mode='overlay')
                    assert not unready['ready_for_site_test'] and not unready['source_matches']
                    assert all(unready['asset_checks'].values())
                    p=await call('plan_widget_install',mode='overlay')
                    issued=dashboard.post('/api/workspace/projects/'+project+'/install-approvals',
                        json={'mode':'overlay','fingerprint':p['fingerprint']})
                    assert issued.status_code==201
                    raw=issued.json()['grant'];grant.write_text(raw)
                    applied=await call('apply_widget_install',mode='overlay',confirmed=True,expected_fingerprint=p['fingerprint'])
                    assert applied['applied'] and raw not in json.dumps(applied)
                    assert raw not in target.read_text()
                    replay=dashboard.post('/api/workspace/install-check/'+project,json={'mode':'overlay','fingerprint':p['fingerprint'],'app_origin':APP,'support_origin':None},headers={'Authorization':'Bearer '+raw})
                    assert replay.status_code==403
                    verified=await call('verify_widget_install',mode='overlay')
                    assert verified['ready_for_site_test'] and not verified['deployed_site_verified']
                    assert not (await call('plan_widget_install',mode='overlay'))['changed']
                    p=await call('plan_widget_removal')
                    await call('remove_widget_install',expected_fingerprint=p['fingerprint'],confirmed=True)
                    assert target.read_text()==src
            asyncio.run(run())
        finally:
            server.terminate();server.wait(timeout=10)

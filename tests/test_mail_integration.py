"""Offline contract tests: real SMTP dialogue, worker subprocess, authenticated HTTP API.

Everything lives under pytest tmp_path. This file does not import any mail
implementation module, provision cloud resources, query DNS, or send internet mail.
"""
import base64
from contextlib import contextmanager
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
import re
import selectors
import smtplib
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from growthsent_workspace.main import create_app

BASE = 'http://127.0.0.1:8011'
P = '/api/workspace'
ORIGIN = {'Origin': BASE}
PASSPHRASE = 'Synthetic local integration fixture only'
ROOT = Path(__file__).resolve().parents[1]
DOMAIN = 'acme.example.test'
BOX = 'support@' + DOMAIN
ALIAS = 'bugs@' + DOMAIN
SENDER = 'reporter@example.invalid'


def command(module, *args, check=True):
    done = subprocess.run([sys.executable, '-m', module, *map(str, args)], cwd=ROOT,
                          capture_output=True, text=True, timeout=45)
    if check:
        assert done.returncode == 0, done.stderr
    return done


@contextmanager
def receiver(data):
    proc = subprocess.Popen([sys.executable, '-u', '-m', 'growthsent_workspace.mail_inbound',
                             '--data-dir', str(data), '--port', '0'], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            assert sel.select(timeout=25), 'Local SMTP did not start'
            banner = proc.stdout.readline()
        bound = re.search(r"\('127\.0\.0\.1', (\d+)\)", banner)
        assert bound, banner or proc.stderr.read(1024)
        yield int(bound.group(1))
    finally:
        proc.terminate()
        try:
            proc.wait(8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()


def put(client, path, **payload):
    return client.post(path, headers=ORIGIN, json=payload)


def json_ok(response):
    assert response.is_success, (response.status_code, response.text)
    return response.json()


def login(c, email):
    json_ok(put(c, P + '/login', email=email, password=PASSPHRASE))


@pytest.fixture
def users(tmp_path):
    first, second = 'acme@example.invalid', 'other@example.invalid'
    from growthsent_workspace.storage import initialize
    initialize(tmp_path)
    app = create_app(data_dir=tmp_path)
    # Only fixture setup: accounts have no public registration endpoint.
    for address in [first, second]:
        app.state.catalog.add_user(address, PASSPHRASE)
    with TestClient(app, base_url=BASE) as a, TestClient(app, base_url=BASE) as b:
        login(a, first)
        login(b, second)
        def new(client, name):
            pid = json_ok(put(client, P + '/projects', name=name))['project']['id']
            return pid, f'{P}/projects/{pid}/mail'
        pid, url = new(a, 'Mail Alpha')
        _, other = new(b, 'Mail Beta')
        yield tmp_path, a, b, pid, url, other


def provision(data, a, pid, url):
    row = json_ok(put(a, url + '/domains', domain=DOMAIN))['domain']
    assert not put(a, url + '/mailboxes', address=BOX).is_success
    token = row['txt_value']
    cmd = ['--data', data, 'verify-test-mail-domain', pid, DOMAIN]
    assert command('growthsent_workspace.main', *cmd, 'wrong-local-fixture', check=False).returncode != 0
    command('growthsent_workspace.main', *cmd, token)
    json_ok(put(a, url + '/mailboxes', address=BOX))
    json_ok(put(a, url + '/aliases', address=ALIAS, target=BOX))


def send_fields(**changes):
    payload = dict(from_address=ALIAS, to=[BOX], subject='Re: Local invoice', body='Confirmed locally.',
                   idempotency_key='qa-one-submission-02', attachments=[])
    payload.update(changes)
    return payload


def get_messages(client, url, folder='inbox', **filters):
    return json_ok(client.get(url + '/messages', params={'folder': folder, **filters}))['messages']


def smtp_session(port):
    # local_hostname is supplied so the client does not need reverse DNS.
    return smtplib.SMTP('127.0.0.1', port, timeout=10, local_hostname='client.example.test')


def test_smtp_inbound_alias_read_search_and_scope(users):
    data, founder, other, pid, url, other_url = users
    provision(data, founder, pid, url)
    mail = EmailMessage(policy=policy.SMTP)
    mail['From'], mail['To'] = SENDER, 'different-display-address@example.invalid'
    mail['Message-ID'], mail['Subject'] = '<first@example.invalid>', 'Invoice note for QA'
    mail.set_content('<p>Receipt confirmed</p><style>unused-style</style>', subtype='html')
    part = b'synthetic invoice fixture\n'
    mail.add_attachment(part, maintype='text', subtype='plain', filename='receipt.txt')
    with receiver(data) as port, smtp_session(port) as smtp:
        smtp.ehlo()
        # Unknown destination is not accepted as a local relay target.
        assert smtp.mail(SENDER)[0] == 250
        assert smtp.rcpt('missing@' + DOMAIN)[0] == 550
        smtp.rset()
        for _ in range(2):
            assert smtp.sendmail(SENDER, [ALIAS], mail.as_bytes()) == {}
    rows = get_messages(founder, url, q='Invoice')
    assert len(rows) == 1, 'SMTP replay created more than one delivery'
    mid = rows[0]['id']
    path = f'{url}/messages/{mid}'
    msg = json_ok(founder.get(path))['message']
    assert 'Receipt confirmed' in msg['text']
    assert '<p>' not in msg['text'] and 'unused-style' not in msg['text']
    assert msg['subject'] == 'Invoice note for QA'
    attachment = founder.get(path + '/attachments/0')
    assert attachment.content == part
    assert attachment.headers['content-disposition'].lower().startswith('attachment;')
    assert attachment.headers['content-type'].startswith('application/octet-stream')
    raw = founder.get(path + '/raw')
    assert raw.headers['content-disposition'].startswith('attachment;')
    assert BytesParser(policy=policy.default).parsebytes(raw.content)['Message-ID'] == '<first@example.invalid>'
    assert get_messages(other, other_url) == []
    for suffix in ['', '/raw', '/attachments/0']:
        assert other.get(path + suffix).status_code == 404
        assert other.get(f'{other_url}/messages/{mid}' + suffix).status_code == 404
    filed = json_ok(put(founder, path + '/ticket', space='billing'))
    assert filed['created'] and filed['thread']['space'] == 'billing'
    same = json_ok(put(founder, path + '/ticket', space='billing'))
    assert not same['created'] and same['thread']['id'] == filed['thread']['id']
    support_path = f"{P}/projects/{pid}/threads/{filed['thread']['id']}"
    assert 'Receipt confirmed' in json_ok(founder.get(support_path))['messages'][0]['body']
    assert other.get(support_path).status_code == 404
    ticket = filed['thread']
    assert ticket['source_kind'] == 'email'
    assert ticket['messages'][0]['kind'] == 'imported_email'
    assert ticket['email_source'] == {
        'message_id': mid, 'sender_verification': 'unverified', 'attachments_copied': False,
        'body_truncated': False, 'original_text_chars': len(msg['text']), 'copied_text_chars': len(msg['text']),
    }
    assert 'receipt.txt' not in str(ticket) and 'token_hash' not in ticket and 'access_token' not in ticket
    assert put(founder, path + '/ticket', space='bugs').status_code == 409
    assert put(founder, support_path + '/replies', body='This is not a reply channel.').status_code == 409
    assert put(other, support_path + '/notes', body='Unrelated founder').status_code == 404
    detail = json_ok(put(founder, support_path + '/notes', body='Team-only follow up.'))
    assert [(m['kind'], m['author']) for m in detail['messages']] == [('imported_email','visitor'),('internal_note','owner')]
    assert detail['messages'][-1]['body'] == 'Team-only follow up.'
    assert json_ok(founder.get(url + '/outbox'))['deliveries'] == [] and get_messages(founder,url,'sent') == []
    with TestClient(founder.app, base_url=BASE) as visitor:
        widget = json_ok(visitor.post(f'/p/{pid}/api/requests', json={
            'space':'bugs','name':'Widget user','subject':'Widget issue','body':'Separate conversation.'}))
        wid = widget['thread']['id']
        headers = {'Authorization': 'Bearer ' + widget['access_token']}
        assert visitor.get(f"/p/{pid}/api/requests/{ticket['id']}", headers=headers).status_code == 404
        assert visitor.post(f"/p/{pid}/api/requests/{ticket['id']}/replies", json={'body':'No visitor channel'},headers=headers).status_code == 404
        wpath = f'{P}/projects/{pid}/threads/{wid}'
        assert put(founder, wpath + '/notes', body='Not a widget note.').status_code == 409
        replied = json_ok(put(founder, wpath + '/replies', body='Real in-widget reply.'))
        assert replied['source_kind'] == 'widget' and 'email_source' not in replied
        assert json_ok(visitor.get(f'/p/{pid}/api/requests/{wid}', headers=headers))['messages'][-1]['body'] == 'Real in-widget reply.'
        rows = json_ok(founder.get(f'{P}/projects/{pid}/threads'))['threads']
        assert {r['id']:r['source_kind'] for r in rows} == {wid:'widget', ticket['id']:'email'}
    flags = json_ok(founder.patch(path, headers=ORIGIN, json={'folder':'archive','is_read':True,'starred':True}))['message']
    assert flags['folder'] == 'archive' and flags['is_read'] and flags['starred']
    assert not get_messages(founder, url)
    # Re-open a new application; tenant cookie still corresponds to the same user's session.
    with TestClient(create_app(data_dir=data), base_url=BASE) as reopened:
        assert reopened.get(path).status_code == 401
        login(reopened, 'acme@example.invalid')
        assert [r['id'] for r in get_messages(reopened, url, folder='archive')] == [mid]
        json_ok(reopened.patch(path, headers=ORIGIN, json={'folder':'trash'}))
        json_ok(put(reopened, path + '/purge', confirm=True))
        assert reopened.get(path).status_code == 404
        surviving = json_ok(reopened.get(support_path))
        assert surviving['email_source']['message_id'] == mid
        assert surviving['messages'][-1]['kind'] == 'internal_note'
        assert len(json_ok(put(reopened,support_path+'/notes',body='Original mail was purged.'))['messages']) == 3
        assert json_ok(reopened.get(url + '/outbox'))['deliveries'] == []


def test_draft_queue_worker_and_inbox_roundtrip(users):
    data, founder, other, pid, url, other_url = users
    provision(data, founder, pid, url)
    draft = json_ok(put(founder, url + '/drafts', mailbox=BOX, to=[ALIAS], body='first draft'))['message']
    draft_url = url + '/drafts/' + draft['id']
    json_ok(founder.put(draft_url, headers=ORIGIN, json={'mailbox':BOX, 'to':[BOX], 'body':'updated draft'}))
    assert 'updated draft' == json_ok(founder.get(url + '/messages/' + draft['id']))['message']['text']
    payload = send_fields(attachments=[{'filename':'sample.txt','content_type':'text/plain',
                           'data_base64':base64.b64encode(b'small payload').decode('ascii')}])
    first = json_ok(put(founder, url + '/send', **payload))['delivery']
    assert first['status'] == 'queued'
    assert json_ok(put(founder, url + '/send', **payload))['delivery']['id'] == first['id']
    assert put(founder, url + '/send', **dict(payload,subject='Different content')).status_code == 409
    status_url = url + '/outbox/' + first['id']
    assert other.get(status_url).status_code == 404
    assert other.get(other_url + '/outbox/' + first['id']).status_code == 404
    with receiver(data) as port:
        # Separate process: does not rely on the server or client's memory.
        cmd = ['--data-dir', data, '--smtp-port', port, '--limit', '3']
        command('growthsent_workspace.mail_outbound', *cmd)
        command('growthsent_workspace.mail_outbound', *cmd)
    delivery = json_ok(founder.get(status_url))['delivery']
    assert delivery['status'] == 'sent', delivery
    inbox, sent = get_messages(founder,url),get_messages(founder,url,'sent')
    assert len(inbox) == len(sent) == 1
    raw = founder.get(f"{url}/messages/{inbox[0]['id']}/raw")
    message = BytesParser(policy=policy.default).parsebytes(raw.content)
    assert message['Subject'] == payload['subject'] and message['From'] == ALIAS
    assert message['To'] == BOX and 'Bcc' not in message
    assert list(message.iter_attachments())[0].get_payload(decode=True) == b'small payload'
    # Reply is linked by RFC message ID, not by matching its Subject.
    reply = send_fields(to=[SENDER], bcc=['private@example.invalid'], subject='Different reply subject',
                        idempotency_key='qa-two-submissions-03', reply_to_id=inbox[0]['id'])
    job = json_ok(put(founder, url+'/send', **reply))['delivery']
    command('growthsent_workspace.mail_outbound', '--data-dir', data)
    captured = BytesParser(policy=policy.default).parsebytes((data/'mail-spool'/f"{job['id']}.eml").read_bytes())
    assert captured['In-Reply-To'] == message['Message-ID'] and captured['Bcc'] is None
    assert json_ok(founder.get(f"{url}/outbox/{job['id']}"))['delivery']['status'] == 'sent'
    thread_items = json_ok(founder.get(f"{url}/threads/{inbox[0]['thread_id']}"))['messages']
    assert len(thread_items) == 3 and len({item['thread_id'] for item in thread_items}) == 1
    draft_job = json_ok(put(founder,draft_url+'/send', idempotency_key='draft-qa-submission-04'))['delivery']
    assert draft_job['status'] == 'queued'
    for _ in range(2):
        cancelled = json_ok(put(founder,f"{url}/outbox/{draft_job['id']}/cancel"))['delivery']
        assert cancelled['status'] == 'cancelled'
    command('growthsent_workspace.mail_outbound', '--data-dir', data)
    assert not (data/'mail-spool'/f"{draft_job['id']}.eml").exists()
    assert {job['status'] for job in json_ok(founder.get(url+'/outbox'))['deliveries']} == {'sent','cancelled'}
    draft_item = f"{url}/messages/{draft['id']}"
    assert put(founder,draft_item+'/purge',confirm=True).status_code == 422
    for _ in range(2):
        trashed = json_ok(founder.request('DELETE',draft_item,headers=ORIGIN,json={}))['message']
        assert trashed['folder'] == 'trash'
    assert not put(founder,draft_item+'/purge', confirm=False).is_success
    assert json_ok(put(founder,draft_item+'/purge', confirm=True))['result']['deleted']
    assert founder.get(draft_item).status_code == 404
    assert not get_messages(other, other_url)


def test_validation_precedes_queue_and_tenants_cannot_send_as_each_other(users):
    data, a, b, pid, url, other_url = users
    provision(data, a, pid, url)
    # Exercise regular input validation, not payload execution.
    for invalid in (dict(subject='two\nlines'),dict(to=['not an address']),dict(to=[]),
                    dict(attachments=[{'filename':'empty','data_base64':'*not-base64*'}]),
                    dict(body='x' * 256_001)):
        response = put(a,url+'/send',**send_fields(**invalid))
        assert 400 <= response.status_code < 500, (invalid.keys(),response.text)
    assert 400 <= put(b,other_url+'/send',**send_fields()).status_code < 500
    assert a.post(url+'/send',json=send_fields(),headers={'Origin':'https://unrelated.example.invalid'}).status_code == 403
    assert not get_messages(a,url,'sent')
    assert not get_messages(b,other_url,'sent')


def test_two_company_local_delivery_over_actual_http_and_smtp(users):
    """Two project domains; distinct founder sessions on a real local HTTP port."""
    import socket
    import time
    import httpx
    data, acme, beta, pid, url, beta_url = users
    provision(data, acme, pid, url)
    beta_domain, recipient = 'beta.example.test', 'research@beta.example.test'
    bid = beta_url.split('/')[-2]
    domain = json_ok(put(beta,beta_url+'/domains',domain=beta_domain))['domain']
    command('growthsent_workspace.main','--data',data,'verify-test-mail-domain',bid,beta_domain,domain['txt_value'])
    json_ok(put(beta,beta_url+'/mailboxes',address=recipient))
    with socket.socket() as reserve:
        reserve.bind(('127.0.0.1',0))
        http_port = reserve.getsockname()[1]
    base = f'http://127.0.0.1:{http_port}'
    proc = subprocess.Popen([sys.executable,'-m','growthsent_workspace.main','--data',str(data),'serve','--port',str(http_port)],
                            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with httpx.Client(base_url=base, trust_env=False, headers={'Origin':base}) as a, \
                httpx.Client(base_url=base, trust_env=False, headers={'Origin':base}) as b:
            deadline = time.monotonic()+30
            while time.monotonic() < deadline:
                assert proc.poll() is None, 'Workspace server stopped'
                try:
                    if a.get('/healthz',timeout=1).is_success: break
                except httpx.RequestError: pass
                time.sleep(.1)
            else: pytest.fail('Local workspace did not become ready')
            for client, email in [(a,'acme@example.invalid'), (b,'other@example.invalid')]:
                json_ok(client.post(P+'/login',json={'email':email,'password':PASSPHRASE}))
            qid=json_ok(a.post(url+'/send',json=send_fields(to=[recipient],subject='Cross-project demo',
                        idempotency_key='qa-two-company-01')))['delivery']['id']
            with receiver(data) as port:
                command('growthsent_workspace.mail_outbound','--data-dir',data,'--smtp-port',port)
            status=json_ok(a.get(f'{url}/outbox/{qid}'))['delivery']
            assert status['status']=='sent',status
            receipt = get_messages(b,beta_url,mailbox=recipient)
            assert [r['subject'] for r in receipt] == ['Cross-project demo']
            read = f"{beta_url}/messages/{receipt[0]['id']}"
            assert 'Confirmed locally.' in json_ok(b.get(read))['message']['text']
            assert a.get(read).status_code == 404
            assert not get_messages(a,url)
            assert b.get(f'{url}/outbox/{qid}').status_code == 404
            assert len(get_messages(a,url,'sent')) == 1
    finally:
        proc.terminate()
        try: proc.wait(10)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()

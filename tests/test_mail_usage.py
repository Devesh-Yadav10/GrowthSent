"""Persisted storage accounting and tenant isolation through the workspace API."""
from email.message import EmailMessage
from growthsent_workspace.mail_inbound import ingest
from test_mail_integration import users, provision, send_fields, put, json_ok, DOMAIN, BOX, SENDER

def test_usage_is_not_mock_data_and_is_private(users):
    data, founder, other, pid, url, other_url = users
    provision(data, founder, pid, url)
    read = lambda: json_ok(founder.get(url + '/storage'))
    empty = read()
    assert empty["scope"] == "project"
    assert empty["used_bytes"] == 0 and empty["queued_bytes"] == 0
    assert empty["limit_bytes"] == 512 * 1024 * 1024
    assert other.get(url + '/storage').status_code == 404
    msg = EmailMessage()
    msg['From'], msg['To'], msg['Subject'] = SENDER, BOX, 'Storage check'
    msg.set_content('A real local synthetic mail')
    ingest(founder.app.state.mail_store, rcpt_to=[BOX], envelope_from=SENDER,
           raw=msg.as_bytes(), delivery_id='usage-1')
    populated = read()
    assert populated["used_bytes"] >= len(msg.as_bytes())
    assert json_ok(other.get(other_url + '/storage'))["used_bytes"] == 0
    json_ok(put(founder, url + '/send', **send_fields()))
    assert read()["queued_bytes"] > 0

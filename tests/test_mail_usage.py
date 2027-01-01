"""Persisted storage accounting and tenant isolation through the workspace API."""
from email.message import EmailMessage
from fastapi.testclient import TestClient
from growthsent_workspace.mail_inbound import ingest
from growthsent_workspace.storage import StorageUnavailable
from test_mail_integration import BASE, ORIGIN, users, provision, send_fields, put, json_ok, DOMAIN, BOX, SENDER

NATIVE_KEYS = ("inbox", "sent", "drafts", "archive", "spam", "trash")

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


def test_folder_counts_api_auth_isolation_and_errors(users):
    data, founder, other, pid, url, other_url = users
    provision(data, founder, pid, url)
    folders_url = url + '/folders'
    zero = {k: {"total": 0, "unread": 0} for k in NATIVE_KEYS}

    # Unauthenticated request is rejected with no-store.
    with TestClient(founder.app, base_url=BASE) as anon:
        r = anon.get(folders_url)
        assert r.status_code == 401
        assert "no-store" in {v.strip().lower() for v in r.headers.get("cache-control", "").split(",")}

    # Cross-project and invalid project requests are rejected.
    foreign = other.get(folders_url)
    assert foreign.status_code == 404
    assert "no-store" in {v.strip().lower() for v in foreign.headers.get("cache-control", "").split(",")}
    invalid = founder.get('/api/workspace/projects/nonexistent-project/mail/folders')
    assert invalid.status_code == 404
    assert "no-store" in {v.strip().lower() for v in invalid.headers.get("cache-control", "").split(",")}

    # Empty project returns exact deterministic native keys and no outbox.
    res = founder.get(folders_url)
    assert res.status_code == 200
    assert "no-store" in {v.strip().lower() for v in res.headers.get("cache-control", "").split(",")}
    assert res.json() == {"scope": "project", "folders": zero}
    assert tuple(res.json()["folders"].keys()) == NATIVE_KEYS

    # Populate inbound, spam, draft, sent, and queued outbox item.
    msg = EmailMessage()
    msg['From'], msg['To'], msg['Subject'] = SENDER, BOX, 'Count check'
    msg.set_content('Synthetic folder count message')
    inbound_id = ingest(founder.app.state.mail_store, rcpt_to=[BOX], envelope_from=SENDER,
                        raw=msg.as_bytes(), delivery_id='folder-cnt-1')['messages'][0]['id']
    founder.app.state.mail_store.deliver_inbound(
        rcpt_to=[BOX], envelope_from=SENDER, raw=b'Subject: spam\r\n\r\nbody',
        parsed={'subject': 'Spam', 'text': 'spam'}, delivery_key='folder-cnt-spam', spam=True)
    json_ok(put(founder, url + '/drafts', mailbox=BOX, subject='Draft', body='d'))
    founder.app.state.mail_store.save_sent(
        pid, BOX, BOX, [SENDER], b'sent', {'subject': 'Sent', 'text': 's'}, 'folder-cnt-sent')
    json_ok(put(founder, url + '/send', **send_fields(idempotency_key='folder-cnt-q1')))

    body = json_ok(founder.get(folders_url))
    assert "outbox" not in body["folders"]
    assert body["folders"] == {
        "inbox": {"total": 1, "unread": 1},
        "sent": {"total": 1, "unread": 0},
        "drafts": {"total": 1, "unread": 0},
        "archive": {"total": 0, "unread": 0},
        "spam": {"total": 1, "unread": 1},
        "trash": {"total": 0, "unread": 0},
    }
    assert json_ok(other.get(other_url + '/folders')) == {"scope": "project", "folders": zero}

    # Storage endpoint remains distinct and intact.
    storage = json_ok(founder.get(url + '/storage'))
    assert set(storage.keys()) == {"scope", "used_bytes", "limit_bytes", "queued_bytes", "queued_limit_bytes"}
    assert storage["queued_bytes"] > 0

    # Read, archive, trash, restore, and purge transitions.
    item_url = f"{url}/messages/{inbound_id}"
    json_ok(founder.patch(item_url, headers=ORIGIN, json={"is_read": True}))
    assert json_ok(founder.get(folders_url))["folders"]["inbox"] == {"total": 1, "unread": 0}
    json_ok(founder.patch(item_url, headers=ORIGIN, json={"folder": "archive"}))
    after_arch = json_ok(founder.get(folders_url))["folders"]
    assert after_arch["inbox"] == {"total": 0, "unread": 0}
    assert after_arch["archive"] == {"total": 1, "unread": 0}
    json_ok(founder.patch(item_url, headers=ORIGIN, json={"folder": "trash"}))
    after_trash = json_ok(founder.get(folders_url))["folders"]
    assert after_trash["archive"] == {"total": 0, "unread": 0}
    assert after_trash["trash"] == {"total": 1, "unread": 0}
    json_ok(founder.patch(item_url, headers=ORIGIN, json={"folder": "inbox"}))
    after_restore = json_ok(founder.get(folders_url))["folders"]
    assert after_restore["trash"] == {"total": 0, "unread": 0}
    assert after_restore["inbox"] == {"total": 1, "unread": 0}
    json_ok(founder.patch(item_url, headers=ORIGIN, json={"folder": "trash"}))
    json_ok(put(founder, item_url + '/purge', confirm=True))
    assert json_ok(founder.get(folders_url))["folders"]["trash"] == {"total": 0, "unread": 0}

    # Explicit 503 when mail_store is unavailable or raises StorageUnavailable.
    original_store = founder.app.state.mail_store
    try:
        founder.app.state.mail_store = None
        missing = founder.get(folders_url)
        assert missing.status_code == 503
        assert "no-store" in {v.strip().lower() for v in missing.headers.get("cache-control", "").split(",")}
        assert "folders" not in missing.json()

        class BrokenStore:
            def folder_counts(self, project_id):
                raise StorageUnavailable("secret-internal-path-do-not-leak")

        founder.app.state.mail_store = BrokenStore()
        broken = founder.get(folders_url)
        assert broken.status_code == 503
        assert "no-store" in {v.strip().lower() for v in broken.headers.get("cache-control", "").split(",")}
        assert "secret-internal-path-do-not-leak" not in broken.text
        assert "folders" not in broken.json()
    finally:
        founder.app.state.mail_store = original_store

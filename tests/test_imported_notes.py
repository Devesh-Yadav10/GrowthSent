"""Copy fidelity, legacy provenance and note access, with synthetic mail only."""
import sqlite3

from relaydesk.store import Store


def test_mail_snapshot_bound_and_missing_plaintext(tmp_path):
    store = Store(tmp_path / "support.sqlite3")
    for mid, original, expected in [('long', '界' * 8001, 8000), ('exact', 'm' * 8000, 8000), ('empty', '', 0)]:
        ticket, _ = store.create_mail_ticket(mid, subject='Mail', space='general', sender='test@example.test', body=original)
        source = ticket['email_source']
        assert source['original_text_chars'] == len(original) and source['copied_text_chars'] == expected
        assert source['body_truncated'] is (expected < len(original))
        assert ticket['messages'][0]['body'] == (original[:expected] or '(No plain-text body; see the original mail.)')
        assert source['message_id'] == mid and source['attachments_copied'] is False


def test_legacy_import_without_filing_statistics_is_not_a_widget(tmp_path):
    path = tmp_path / 'support.sqlite3'
    store = Store(path)
    old, _ = store.create_mail_ticket('old-mail', subject='Historical import', space='billing', sender='old@example.test', body='body')
    tid = old['id']
    # Historical files have the source link but no per-copy measurements.
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM mail_ticket_copy WHERE thread_id=?", (tid,))
        db.execute("INSERT INTO messages VALUES('legacy-founder-message',?,'owner','Previously shown as a reply','old')", (tid,))
        digest = db.execute('SELECT token_hash FROM threads WHERE id=?', (tid,)).fetchone()[0]
    assert store.get_thread(tid, digest) is None
    assert store.add_message(tid, 'visitor', 'No public reply channel', digest) is None
    historical = store.get_thread(tid)
    assert historical['source_kind'] == 'email'
    assert historical['email_source'] == dict(message_id='old-mail', sender_verification='unverified', attachments_copied=False,
                                               original_text_chars=None, copied_text_chars=None, body_truncated=None)
    assert [m['kind'] for m in historical['messages']] == ['imported_email', 'internal_note']

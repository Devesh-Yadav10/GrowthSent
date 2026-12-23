"""Defensive behavior tests; harmless synthetic text, no external transport."""
from email import policy
from email.message import EmailMessage

import pytest
from growthsent_workspace import mail_content_policy as cp
from growthsent_workspace.mail_inbound import _parse, MAX_HEADER_LINES, MAX_DEPTH, MailTooLarge
from test_mail_integration import (users, provision, receiver, smtp_session, BOX, SENDER,
                                   get_messages, json_ok, ORIGIN, send_fields, put)


def test_depth_and_header_limits():
    assert _parse(b"Subject: Boundary test\r\n\r\nhello")["text"] == "hello"
    headers = b"X-Note: example\r\n" * (MAX_HEADER_LINES + 1)
    with pytest.raises(MailTooLarge):
        _parse(headers + b"\r\nhello")
    # Attached-message subtrees count even when the display extractor skips them.
    msg = EmailMessage()
    msg.set_content("Nested fixture")
    for _ in range(MAX_DEPTH + 1):
        parent = EmailMessage()
        parent.set_type("message/rfc822")
        parent.set_payload([msg])
        msg = parent
    with pytest.raises(MailTooLarge):
        _parse(msg.as_bytes())


def test_filename_decision_survives_canonicalization():
    for name in ("notes.docm.txt", "report.ｅｘｅ", "name\u202ereport.txt", "a"*180 + ".zip"):
        assert cp.blocked(name, "text/plain")
        assert cp.blocked(cp.stored_name(name, "text/plain"), "text/plain")
    assert not cp.blocked("grant-proposal.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert cp.blocked("notes.txt", "application/zip")
    assert cp.stored_name("../grant notes.txt", "text/plain") == "grant notes.txt"


def test_policy_receipt_preview_download_and_project_isolation(users):
    data, owner, other, pid, url, other_url = users
    provision(data, owner, pid, url)
    msg = EmailMessage(policy=policy.SMTP)
    msg["Subject"] = "Attachment handling fixture"
    msg.set_content("<head>Hidden text</head><p>Grant notes</p>", subtype="html")
    for name, mime, payload in [
        ("notes.txt", "text/plain", b"notes: <A> & B"),
        ("restricted.docm", "application/octet-stream", b"ordinary harmless example"),
        ("unknown.bin", "application/octet-stream", b"just text"),
        ("large.txt", "text/plain", b"a"*(cp.PREVIEW_BYTES+1)),
        ("bad-label.txt", "text/plain", b"\x00")]:
        main, sub = mime.split("/")
        msg.add_attachment(payload, maintype=main, subtype=sub, filename=name)
    with receiver(data) as port, smtp_session(port) as smtp:
        assert smtp.sendmail(SENDER, [BOX], msg.as_bytes()) == {}
    assert not get_messages(owner, url, folder="inbox")
    row, = get_messages(owner, url, folder="spam")
    path = f"{url}/messages/{row['id']}"
    detail = json_ok(owner.get(path))["message"]
    assert detail["text"] == "Grant notes" and not detail["raw_download_allowed"]
    parts = detail["attachments"]
    assert parts[0]["safety"] == "not_scanned" and parts[0]["preview_available"]
    assert parts[1]["safety"] == "blocked_by_policy" and not parts[1]["download_allowed"]
    assert parts[2]["download_allowed"] and not parts[2]["preview_available"]
    assert not parts[3]["preview_available"]
    preview = owner.get(path + "/attachments/0/preview")
    assert preview.json() == {"format":"text", "text":"notes: <A> & B"}
    assert preview.headers["content-type"].startswith("application/json")
    assert "no-store" in [v.strip() for v in preview.headers["cache-control"].split(",")]
    assert owner.get(path + "/attachments/1/preview").status_code == 403
    assert owner.get(path + "/attachments/2/preview").status_code == 415
    assert owner.get(path + "/attachments/3/preview").status_code == 413
    assert owner.get(path + "/attachments/4/preview").status_code == 415
    assert other.get(path + "/attachments/0/preview").status_code == 404
    assert other.get(f"{other_url}/messages/{row['id']}/attachments/0/preview").status_code == 404
    # Moving mail out of Spam does not enable a blocked attachment or its original.
    assert owner.patch(path, headers=ORIGIN, json={"folder":"inbox"}).is_success
    assert owner.get(path + "/raw").status_code == 403
    assert owner.get(path + "/attachments/1").status_code == 403
    assert owner.get(path + "/attachments/0").content == b"notes: <A> & B"
    attachment = {"filename":"restricted.docm", "content_type":"application/octet-stream", "data_base64":"aGk="}
    assert put(owner, url+"/drafts", mailbox=BOX, attachments=[attachment]).status_code == 422
    assert put(owner, url+"/send", **send_fields(attachments=[attachment])).status_code == 422


def test_reply_to_is_a_bounded_mailbox_suggestion_not_a_display_name():
    def parse(header):
        return _parse(("From: grants@example.test\r\n" + header + "\r\nSubject: Update\r\n\r\nbody").encode())["reply_to"]
    assert parse('Reply-To: Team <support@grants.test>, second@grants.test') == "support@grants.test"
    assert parse('Reply-To: not-an-address, Team <one@grants.test>') == "one@grants.test"
    assert parse('Reply-To: missing-domain') == ""
    assert _parse(b"From: grant@example.test\r\n\r\nbody")["reply_to"] == ""

"""Local test-domain accounts only; no external network calls."""
from concurrent.futures import ThreadPoolExecutor
from email import policy
from email.parser import BytesParser
import json
import subprocess
import sys

import pytest

from growthsent_workspace import mail_outbound as out
from growthsent_workspace.mail_store import MailStore


@pytest.fixture
def store(tmp_path):
    from growthsent_workspace.storage import initialize
    initialize(tmp_path)
    s = MailStore(tmp_path)
    d = s.create_domain("p", "team.test")
    s.verify_domain("p", "team.test", d["txt_value"])
    s.create_mailbox("p", "kim@team.test")
    s.create_alias("p", "hello@team.test", "kim@team.test")
    return s


def job(s, key="button-1", **kw):
    opts = dict(from_address="hello@team.test", to=["Bob@dest.test"], subject="Démo",body="Café",
                idempotency_key=key)
    opts.update(kw)
    return out.submit(s,"p",**opts)


def test_mime_spool_headers_folder_and_privacy(store):
    args = dict(cc=["Copy@dest.test"],bcc=["hidden@dest.test"],attachments=[
        {"filename":"résumé.pdf", "content_type":"application/pdf","data":b"example-pdf"}])
    first = job(store, **args)
    assert first["status"] == "queued" and first["sent_item"] is None
    assert job(store, **args) == first
    with pytest.raises(out.ConflictError): job(store, body="edited")
    assert out.list_status(store,"other") == []
    with pytest.raises(KeyError): out.get_status(store,"other",first["id"])
    s = out.drain_one(MailStore(store.path.parent))
    assert s["status"] == "sent" and s["attempts"] == 1 and s["transport"] == "spool"
    assert out.drain_one(store) is None and job(store, **args) == s
    raw = (store.path.parent / "mail-spool" / (first["id"]+".eml")).read_bytes()
    assert raw == store.get_raw("p",s["sent_item"])
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    assert msg["Bcc"] is None and b"hidden@dest.test" not in raw and msg["Subject"] == "Démo"
    assert next(msg.iter_attachments()).get_filename() == "résumé.pdf"
    sent = store.get_message("p",s["sent_item"])
    assert sent["bcc"] == args["bcc"] and sent["mailbox"]=="kim@team.test" and sent["folder"]=="sent"
    assert store.get_attachment("p",s["sent_item"],0)["data"]==b"example-pdf"
    # No recipient, attachment data, or body in the CLI's output.
    result = subprocess.run([sys.executable,"-m","growthsent_workspace.mail_outbound",
                             "--data-dir",str(store.path.parent)],capture_output=True,check=True,text=True)
    assert json.loads(result.stdout)["count"] == 0


def test_reply_threads(store):
    a=job(store); a=out.drain_one(store)
    b=job(store,key="reply",reply_to_id=a["sent_item"]); b=out.drain_one(store)
    aa=store.get_message("p",a["sent_item"]); bb=store.get_message("p",b["sent_item"])
    assert bb["in_reply_to"]==a["message_id"] and a["message_id"] in bb["references"]
    assert aa["thread_id"]==bb["thread_id"]


def test_bounds_and_auth(store):
    with pytest.raises(PermissionError): job(store, from_address="someone@dest.test")
    with pytest.raises(PermissionError): out.submit(store,"other",from_address="kim@team.test",to=[],body="",subject="",idempotency_key="x")
    for kw in [dict(subject="x\ny"),dict(to=["x@y"]),dict(to="alice@dest.test"),dict(to=[]),
               dict(to=["a@b.test"]*51),dict(attachments=[{"filename":"../private","data":b"x"}]),
               dict(body="x"*256001),dict(attachments=[{"filename":"x","data":bytes(1000001)}])]:
        with pytest.raises(ValueError): job(store, **kw)
    with pytest.raises(KeyError): job(store, reply_to_id="not_there")


class Transient:
    name = "test"
    def deliver(self, row, envelope): raise out.RetryLater()


class Rejected:
    name = "test"
    def deliver(self, row, envelope): raise out.Rejected()


class Ambiguous:
    name = "test"
    def deliver(self, row, envelope): raise out.Uncertain()


def advance(s, qid):
    with out._db(s) as db:
        db.execute("UPDATE gs_mail_outbox SET available=0 WHERE id=?", (qid,))


def test_retry_max_attempts_transport_pin(store):
    j=job(store)
    for i in range(out.MAX_ATTEMPTS):
        r=out.drain_one(store,Transient())
        assert r["attempts"]==i+1
        assert r["status"] == ("failed" if i+1==out.MAX_ATTEMPTS else "retry")
        advance(store,j["id"])
        assert out.drain_one(store) is None
    assert out.drain_one(store,Transient()) is None
    assert store.list_messages("p",folder="sent")==[]


def test_refused_uncertain_and_revoked(store):
    job(store)
    assert out.drain_one(store,Rejected())["status"]=="failed"
    job(store,key="next")
    assert out.drain_one(store,Ambiguous())["status"]=="uncertain"
    assert out.drain_one(store,Ambiguous()) is None
    job(store,key="revoked")
    store.disable_alias("p","hello@team.test")
    assert out.drain_one(store)["status"] == "failed"
    assert not (store.path.parent / "mail-spool").exists()


def test_mirror_retry_never_resends(store,monkeypatch):
    class Count:
        name = "test"
        def __init__(self): self.n = 0
        def deliver(self,row,envelope): self.n += 1
    t=Count(); real=store.save_sent; j=job(store)
    def interrupted(*a,**kw):
        real(*a,**kw)  # Commit happened, worker didn't get acknowledgement.
        raise OSError("unavailable")
    monkeypatch.setattr(store,"save_sent",interrupted)
    assert out.drain_one(store,t)["status"]=="accepted" and t.n==1
    monkeypatch.setattr(store,"save_sent",real)
    advance(store,j["id"])
    assert out.drain_one(store,t)["status"]=="sent" and t.n==1
    assert len(store.list_messages("p",folder="sent"))==1


def test_limits_claims_cancel_and_race(store, monkeypatch):
    monkeypatch.setattr(out,"MAX_DAILY_ENVELOPES",2)
    j=job(store,to=["a@dest.test","b@dest.test"])
    with pytest.raises(out.QuotaError): job(store,key="2")
    assert out.cancel(store,"p",j["id"])["status"]=="cancelled"
    assert out.cancel(store,"p",j["id"])["status"]=="cancelled"
    assert out.drain_one(store) is None
    with pytest.raises(KeyError): out.cancel(store,"other",j["id"])
    monkeypatch.setattr(out,"MAX_DAILY_ENVELOPES",10)
    with ThreadPoolExecutor(max_workers=4) as ex:
        ids=list(ex.map(lambda _: job(store,key="concurrent")["id"],range(4)))
    assert len(set(ids))==1
    with ThreadPoolExecutor(max_workers=4) as ex:
        results=list(ex.map(lambda _:out.drain_one(store),range(4)))
    assert len([r for r in results if r])==1
    with pytest.raises(out.ConflictError): out.cancel(store,"p",ids[0])


def test_stale_lease_never_blind_resend(store):
    j=job(store)
    assert out._claim(store,0x7fff_ffff,"spool")["id"]==j["id"]
    with out._db(store) as db: db.execute("UPDATE gs_mail_outbox SET lease_end=0")
    assert out.drain_one(store) is None
    assert out.get_status(store,"p",j["id"])["status"]=="uncertain"


def test_loopback_only_and_reserved_destinations(store):
    with pytest.raises(ValueError): out.LoopbackSMTP(25)
    job(store,to=["recipient@example.org"])
    assert out.drain_one(store,out.LoopbackSMTP(1025))["status"]=="failed"

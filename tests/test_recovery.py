"""Isolated local rehearsal through the operator CLI, HTTP owner boundary and worker."""
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from growthsent_workspace.catalog import Catalog
from growthsent_workspace.main import create_app
from growthsent_workspace.mail_store import MailStore
from growthsent_workspace import mail_outbound
from growthsent_workspace.storage import initialize, StorageUnavailable
from test_connected import BASE, P, PASSWORD, sign_in, project, request

def run(command,*args,ok=True):
    proc=subprocess.run([sys.executable,"-m",command,*map(str,args)],capture_output=True,text=True,timeout=25)
    if ok: assert proc.returncode==0,proc.stderr
    else: assert proc.returncode!=0,proc.stdout
    return proc

def cli(*args,ok=True):
    return run("growthsent_workspace.recovery",*args,ok=ok)

def seed(root):
    cli("init",root)
    app=create_app(data_dir=root)
    a_name,b_name="alpha@example.test","beta@example.test"
    for name in (a_name,b_name): app.state.catalog.add_user(name,PASSWORD)
    with TestClient(app,base_url=BASE) as a, TestClient(app,base_url=BASE) as b:
        sign_in(a,a_name); sign_in(b,b_name)
        alpha=project(a,"A"); beta=project(b,"B"); also=project(a,"A2")
        tid,guest=request(a,alpha)
        store=app.state.mail_store
        domain=store.create_domain(alpha,"alpha.example.test")
        box="desk@alpha.example.test"
        store.verify_domain(alpha,domain["domain"],domain["txt_value"])
        store.create_mailbox(alpha,box)
        msg=store.save_draft(alpha,box,{"subject":"Private synthetic draft","text":"Owned by Alpha"})
        captured=mail_outbound.submit(store,alpha,from_address=box,to=["sink@example.test"],
            subject="Synthetic local evidence",body="Local spool only",idempotency_key="capture-first")
        assert mail_outbound.drain_one(store)["status"]=="sent"
        queue=mail_outbound.submit(store,alpha,from_address=box,to=["local@example.test"],
            subject="Local only",body="Never dispatched in this rehearsal",idempotency_key="recovery-demo")
        session=dict(a.cookies)
    return (alpha,beta,also,tid,msg["id"],queue["id"],session,guest)

@pytest.mark.parametrize("name",["catalog.sqlite3","mail.sqlite3","project"])
def test_missing_databases_return_unready_and_do_not_reappear(tmp_path,name):
    data=tmp_path/"live"; initialize(data); app=create_app(data_dir=data)
    owner=app.state.catalog.add_user("u@example.test",PASSWORD)
    pr=app.state.catalog.create_project(owner["id"],"alpha","https://example.test")["id"]
    live=(data/"projects"/(pr+".sqlite3")) if name=="project" else (data/name)
    with TestClient(app,base_url=BASE) as c:
        sign_in(c,"u@example.test")
        assert c.get("/healthz").status_code==200
        # Synthetic simulated volume loss (move, not destructive).
        live.rename(tmp_path/"held.sqlite3")
        assert c.get("/healthz").status_code==503
        endpoint=f"{P}/projects/{pr}/"+("mail/domains" if name=="mail.sqlite3" else "threads")
        assert c.get(endpoint).status_code==503
        assert not live.exists()
    cli("backup",data,tmp_path/"bad-backup","--offline",ok=False)
    assert not live.exists() and not (tmp_path/"bad-backup").exists()

def test_wrong_project_files_fail_closed_and_no_blank_reprovision(tmp_path):
    data=tmp_path/"live"; initialize(data)
    cat=Catalog(data); u=cat.add_user("u@example.test",PASSWORD)
    p,q=[cat.create_project(u["id"],n,"https://example.test")["id"] for n in ("p","q")]
    cached=cat.thread_store(p)
    a,b=(data/"projects"/(i+".sqlite3") for i in (p,q))
    a.rename(tmp_path/"held"); b.rename(a); (tmp_path/"held").rename(b)
    with pytest.raises(StorageUnavailable): cached.list_threads()
    cli("check",data,ok=False)
    with pytest.raises(StorageUnavailable): initialize(data)
    with pytest.raises(StorageUnavailable): MailStore(tmp_path/"new")
    assert not (tmp_path/"new").exists()

def test_coordinated_backup_restore_dispatch_pause_and_tenant_isolation(tmp_path):
    src=tmp_path/"source"; snapshot=tmp_path/"backup"; target=tmp_path/"restored"
    alpha,beta,also,tid,mid,qid,session,guest=seed(src)
    with TestClient(create_app(data_dir=src),base_url=BASE):
        cli("backup",src,snapshot,"--offline",ok=False)
        assert not snapshot.exists()
    cli("backup",src,snapshot,"--offline"); cli("verify",snapshot)
    cli("restore",snapshot,target); cli("check",target)
    cli("restore",snapshot,target,ok=False) # cannot overwrite a live tree
    restored=create_app(data_dir=target)
    with TestClient(restored,base_url=BASE) as a,TestClient(restored,base_url=BASE) as b:
        a.cookies.update(session)
        assert a.get(P+"/me").status_code==401
        a.cookies.clear()
        assert a.get(f"/p/{alpha}/api/requests/{tid}",headers={"Authorization":"Bearer "+guest}).status_code==404
        sign_in(a,"alpha@example.test"); sign_in(b,"beta@example.test")
        paths=[f"threads/{tid}",f"mail/messages/{mid}",f"mail/outbox/{qid}"]
        for path in paths:
            assert a.get(f"{P}/projects/{alpha}/{path}").status_code==200
            assert b.get(f"{P}/projects/{alpha}/{path}").status_code==404
            assert b.get(f"{P}/projects/{beta}/{path}").status_code==404
            assert a.get(f"{P}/projects/{also}/{path}").status_code==404
    fail=run("growthsent_workspace.mail_outbound","--data-dir",target,ok=False)
    assert "paused after restore" in fail.stderr
    original_spool={p.name:p.read_bytes() for p in (src/"mail-spool").iterdir()}
    assert len(original_spool)==1
    assert {p.name:p.read_bytes() for p in (target/"mail-spool").iterdir()}==original_spool
    cli("enable-reviewed-dispatch",target,"--after-manual-reconciliation",ok=False)
    mail_outbound.cancel(restored.state.mail_store,alpha,qid)
    cli("enable-reviewed-dispatch",target,"--after-manual-reconciliation")
    run("growthsent_workspace.mail_outbound","--data-dir",target)
    assert {p.name:p.read_bytes() for p in (target/"mail-spool").iterdir()}==original_spool
    # Checksums catch a valid but altered DB.
    with closing(sqlite3.connect(snapshot/"catalog.sqlite3")) as db,db:
        db.execute("UPDATE projects SET name='Unexpected change' WHERE id=?",(alpha,))
    cli("verify",snapshot,ok=False); cli("restore",snapshot,tmp_path/"broken",ok=False)
    assert not (tmp_path/"broken").exists()

def test_legacy_migration_requires_complete_stores_and_leaves_legacy_untouched(tmp_path):
    from growthsent_workspace.storage import MARKER
    src=tmp_path/"old"; initialize(src)
    cat=Catalog(src); u=cat.add_user("owner@example.test",PASSWORD)
    pid=cat.create_project(u["id"],"One","https://example.test")["id"]
    # Deliberately reconstruct the pre-identity format for this synthetic fixture only.
    for p in src.rglob("*.sqlite3"):
        with closing(sqlite3.connect(p)) as db,db:
            db.execute("DROP TABLE gs_identity")
            if p.name=="mail.sqlite3": db.execute("DROP TABLE gs_dispatch")
    (src/MARKER).rename(tmp_path/"unmanaged-marker")
    target=tmp_path/"migrated"; cli("migrate-legacy",src,target,"--offline"); cli("check",target)
    assert Catalog(target).get_project(u["id"],pid)["name"]=="One"
    assert not (src/MARKER).exists()
    (src/"projects"/(pid+".sqlite3")).rename(tmp_path/"held")
    cli("migrate-legacy",src,tmp_path/"bad","--offline",ok=False)
    assert not (tmp_path/"bad").exists()

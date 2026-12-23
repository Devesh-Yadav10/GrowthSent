"""All DNS evidence is synthetic, all persistent stores are temporary. Never query live DNS."""
import time
import pytest
from test_mail_integration import users,put,json_ok
from growthsent_workspace.mail_dns import Answer, NativeDNS, public_host
from growthsent_workspace.mail_store import MailStore

class Zone:
    def __init__(self):
        self.records={}; self.calls=[]
    def read(self,name,kind,authoritative=False):
        self.calls.append((name,kind,authoritative))
        return self.records.get((name,kind),Answer("missing"))

def test_project_owner_dns_workflow(users):
    tmp,a,b,pid,base,bbase=users
    z=Zone(); a.app.state.mail_dns_factory=lambda:z
    name="founder.example.test"
    row=json_ok(put(a,base+"/domains",domain=name))["domain"]; token=row["txt_value"]
    path=base+"/domains/"+name+"/check"
    assert not put(b,path).is_success
    assert not put(a,path,observed_txt=token).is_success
    assert not put(a,path,dkim_selector=" ").is_success
    assert put(a,base+"/domains/nope.test/check").status_code==404
    assert z.calls==[]
    assert json_ok(put(a,path))["ownership"]=="not_found"
    proof=(row["txt_name"],"TXT")
    z.records[proof]=Answer("found",("wrong",token))
    z.records[(name,"MX")]=Answer("found",("10 mx.other.test.",))
    z.records[(name,"TXT")]=Answer("found",("v=spf1 -all",))
    z.records[("s1._domainkey."+name,"TXT")]=Answer("found",("v=DKIM1; p=public-test-value",))
    z.records[("_dmarc."+name,"TXT")]=Answer("found",("v=DMARC1; p=none",))
    done=json_ok(put(a,path,dkim_selector="s1"))
    assert done["ownership"]=="verified" and done["domain"]["verified_until"]>int(time.time())
    assert done["provider_routing_verified"] is False
    assert {v["status"] for v in done["dns"].values()}=={"published"}
    assert (proof[0],"TXT",True) in z.calls
    box="team@"+name
    json_ok(put(a,base+"/mailboxes",address=box))
    assert a.app.state.mail_store.resolve(box)
    z.records[proof]=Answer("unavailable")
    opaque=json_ok(put(a,path))
    assert opaque["ownership"]=="unavailable" and opaque["domain"]["verified"]
    z.records[proof]=Answer("found",("not-ours",))
    revoked=json_ok(put(a,path))
    assert revoked["ownership"]=="mismatch" and not revoked["domain"]["verified"]
    assert revoked["domain"]["txt_value"]!=token and not a.app.state.mail_store.resolve(box)
    with pytest.raises(ValueError): a.app.state.mail_store.observe_domain(pid,name,token,True)

def test_expiry_alias_targets_and_conflicts(users,monkeypatch):
    _,a,b,pid,base,bbase=users
    z=Zone(); a.app.state.mail_dns_factory=lambda:z
    name="project.example.test"; other="other.example.test"
    r1=json_ok(put(a,base+"/domains",domain=name))["domain"]
    rival=json_ok(put(b,bbase+"/domains",domain=name))["domain"]
    r2=json_ok(put(a,base+"/domains",domain=other))["domain"]
    for r in (r1,r2):
        z.records[(r["txt_name"],"TXT")]=Answer("found",(r["txt_value"],))
        json_ok(put(a,base+"/domains/"+r["domain"]+"/check"))
    store=a.app.state.mail_store
    box="reply@"+name; alias="team@"+other
    json_ok(put(a,base+"/mailboxes",address=box))
    json_ok(put(a,base+"/aliases",address=alias,target=box))
    z.records[(rival["txt_name"],"TXT")]=Answer("found",(rival["txt_value"],))
    assert not put(b,bbase+"/domains/"+name+"/check").is_success
    # Expiry of target blocks alias resolution without touching stored old mail.
    with store._db(True) as db:
        db.execute("UPDATE mail_dns_leases SET verified_until=? WHERE project_id=? AND domain=?",(int(time.time())-1,pid,name))
    assert not store.resolve(alias) and not store.resolve(box)
    assert not next(r for r in store.list_domains(pid) if r["domain"]==name)["verified"]
    assert not put(a,base+"/mailboxes",address="new@"+name).is_success

def test_diagnostics_do_not_infer_operational_routing(users):
    _,a,_,pid,base,_=users
    z=Zone(); a.app.state.mail_dns_factory=lambda:z
    d="diag.example.test"
    json_ok(put(a,base+"/domains",domain=d))
    z.records[(d,"MX")]=Answer("found",("0 .",))
    z.records[(d,"TXT")]=Answer("found",("v=spf1 -all","v=spf1 ~all"))
    z.records[("_dmarc."+d,"TXT")]=Answer("found",("v=DMARC1; p=broken",))
    x=json_ok(put(a,base+"/domains/"+d+"/check"))
    assert x["dns"]=={k:{"status":v} for k,v in {"mx":"null_mx","spf":"multiple","dmarc":"invalid","dkim":"selector_required"}.items()}
    assert not x["domain"]["verified"] and not x["provider_routing_verified"]

def test_native_response_requires_authoritative_evidence(monkeypatch):
    import dns.name, dns.resolver, dns.query, dns.rrset, dns.flags, dns.message
    from types import SimpleNamespace
    native=object.__new__(NativeDNS); native.deadline=time.monotonic()+7
    domain="synthetic.gs"; name="_growthsent."+domain
    zone=dns.name.from_text(domain+"."); monkeypatch.setattr(dns.resolver,"zone_for_name",lambda *a,**k:zone)
    class Rec:
        private=False
        def resolve(self,obj,kind,**kwargs):
            if kind=="NS":return [SimpleNamespace(target=dns.name.from_text("ns."+domain+"."))]
            if kind=="A":return [SimpleNamespace(address="127.0.0.1" if self.private else "1.1.1.1")]
            return []
    native.rec=Rec(); seen=[]; mode=["valid"]
    def stub(q,*a,**kw):
        seen.append(a)
        reply=dns.message.make_response(q)
        if mode[0]!="no-aa": reply.flags|=dns.flags.AA
        if mode[0]=="empty":
            reply.authority.append(dns.rrset.from_text(domain+".",30,"IN","SOA","ns.synthetic.gs. host.synthetic.gs. 1 30 30 30 30"))
        else:
            reply.answer.append(dns.rrset.from_text(name+".",30,"IN","TXT",'"growthsent-" "verify=fixture"'))
        return reply
    monkeypatch.setattr(dns.query,"udp",stub)
    assert native.read(name,"TXT",True)==Answer("found",("growthsent-verify=fixture",))
    mode[0]="no-aa"; assert native.read(name,"TXT",True)==Answer("unavailable")
    mode[0]="empty"; assert native.read(name,"TXT",True)==Answer("missing")
    before=len(seen); native.rec.private=True
    assert native.read(name,"TXT",True)==Answer("unavailable") and len(seen)==before
    assert native.read("anything.localhost","TXT",True)==Answer("unavailable")

def test_refresh_only_renews_due_proven_domains(users):
    from growthsent_workspace.mail_dns_refresh import refresh_due,main
    data,a,_,pid,base,_=users
    z=Zone(); a.app.state.mail_dns_factory=lambda:z
    d="a.synthetic.gs"; pending="new.synthetic.gs"
    first=json_ok(put(a,base+"/domains",domain=d))["domain"]
    json_ok(put(a,base+"/domains",domain=pending))
    z.records[(first["txt_name"],"TXT")]=Answer("found",(first["txt_value"],))
    row=json_ok(put(a,base+"/domains/"+d+"/check"))["domain"]
    assert main(["--project",pid,"--data",str(data)])==0  # no due domains; no network
    store=a.app.state.mail_store
    seen=len(z.calls)
    stats=refresh_due(store,pid,lambda:z,clock=lambda:row["verified_until"]-100)
    assert stats=={"checked":1,"verified":1,"unavailable":0,"lost":0,"deferred":0}
    assert z.calls[seen:]==[(first["txt_name"],"TXT",True)]

def test_new_owner_may_reclaim_expired_domain_but_not_old_mailbox(users):
    data,a,b,old,base,bbase=users
    z=Zone(); a.app.state.mail_dns_factory=lambda:z
    name="transfer.example.test"; box="private@"+name
    row=json_ok(put(a,base+"/domains",domain=name))["domain"]
    z.records[(row["txt_name"],"TXT")]=Answer("found",(row["txt_value"],))
    json_ok(put(a,base+"/domains/"+name+"/check"))
    json_ok(put(a,base+"/mailboxes",address=box))
    with a.app.state.mail_store._db(True) as db:
        db.execute("UPDATE mail_dns_leases SET verified_until=1 WHERE project_id=? AND domain=?",(old,name))
    new=json_ok(put(b,bbase+"/domains",domain=name))["domain"]
    assert new["txt_value"]!=row["txt_value"]
    assert not json_ok(put(b,bbase+"/domains/"+name+"/check"))["domain"]["verified"]
    z.records[(new["txt_name"],"TXT")]=Answer("found",(new["txt_value"],))
    assert json_ok(put(b,bbase+"/domains/"+name+"/check"))["domain"]["verified"]
    assert not a.app.state.mail_store.resolve(box)
    assert not json_ok(b.get(bbase+"/mailboxes"))["mailboxes"]

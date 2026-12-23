from email.message import EmailMessage
from datetime import datetime, timedelta, timezone
from growthsent_workspace.mail_inbound import ingest
from test_mail_integration import users, provision, json_ok, BOX

def test_advanced_search_owner_only_and_filters(users):
    data, owner, other, pid, url, other_url = users
    provision(data,owner,pid,url)
    for i,attach in enumerate((False,True)):
        msg=EmailMessage();msg['From']=f"sender{i}@example.invalid";msg['To']=BOX
        msg['Subject']="Invoice" if attach else "Proposal";msg.set_content("Synthetic body")
        if attach:msg.add_attachment(b"synthetic",maintype="application",subtype="pdf",filename="example.pdf")
        ingest(owner.app.state.mail_store,rcpt_to=[BOX],envelope_from=msg['From'],raw=msg.as_bytes(),delivery_id=f"search-{i}")
    route=url+"/search"
    items=lambda params:json_ok(owner.get(route,params=params))["messages"]
    assert len(items({}))==2
    assert [m["subject"] for m in items({"subject":"invoice","has_attachments":"true"})]==["Invoice"]
    assert [m["subject"] for m in items({"sender":"sender0","has_attachments":"false"})]==["Proposal"]
    assert len(items({"q":"synthetic body","after":(datetime.now(timezone.utc)-timedelta(days=1)).date().isoformat()}))==2
    assert items({"before":(datetime.now(timezone.utc)-timedelta(days=1)).date().isoformat()})==[]
    assert owner.get(route,params={"after":"2030-01-01","before":"2020-01-01"}).status_code==422
    assert other.get(route).status_code==404

from email.message import EmailMessage
from datetime import datetime, timedelta, timezone
from growthsent_workspace.mail_inbound import ingest
from test_mail_integration import users, provision, json_ok, BOX
import growthsent_workspace.mail_store as mail_store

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

def test_unread_starred_filters_mixed_states_updates_pagination_and_isolation(users):
    data, owner, other, pid, url, other_url = users
    provision(data,owner,pid,url)
    store=owner.app.state.mail_store
    states={"State A":(False,True),"State B":(False,False),
            "State C":(True,True),"State D":(True,False)}
    for i,(subject,(is_read,starred)) in enumerate(states.items()):
        msg=EmailMessage();msg['From']=f"state{i}@fixture.test";msg['To']=BOX
        msg['Subject']=subject;msg.set_content("Synthetic state fixture")
        ingest(store,rcpt_to=[BOX],envelope_from=msg['From'],raw=msg.as_bytes(),delivery_id=f"state-{i}")
    rows={m["subject"]:m for m in store.list_messages(pid,limit=10)}
    for subject,(is_read,starred) in states.items():
        store.update_message(pid,rows[subject]["id"],is_read=is_read,starred=starred)
    route=url+"/search"
    subjects=lambda params:{m["subject"] for m in json_ok(owner.get(route,params=params))["messages"]}
    assert subjects({})==set(states)
    assert subjects({"unread":"true"})=={"State A","State B"}
    assert subjects({"unread":"false"})=={"State C","State D"}
    assert subjects({"starred":"true"})=={"State A","State C"}
    assert subjects({"starred":"false"})=={"State B","State D"}
    assert subjects({"subject":"state","unread":"true","starred":"true"})=={"State A"}
    assert subjects({"unread":"false","starred":"false"})=={"State D"}
    first=subjects({"unread":"true","limit":1,"offset":0})
    second=subjects({"unread":"true","limit":1,"offset":1})
    assert len(first)==len(second)==1 and first|second=={"State A","State B"}
    store.update_message(pid,rows["State A"]["id"],is_read=True,starred=False)
    assert subjects({"unread":"true","starred":"true"})==set()
    assert subjects({"unread":"false","starred":"false"})=={"State A","State D"}
    assert other.get(route,params={"unread":"true"}).status_code==404
    other_pid=other_url.split("/projects/")[1].split("/")[0]
    assert store.list_messages(other_pid,unread=True,starred=True)==[]


def test_search_exact_midnight_boundaries(users, monkeypatch):
    data, owner, other, pid, url, other_url = users
    provision(data, owner, pid, url)

    store = owner.app.state.mail_store
    route = url + "/search"

    day = datetime(2025, 3, 9, tzinfo=timezone.utc)
    next_day = day + timedelta(days=1)

    timestamps = [
        day - timedelta(microseconds=1),
        day,
        next_day - timedelta(microseconds=1),
        next_day,
    ]

    for i, timestamp in enumerate(timestamps):
        fixed_timestamp = timestamp.isoformat(timespec="microseconds")
        monkeypatch.setattr(mail_store, "_now", lambda: fixed_timestamp)

        msg = EmailMessage()
        msg["From"] = f"midnight{i}@example.test"
        msg["To"] = BOX
        msg["Subject"] = f"Boundary message {i}"
        msg.set_content("Synthetic midnight boundary test")

        ingest(
            store,
            rcpt_to=[BOX],
            envelope_from=msg["From"],
            raw=msg.as_bytes(),
            delivery_id=f"midnight-{i}",
        )

    response = owner.get(
        route,
        params={
            "after": day.date().isoformat(),
            "before": next_day.date().isoformat(),
        },
    )

    messages = json_ok(response)["messages"]

    assert {message["subject"] for message in messages} == {
        "Boundary message 1",
        "Boundary message 2",
    }

    assert owner.get(
        route,
        params={
            "after": day.date().isoformat(),
            "before": day.date().isoformat(),
        },
    ).status_code == 422
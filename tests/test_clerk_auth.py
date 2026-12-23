"""No account, network calls, private provider keys or external email. Synthetic fixtures only."""
import json
import time

import pytest
from fastapi.testclient import TestClient

jwt = pytest.importorskip("jwt")
pytest.importorskip("cryptography")
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from growthsent_workspace.catalog import Catalog
from growthsent_workspace.main import create_app
from growthsent_workspace.storage import initialize

P = "/api/workspace"
ORIGIN = "http://127.0.0.1:8011"
ISS = "https://issuer.example.test"
PASS = "generated fixture password only"


@pytest.fixture(scope="module")
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def pem(key):
    return key.public_key().public_bytes(serialization.Encoding.PEM,
                                         serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def configure(mp, key, mapping):
    mp.setenv("GROWTHSENT_AUTH_MODE", "clerk")
    mp.setenv("GROWTHSENT_CLERK_ISSUER", ISS)
    mp.setenv("GROWTHSENT_CLERK_AUTHORIZED_PARTIES", ORIGIN)
    mp.setenv("GROWTHSENT_CLERK_PUBLIC_KEY", pem(key))
    mp.setenv("GROWTHSENT_CLERK_OWNER_MAP", json.dumps(mapping))


@pytest.fixture
def api(tmp_path, monkeypatch, key):
    initialize(tmp_path)
    cat = Catalog(tmp_path)
    a = cat.add_user("owner-a@example.test", PASS)
    b = cat.add_user("owner-b@example.test", PASS)
    alpha = cat.create_project(a["id"], "A", ORIGIN)["id"]
    beta = cat.create_project(b["id"], "B", ORIGIN)["id"]
    old = cat.login(a["email"], PASS)["token"]
    configure(monkeypatch, key, {"user_OwnerA": a["id"], "user_OwnerB": b["id"]})
    with TestClient(create_app(data_dir=tmp_path), base_url=ORIGIN) as client:
        yield client, a, b, alpha, beta, old


def token(key, *, drop=None, **changes):
    now = int(time.time())
    claims = {"iss":ISS, "iat":now, "nbf":now, "exp":now+60, "sub":"user_OwnerA",
              "sid":"sess_Test", "v":2, "azp":ORIGIN}
    claims.update(changes)
    if drop:
        del claims[drop]
    return jwt.encode(claims, key, algorithm="RS256")


def bearer(s):
    return {"Authorization": "Bearer "+s}


def test_founder_scope_and_stable_identity(api, key):
    c, a, b, alpha, beta, old = api
    assert c.get(P+"/auth-config").json()=={"mode":"clerk"}
    assert c.get(P+"/me").status_code==401
    h = bearer(token(key,email=b["email"]))
    assert c.get(P+"/me",headers=h).json()["user"]==a
    assert [p["id"] for p in c.get(P+"/projects",headers=h).json()["projects"]]==[alpha]
    assert c.get(P+f"/projects/{alpha}/mail/messages",headers=h).status_code==200
    assert c.get(P+f"/projects/{beta}/mail/messages",headers=h).status_code==404
    assert c.get(P+"/me",headers=bearer(token(key,sub="user_NotEnrolled",email=a["email"]))).status_code==403
    c.cookies.set("growthsent_session",old)
    assert c.get(P+"/me").status_code==401
    assert c.post(P+"/login",json={"email":a["email"],"password":PASS}).status_code==403
    assert c.post(P+"/logout",json={}).status_code==409


def test_standard_claim_policy(api, key):
    c, *_ = api
    now=int(time.time())
    for data in ({"iss":"https://other.example.test"}, {"azp":"https://other.example.test"},
                 {"exp":now-10}, {"iat":now+30}, {"nbf":now+30}, {"exp":now+3600},
                 {"sts":"pending"}, {"act":{"sub":"user_Support"}}, {"v":1},
                 {"sid":"non-session"}, {"aud":"other-service"}, {"drop":"azp"},
                 {"drop":"sub"}, {"drop":"exp"}):
        assert c.get(P+"/me",headers=bearer(token(key,**data))).status_code==401, data
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert c.get(P+"/me",headers=bearer(token(other))).status_code==401


def test_single_cookie_and_bearer_precedence(api, key):
    c,a,*_ = api
    c.cookies.set("__session", token(key))
    assert c.get(P+"/me").json()["user"]==a
    assert c.post(P+"/projects",json={"name":"No origin"}).status_code==403
    assert c.post(P+"/projects",json={"name":"Works"},headers={"Origin":ORIGIN}).status_code==201
    assert c.get(P+"/me",headers={"Authorization":"Bearer invalid"}).status_code==401
    assert c.get(P+"/me",headers={"Cookie":"__session="+token(key)+"; __session="+token(key)}).status_code==401


def test_audience_if_configured(tmp_path, key, monkeypatch):
    initialize(tmp_path)
    a=Catalog(tmp_path).add_user("person@example.test",PASS)
    configure(monkeypatch,key,{"user_OwnerA":a["id"]})
    monkeypatch.setenv("GROWTHSENT_CLERK_AUDIENCE","growthsent")
    with TestClient(create_app(data_dir=tmp_path),base_url=ORIGIN) as c:
        assert c.get(P+"/me",headers=bearer(token(key))).status_code==401
        assert c.get(P+"/me",headers=bearer(token(key,aud="wrong"))).status_code==401
        assert c.get(P+"/me",headers=bearer(token(key,aud="growthsent"))).status_code==200


def test_no_silent_fallback_or_duplicate_bindings(tmp_path, key, monkeypatch):
    initialize(tmp_path)
    monkeypatch.setenv("GROWTHSENT_AUTH_MODE","unknown")
    with pytest.raises(ValueError): create_app(data_dir=tmp_path)
    monkeypatch.setenv("GROWTHSENT_AUTH_MODE","clerk")
    with pytest.raises(ValueError): create_app(data_dir=tmp_path)
    configure(monkeypatch,key,{"user_A":"a"*32,"user_B":"a"*32})
    with pytest.raises(ValueError): create_app(data_dir=tmp_path)
    monkeypatch.setenv("GROWTHSENT_AUTH_MODE","local")
    with pytest.raises(ValueError): create_app(data_dir=tmp_path)


def test_mongo_founder_binding(monkeypatch, key):
    mock=pytest.importorskip("mongomock")
    pytest.importorskip("pymongo")
    from growthsent_workspace.mongo_storage import MongoStorage, MongoCatalog
    monkeypatch.setattr("growthsent_workspace.mongo_storage.MongoClient", mock.MongoClient)
    storage=MongoStorage("mongodb://localhost:27017","gs_test_clerk",require_initialized=False)
    storage.transaction=lambda action:action(None)
    storage.initialize()
    cat=MongoCatalog(storage)
    a=cat.add_user("owner-a@example.test",PASS)
    b=cat.add_user("owner-b@example.test",PASS)
    alpha=cat.create_project(a["id"],"A",ORIGIN)["id"]
    beta=cat.create_project(b["id"],"B",ORIGIN)["id"]
    configure(monkeypatch,key,{"user_OwnerA":a["id"]})
    with TestClient(create_app(mongo_storage=storage),base_url=ORIGIN) as c:
        h=bearer(token(key,email=b["email"]))
        assert c.get(P+"/me",headers=h).json()["user"]==a
        assert [p["id"] for p in c.get(P+"/projects",headers=h).json()["projects"]]==[alpha]
        assert c.get(P+f"/projects/{beta}/threads",headers=h).status_code==404


def test_publishable_jwks_and_mongo_self_enrollment(monkeypatch,key):
    import base64
    from types import SimpleNamespace
    mock=pytest.importorskip("mongomock")
    from growthsent_workspace.mongo_storage import MongoStorage,MongoCatalog
    monkeypatch.setattr("growthsent_workspace.mongo_storage.MongoClient",mock.MongoClient)
    storage=MongoStorage("mongodb://localhost:27017","gs_clerk_jwks",require_initialized=False)
    storage.transaction=lambda action:action(None)
    storage.initialize()
    cat=MongoCatalog(storage)
    existing=cat.add_user("owner@example.test",PASS)
    domain="https://www.example.test"
    public="pk_live_"+base64.b64encode((ISS.removeprefix("https://")+"$").encode()).decode().rstrip("=")
    for k,v in {"GROWTHSENT_AUTH_MODE":"clerk","GROWTHSENT_CLERK_ISSUER":ISS,
                "GROWTHSENT_CLERK_PUBLISHABLE_KEY":public,
                "GROWTHSENT_CLERK_AUTHORIZED_PARTIES":domain,
                "GROWTHSENT_CLERK_SELF_ENROLL":"on"}.items(): monkeypatch.setenv(k,v)
    monkeypatch.setattr(jwt.PyJWKClient,"get_signing_key_from_jwt",lambda self,t:SimpleNamespace(key=key.public_key()))
    def signed(sub):
        now=int(time.time());return jwt.encode({"iss":ISS,"iat":now,"nbf":now,"exp":now+60,
            "sub":sub,"sid":"sess_Test","v":2,"azp":domain,"email":existing["email"]},
            key,algorithm="RS256",headers={"kid":"test-rotation"})
    with TestClient(create_app(mongo_storage=storage,base_origin=domain,public_https=True),base_url=domain) as c:
        cfg=c.get(P+"/auth-config").json()
        assert cfg=={"mode":"clerk","publishable_key":public,"frontend_api":ISS}
        assert ISS in c.get("/").headers["content-security-policy"]
        a=c.get(P+"/me",headers=bearer(signed("user_A")))
        assert a.status_code==200,a.text
        aa=a.json()["user"]
        assert aa["id"]!=existing["id"]
        assert aa["email"].endswith("@identity.invalid")
        assert c.get(P+"/me",headers=bearer(signed("user_A"))).json()["user"]==aa
        p=c.post(P+"/projects",headers=bearer(signed("user_A")),json={"name":"Tenant A"}).json()["project"]["id"]
        b=c.get(P+"/me",headers=bearer(signed("user_B"))).json()["user"]
        assert b["id"]!=aa["id"]
        assert c.get(P+"/projects/"+p+"/threads",headers=bearer(signed("user_B"))).status_code==404
        assert c.get(P+"/me",headers=bearer(token(key,azp=ORIGIN))).status_code==401
        assert c.get(P+"/me",headers={"Host":"untrusted.example.test"}).status_code==400
    assert storage.db.users.count_documents({})==3


def test_reject_mismatched_publishable_domain(monkeypatch,key,tmp_path):
    import base64
    initialize(tmp_path)
    a=Catalog(tmp_path).add_user("a@example.test",PASS)
    configure(monkeypatch,key,{"user_A":a["id"]})
    monkeypatch.setenv("GROWTHSENT_CLERK_PUBLISHABLE_KEY","pk_test_"+base64.b64encode(b"wrong.example.test$").decode())
    with pytest.raises(ValueError):create_app(data_dir=tmp_path)

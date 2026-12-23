"""No network: real Boto3 service models/Stubber enforce exact AWS calls."""
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

boto3=pytest.importorskip("boto3")
from botocore.stub import Stubber
from growthsent_workspace.aws_free import (AWSFree,AWSConfig,AWSUnavailable,DomainNotReady,
    identity_view,budget_plan,BUDGET_NAME)
from growthsent_workspace.mail_dns import Answer
from growthsent_workspace.main import create_app

ACCOUNT="123456789012"
REGION="ap-south-1"
ROLE="growthsent-runtime"
DOMAIN="studio.example.dev"
PROJECT="test-project"
IDENTITY={"Account":ACCOUNT,"Arn":f"arn:aws:sts::{ACCOUNT}:assumed-role/{ROLE}/test",
          "UserId":"synthetic"}
SES_INFO={"IdentityType":"DOMAIN","VerifiedForSendingStatus":False,
          "DkimAttributes":{"SigningEnabled":True,"Status":"PENDING","SigningAttributesOrigin":"AWS_SES",
          "SigningHostedZone":"dkim.ap-south-1.amazonses.com","Tokens":["abc","def","ghi"]}}

@pytest.fixture
def clients(monkeypatch):
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED","true")
    # Never read credential files or make network requests.
    session=boto3.Session(aws_access_key_id="SYNTHETIC",aws_secret_access_key="SYNTHETIC",
                          aws_session_token="SYNTHETIC",region_name=REGION)
    aws=AWSFree(AWSConfig(ACCOUNT,REGION,ROLE),session)
    from contextlib import ExitStack
    bundle={}
    with ExitStack() as stack:
        for name,region in (("sts",REGION),("sesv2",REGION),("budgets","us-east-1"),("accessanalyzer",REGION)):
            stub=Stubber(aws._client(name,region))
            stack.enter_context(stub);bundle[name]=stub
        yield aws,bundle
        for stub in bundle.values():stub.assert_no_pending_responses()

def guard(stub,info=IDENTITY):stub.add_response("get_caller_identity",info,{})

def test_root_wrong_account_and_wrong_role_rejected(clients):
    aws,s=clients
    for identity in ({**IDENTITY,"Arn":f"arn:aws:iam::{ACCOUNT}:root"},
                     {**IDENTITY,"Account":"000000000000"},
                     {**IDENTITY,"Arn":f"arn:aws:sts::{ACCOUNT}:assumed-role/other/test"}):
        guard(s["sts"],identity)
        with pytest.raises(AWSUnavailable):aws.doctor()
    # No SES API stub: any call would fail.

def test_doctor_checks_no_delivery(clients):
    aws,s=clients;guard(s["sts"])
    s["sesv2"].add_response("get_account",{"ProductionAccessEnabled":False,"SendingEnabled":True,
        "SendQuota":{"Max24HourSend":200.0,"MaxSendRate":1.0,"SentLast24Hours":0.0}}, {})
    assert aws.doctor()["growthsent_external_delivery"] is False

def test_status_generates_exact_regional_dkim_and_no_send(clients):
    aws,s=clients;guard(s["sts"])
    s["sesv2"].add_response("get_email_identity",SES_INFO,{"EmailIdentity":DOMAIN})
    r=aws.domain_status(DOMAIN)
    assert r["identity_exists"] and not r["verified_for_sending"] and not r["delivery_enabled"]
    assert r["dkim_records"][0]=={"type":"CNAME","name":"abc._domainkey."+DOMAIN,
                                  "value":"abc.dkim.ap-south-1.amazonses.com"}
    guard(s["sts"]);s["sesv2"].add_client_error("get_email_identity","NotFoundException",
                                              expected_params={"EmailIdentity":DOMAIN})
    assert aws.domain_status(DOMAIN)["identity_exists"] is False

def test_no_guessed_dkim_zone_or_external_dns_target():
    for zone in ("","attacker.example.dev","amazonaws.com","dkim.amazonses.com.attacker.test"):
        resp={**SES_INFO,"DkimAttributes":{**SES_INFO["DkimAttributes"],"SigningHostedZone":zone}}
        assert identity_view(DOMAIN,resp)["dkim_records"]==[]
    assert identity_view(DOMAIN,{**SES_INFO,"DkimAttributes":{**SES_INFO["DkimAttributes"],
        "SigningAttributesOrigin":"EXTERNAL"}})["dkim_records"]==[]

class Store:
    def __init__(self):self.row={"verified":True,"domain":DOMAIN,"txt_name":"_growthsent."+DOMAIN,"txt_value":"challenge"}
    def list_domains(self,project):return [self.row] if project==PROJECT else []
    def observe_domain(self,p,d,token,matched):
        assert p==PROJECT and d==DOMAIN and token=="challenge"
        self.row={**self.row,"verified":matched};return self.row
class Resolver:
    def __init__(self,ok=True):self.ok=ok
    def read(self,name,kind,authoritative=False):
        assert name=="_growthsent."+DOMAIN and kind=="TXT" and authoritative
        return Answer("found",("challenge" if self.ok else "wrong",))

def test_prepare_identity_once_only_after_fresh_proof(clients):
    aws,s=clients;store=Store()
    with pytest.raises(KeyError):aws.prepare_domain(store,"other",DOMAIN,resolver_factory=Resolver)
    guard(s["sts"])
    with pytest.raises(DomainNotReady):aws.prepare_domain(store,PROJECT,DOMAIN,resolver_factory=lambda:Resolver(False))
    assert not store.row["verified"]
    store.row["verified"]=True
    guard(s["sts"])
    s["sesv2"].add_client_error("get_email_identity","NotFoundException",
                              expected_params={"EmailIdentity":DOMAIN})
    s["sesv2"].add_response("create_email_identity",SES_INFO,{"EmailIdentity":DOMAIN})
    result=aws.prepare_domain(store,PROJECT,DOMAIN,resolver_factory=Resolver)
    assert result["identity_exists"] and result["delivery_enabled"] is False
    guard(s["sts"]);s["sesv2"].add_response("get_email_identity",SES_INFO,{"EmailIdentity":DOMAIN})
    assert aws.prepare_domain(store,PROJECT,DOMAIN,resolver_factory=Resolver)["identity_exists"]
    # No second create, no DNS mutation, no SES sending.

def test_budget_plan_no_actions_report_or_credit_offset(clients):
    aws,s=clients
    plan=budget_plan("1.00","operator@example.test")
    assert plan["Budget"]["CostTypes"]=={"IncludeCredit":False,"IncludeRefund":False}
    assert plan["Budget"]["BudgetLimit"]=={"Amount":"1.00","Unit":"USD"}
    assert {n["Notification"]["NotificationType"] for n in plan["NotificationsWithSubscribers"]}=={"ACTUAL","FORECASTED"}
    assert all(n["Subscribers"]==[{"SubscriptionType":"EMAIL","Address":"operator@example.test"}]
               for n in plan["NotificationsWithSubscribers"])
    assert set(plan)=={"Budget","NotificationsWithSubscribers"}
    for bad in ("NaN","-1","0","1.001"):
        with pytest.raises(ValueError):budget_plan(bad,"operator@example.test")
    guard(s["sts"])
    s["budgets"].add_client_error("describe_budget","NotFoundException",
        expected_params={"AccountId":ACCOUNT,"BudgetName":BUDGET_NAME})
    s["budgets"].add_response("create_budget",{},{"AccountId":ACCOUNT,**plan})
    assert aws.create_budget("1.00","operator@example.test")["created"]

def test_basic_policy_validation_only(clients):
    aws,s=clients;guard(s["sts"])
    policy='{"Version":"2012-10-17","Statement":[]}'
    s["accessanalyzer"].add_response("validate_policy",{"findings":[]},
                                    {"policyDocument":policy,"policyType":"IDENTITY_POLICY"})
    assert aws.validate_policy(policy)=={"findings":[],"complete":True}

def test_http_enabled_owner_scope_and_disabled_default(tmp_path,monkeypatch):
    from growthsent_workspace.storage import initialize
    monkeypatch.delenv("GROWTHSENT_AWS_FREE_MODE",raising=False)
    data=tmp_path/"ws";initialize(data)
    app=create_app(data_dir=data)
    cat=app.state.catalog
    person=cat.add_user("founder@example.test","Synthetic-only-password")
    other=cat.add_user("other@example.test","Synthetic-only-password")
    pid=cat.create_project(person["id"],"Alpha","http://127.0.0.1:3000")["id"]
    p2=cat.create_project(other["id"],"Beta","http://127.0.0.1:3000")["id"]
    store=app.state.mail_store
    row=store.create_domain(pid,DOMAIN)
    store.observe_domain(pid,DOMAIN,row["txt_value"],True)
    calls=[]
    provider=SimpleNamespace(domain_status=lambda name:(calls.append(name),{"identity_exists":True,"delivery_enabled":False})[1])
    with TestClient(app,base_url="http://127.0.0.1:8011") as c:
        base="/api/workspace"
        assert c.post(base+"/login",json={"email":person["email"],"password":"Synthetic-only-password"}).status_code==200
        path=f"{base}/projects/{pid}/mail/domains/{DOMAIN}/aws-readiness"
        assert c.get(base+"/me").json()["capabilities"]["aws_setup"] is False
        assert c.post(path,json={}).status_code==503
        app.state.aws_free=provider
        assert c.get(base+"/me").json()["capabilities"]["aws_setup"] is True
        assert c.post(path,json={}).json()["aws"]["delivery_enabled"] is False
        assert c.post(path.replace(pid,p2),json={}).status_code==404
        assert c.post(path.replace(DOMAIN,"untested.example.dev"),json={}).status_code==404
        store.observe_domain(pid,DOMAIN,row["txt_value"],False)
        assert c.post(path,json={}).status_code==422
        assert calls==[DOMAIN]

def test_live_runtime_scope_blocks_unapproved_domain_before_sts(clients):
    from growthsent_workspace.aws_free import DomainNotConfigured
    aws,s=clients
    aws.config=AWSConfig(ACCOUNT,REGION,ROLE,("growthsent.example.dev",))
    with pytest.raises(DomainNotConfigured):aws.domain_status(DOMAIN)
    guard(s["sts"])
    s["sesv2"].add_response("get_email_identity",SES_INFO,{"EmailIdentity":"growthsent.example.dev"})
    assert aws.domain_status("growthsent.example.dev")["identity_exists"]

"""Opt-in AWS control-plane-only integration. No mail sending or paid resources."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from threading import Lock

from .mail_store import _domain
from .mail_dns import public_host, NativeDNS, observe

class AWSUnavailable(RuntimeError):
    pass

class DomainNotReady(ValueError):
    pass

class DomainNotConfigured(ValueError):
    pass

@dataclass(frozen=True)
class AWSConfig:
    account: str
    region: str
    role: str
    allowed_domains: tuple[str, ...] = ()

    def __post_init__(self):
        if not re.fullmatch(r"\d{12}", self.account or ""):
            raise ValueError("Set GROWTHSENT_AWS_ACCOUNT_ID to the expected AWS account.")
        if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d+", self.region or ""):
            raise ValueError("Set a valid AWS region.")
        if not re.fullmatch(r"[\w+=,.@-]{1,64}", self.role or "", re.ASCII):
            raise ValueError("Set the exact expected IAM role name.")
        if any(_domain(d) != d or not public_host(d) for d in self.allowed_domains):
            raise ValueError("AWS allowed domains must be exact public domain names.")

    @classmethod
    def from_env(cls):
        return cls(os.environ.get("GROWTHSENT_AWS_ACCOUNT_ID",""),
                   os.environ.get("GROWTHSENT_AWS_REGION","ap-south-1"),
                   os.environ.get("GROWTHSENT_AWS_ROLE",""),
                   tuple(x.strip().lower() for x in os.environ.get("GROWTHSENT_AWS_ALLOWED_DOMAINS","").split(",") if x.strip()))

def enabled():
    flag = os.environ.get("GROWTHSENT_AWS_FREE_MODE","off")
    if flag not in ("off","on"):raise ValueError("Invalid AWS free mode.")
    return flag == "on"

def verified_domain(store, project, name):
    domain = _domain(name)
    if not public_host(domain):
        raise DomainNotReady("Reserved local test domains cannot use AWS.")
    row = next((d for d in store.list_domains(project) if d["domain"] == domain), None)
    if row is None:raise KeyError("Domain not found")
    if not row["verified"]:raise DomainNotReady("Verify current domain ownership first.")
    return row

def identity_view(domain, info):
    """Do not expose account-wide policy, identity tags, or AWS metadata."""
    d=info.get("DkimAttributes") or {}
    zone=d.get("SigningHostedZone","").rstrip(".").lower()
    origin=d.get("SigningAttributesOrigin")
    # No guessed region-specific suffix, no arbitrary DNS target, no BYODKIM key exposure.
    safe_zone=bool(re.fullmatch(r"(?:[a-z0-9-]+\.)*amazonses\.com",zone)
                   and "dkim" in zone.split("."))
    tokens=d.get("Tokens") or []
    records=[]
    if (safe_zone and origin in (None,"AWS_SES") and isinstance(tokens,list) and len(tokens)==3
            and len(set(tokens))==3 and all(isinstance(t,str) and re.fullmatch(r"[a-z0-9]{1,63}",t)
                                           and len(t+"._domainkey."+domain)<=253 for t in tokens)):
        records=[{"type":"CNAME","name":t+"._domainkey."+domain,"value":t+"."+zone} for t in tokens]
    return {"region_status":"configured", "identity_exists":True,
            "verified_for_sending":info.get("VerifiedForSendingStatus") is True,
            "dkim_status":d.get("Status","UNKNOWN"),"dkim_enabled":d.get("SigningEnabled") is True,
            "dkim_records":records, "delivery_enabled":False}

class AWSFree:
    """All clients use role credentials via the SDK chain; never accept user keys."""
    def __init__(self, config, session=None):
        self.config=config;self._session=session;self._clients={};self._lock=Lock()

    def _client(self, service, region=None):
        from botocore.config import Config
        region=region or self.config.region
        key=(service,region)
        with self._lock:
            if key not in self._clients:
                if self._session is None:
                    import boto3
                    self._session=boto3.Session(region_name=self.config.region)
                self._clients[key]=self._session.client(service,region_name=region,config=Config(
                    retries={"total_max_attempts":2,"mode":"standard"},connect_timeout=3,read_timeout=5,
                    ignore_configured_endpoint_urls=True,max_pool_connections=8))
            return self._clients[key]

    def _guard(self):
        identity=self._client("sts").get_caller_identity()
        # A matching short-lived named role only. Root, IAM keys, unexpected account
        # and unexpected roles are refused before any SES/Budgets operation.
        prefix=f"arn:aws:sts::{self.config.account}:assumed-role/{self.config.role}/"
        if identity.get("Account")!=self.config.account or not identity.get("Arn","").startswith(prefix):
            raise AWSUnavailable("AWS runtime identity does not match the configured role.")
        return True

    def doctor(self):
        self._guard()
        s=self._client("sesv2").get_account()
        quota=s.get("SendQuota",{})
        return {"identity":"expected_role","region":self.config.region,
                "ses_production_access":s.get("ProductionAccessEnabled") is True,
                "ses_account_sending_enabled":s.get("SendingEnabled") is True,
                "send_quota":{k:quota.get(k) for k in ("Max24HourSend","MaxSendRate","SentLast24Hours")},
                "growthsent_external_delivery":False}

    def _identity(self, domain):
        client=self._client("sesv2")
        try:return client.get_email_identity(EmailIdentity=domain)
        except client.exceptions.NotFoundException:return None

    def _allow_domain(self,domain):
        if self.config.allowed_domains and domain not in self.config.allowed_domains:
            raise DomainNotConfigured("AWS setup is not configured for this domain.")

    def domain_status(self, domain):
        domain=_domain(domain)
        if not public_host(domain):raise DomainNotReady("Requires a public domain.")
        self._allow_domain(domain)
        self._guard()
        info=self._identity(domain)
        out=identity_view(domain,info) if info is not None else {
            "region_status":"not_prepared","identity_exists":False,"verified_for_sending":False,
            "dkim_status":"NOT_CONFIGURED","dkim_enabled":False,"dkim_records":[],"delivery_enabled":False}
        return {**out,"region":self.config.region}

    def prepare_domain(self,store,project,domain,*,resolver_factory=NativeDNS):
        # Operator-only; check the project's active lease and fresh authoritative TXT.
        row=verified_domain(store,project,domain)
        self._allow_domain(row["domain"])
        self._guard()
        status,fresh=observe(store,project,row,resolver_factory())
        if status!="verified" or not fresh["verified"]:
            raise DomainNotReady("Current authoritative DNS proof is required.")
        domain=row["domain"]
        client=self._client("sesv2")
        info=self._identity(domain)
        if info is None:
            try:
                info=client.create_email_identity(EmailIdentity=domain)
            except client.exceptions.AlreadyExistsException:
                info=self._identity(domain)
                if info is None:raise AWSUnavailable("AWS identity state is uncertain.")
        # Existing identities are never updated. No SendEmail, DNS writes,
        # configuration set, Mail Manager, dedicated IP, or paid addon.
        verified_domain(store,project,domain)
        return {**identity_view(domain,info),"region":self.config.region}

    def validate_policy(self, policy):
        self._guard()
        client=self._client("accessanalyzer")
        # Standard grammar/best-practice validation only, never custom checks.
        findings=[]
        paginator=client.get_paginator("validate_policy")
        for page in paginator.paginate(policyDocument=policy,policyType="IDENTITY_POLICY",
                                       PaginationConfig={"MaxItems":100}):
            findings.extend({"type":f["findingType"],"code":f["issueCode"]} for f in page["findings"])
        return {"findings":findings,"complete":len(findings)<100}

    def budget_status(self):
        self._guard()
        client=self._client("budgets","us-east-1")
        try:
            b=client.describe_budget(AccountId=self.config.account,BudgetName=BUDGET_NAME)["Budget"]
        except client.exceptions.NotFoundException:
            return {"exists":False}
        return {"exists":True,"name":BUDGET_NAME,"limit":b.get("BudgetLimit"),
                "actual":b.get("CalculatedSpend",{}).get("ActualSpend"),
                "forecast":b.get("CalculatedSpend",{}).get("ForecastedSpend")}

    def create_budget(self,amount,email):
        plan=budget_plan(amount,email)
        old=self.budget_status()
        if old["exists"]:return {**old,"created":False} # never overwrite an existing budget
        c=self._client("budgets","us-east-1")
        try:c.create_budget(AccountId=self.config.account,**plan)
        except c.exceptions.DuplicateRecordException:
            return {**self.budget_status(),"created":False}
        return {"exists":True,"name":BUDGET_NAME,"created":True,"limit":plan["Budget"]["BudgetLimit"]}

BUDGET_NAME="GrowthSent-gross-cost-watch"

def budget_plan(amount,email):
    """Monitoring-only, account-wide gross spend (not net of credits)."""
    try:value=Decimal(str(amount))
    except InvalidOperation:raise ValueError("Invalid monthly USD threshold.") from None
    if not value.is_finite() or not Decimal("0.01")<=value<=Decimal("1000000") or value.as_tuple().exponent < -2:
        raise ValueError("Set a positive USD threshold with at most two decimal places.")
    if not isinstance(email,str) or len(email)>254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):
        raise ValueError("Enter a valid operator alert email.")
    return {"Budget":{"BudgetName":BUDGET_NAME,"BudgetLimit":{"Amount":str(value),"Unit":"USD"},
                      "TimeUnit":"MONTHLY","BudgetType":"COST",
                      "CostTypes":{"IncludeCredit":False,"IncludeRefund":False}},
            "NotificationsWithSubscribers":[{"Notification":{"NotificationType":kind,
                    "ComparisonOperator":"GREATER_THAN","Threshold":threshold,"ThresholdType":"PERCENTAGE"},
                 "Subscribers":[{"SubscriptionType":"EMAIL","Address":email}]}
                for kind,threshold in (("ACTUAL",80.0),("FORECASTED",100.0))]}

def configured_provider():
    return AWSFree(AWSConfig.from_env()) if enabled() else None

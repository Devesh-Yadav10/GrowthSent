"""Bounded, read-only DNS observations. Nothing here edits DNS or sends mail."""
from __future__ import annotations

import ipaddress
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from contextlib import contextmanager
from .mail_store import _domain

LEASE_SECONDS = 86400
_SELECT = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")
class CheckBusy(Exception): pass

@dataclass(frozen=True)
class Answer:
    state: str  # found, missing or unavailable
    values: tuple[str,...] = ()

def selector_name(selector):
    if selector is None: return None
    if not isinstance(selector,str) or len(selector)>120 or not _SELECT.fullmatch(selector.lower()):
        raise ValueError("Invalid DKIM selector")
    return selector.lower()

def public_host(name):
    suffix = name.lower().rstrip(".")
    special = ("localhost","local","internal","test","invalid","example","onion","arpa","alt","example.com","example.net","example.org")
    return not (any(suffix==t or suffix.endswith("."+t) for t in special) or suffix.split(".")[-1].isdigit())

class NativeDNS:
    """Confirm proof at a publicly routable, authoritative NS, never at a client-selected DNS server.

    The system recursive resolver is used for SOA/NS/address discovery and non-binding
    diagnostics. Direct queries use only port 53 on global public IPs; compare exact
    answer owner and type and require AA. CNAME proof and DNSSEC validation are not supported.
    """
    def __init__(self):
        import dns.resolver
        try: self.rec = dns.resolver.Resolver()
        except (dns.resolver.NoResolverConfiguration,OSError): self.rec=None
        self.deadline = time.monotonic()+7
    def budget(self,limit=2.0):
        b = min(limit,self.deadline-time.monotonic())
        if b < 0.05: raise TimeoutError()
        return b
    @staticmethod
    def values(rr,kind):
        if len(rr)>64: return Answer("unavailable")
        if kind=="TXT":
            # Non-ASCII TXT is valid DNS, not a candidate for these ASCII protocols.
            data=tuple(b"".join(x.strings).decode("ascii","replace") for x in rr)
        else: data=tuple(f"{x.preference} {x.exchange.to_text()}" for x in rr)
        return Answer("found",data)
    def read(self, name, kind, authoritative=False):
        import dns.exception, dns.flags, dns.message, dns.name, dns.query, dns.rcode, dns.rdatatype, dns.resolver
        if self.rec is None or len(name)>253 or not public_host(name): return Answer("unavailable")
        try:
            qname = dns.name.from_text(name+".")
            if not authoritative:
                try:
                    a=self.rec.resolve(qname,kind,lifetime=self.budget(),search=False)
                except (dns.resolver.NXDOMAIN,dns.resolver.NoAnswer):
                    return Answer("missing")
                return self.values(a.rrset,kind)
            zone=dns.resolver.zone_for_name(qname,resolver=self.rec,lifetime=self.budget(3))
            if len(zone.labels)<3: return Answer("unavailable")
            ns=self.rec.resolve(zone,"NS",search=False,lifetime=self.budget())
            rdtype=dns.rdatatype.from_text(kind)
            query=dns.message.make_query(qname,rdtype)
            query.flags &= ~dns.flags.RD
            for host in list(ns)[:3]:
                if not public_host(host.target.to_text()): continue
                for family in ("A",):  # Only public IPv4; no IPv6 translation/transition destinations.
                    try: addrs=self.rec.resolve(host.target,family,search=False,lifetime=self.budget(1.2))
                    except dns.exception.DNSException: continue
                    for rr in list(addrs)[:2]:
                        ip=ipaddress.ip_address(rr.address)
                        if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip,"ipv4_mapped",None): continue
                        try:
                            resp=dns.query.udp(query,str(ip),timeout=self.budget(1.25),ignore_unexpected=True)
                            if resp.flags & dns.flags.TC: resp=dns.query.tcp(query,str(ip),timeout=self.budget(1.5))
                        except (OSError,dns.exception.DNSException): continue
                        if not query.is_response(resp) or not resp.flags & dns.flags.AA: continue
                        code=resp.rcode()
                        if code==dns.rcode.NOERROR:
                            exact=next((r for r in resp.answer if r.name==qname and r.rdtype==rdtype),None)
                            if exact is not None: return self.values(exact,kind)
                        if code in (dns.rcode.NOERROR,dns.rcode.NXDOMAIN) and not resp.answer and any(r.name==zone and r.rdtype==dns.rdatatype.SOA for r in resp.authority):
                            return Answer("missing")
            return Answer("unavailable")
        except (dns.exception.DNSException,OSError,ValueError):
            return Answer("unavailable")

_guard=threading.BoundedSemaphore(4)
_attempts=OrderedDict()
_lock=threading.Lock()

@contextmanager
def check_budget(project):
    if not _guard.acquire(blocking=False): raise CheckBusy()
    try:
        now=time.monotonic()
        with _lock:
            while _attempts and (next(iter(_attempts.values()))[0]+60 <= now):
                _attempts.popitem(last=False)
            start,count=_attempts.get(project,(now,0))
            if count>=12 or (not count and len(_attempts)>=2048): raise CheckBusy()
            _attempts[project]=(start,count+1)
        yield
    finally: _guard.release()

def record_report(resolver,domain,selector):
    def inspect(name,kind):
        if len(name)>253: return Answer("unavailable")
        return resolver.read(name,kind)
    def txt(name,check):
        ans=inspect(name,"TXT")
        return {"status":check(ans.values) if ans.state=="found" else ans.state}
    def spf(v):
        matches=[s for s in v if re.match(r"^v=spf1(?: |$)",s,re.I)]
        return "multiple" if len(matches)>1 else "published" if matches else "missing"
    def tags(s):
        vals={}
        for f in s.split(";"):
            if "=" not in f: continue
            k,v=f.split("=",1); k=k.strip().lower()
            if k in vals: return {}
            vals[k]=v.strip()
        return vals
    def dmarc(v):
        matches=[s for s in v if re.match(r"^v\s*=\s*DMARC1\s*(?:;|$)",s,re.I)]
        if len(matches)>1: return "multiple"
        if not matches: return "missing"
        return "published" if tags(matches[0]).get("p","").lower() in ("reject","quarantine","none") else "invalid"
    def dkim(v):
        matches=[tags(s) for s in v if "p" in tags(s)]
        if len(matches)>1: return "multiple"
        if not matches: return "missing"
        t=matches[0]
        if t.get("v","DKIM1").upper()!="DKIM1": return "invalid"
        return "published" if t["p"] else "revoked"
    mx=inspect(domain,"MX")
    targets=[val.split(" ",1)[-1] for val in mx.values]
    m="null_mx" if targets==["."] else "invalid" if "." in targets else "published" if targets else mx.state
    return {"mx":{"status":m},"spf":txt(domain,spf),
        "dkim":txt(selector+"._domainkey."+domain,dkim) if selector else {"status":"selector_required"},
        "dmarc":txt("_dmarc."+domain,dmarc)}

def observe(store,pid,row,resolver):
    import hmac
    a=resolver.read(row["txt_name"],"TXT",authoritative=True)
    if a.state not in ("found","missing"): return "unavailable",row
    exact=any(s.isascii() and hmac.compare_digest(row["txt_value"],s) for s in a.values)
    state="verified" if exact else "not_found" if a.state=="missing" else "mismatch"
    return state,store.observe_domain(pid,row["domain"],row["txt_value"],exact)

def check_domain(store,pid,name,selector,resolver_factory):
    d=_domain(name); selector=selector_name(selector)
    if len("_growthsent."+d)>253 or (selector and len(selector+"._domainkey."+d)>253): raise ValueError("DNS name too long")
    # No DNS traffic until authorization and this project's existing challenge are established.
    row=next((r for r in store.list_domains(pid) if r["domain"]==d),None)
    if row is None: raise KeyError("Domain not found")
    with check_budget(pid):
        resolver=resolver_factory()
        state,row=observe(store,pid,row,resolver)
        reports=record_report(resolver,d,selector)
    return {"domain":row,"ownership":state,"dns":reports,"provider_routing_verified":False}

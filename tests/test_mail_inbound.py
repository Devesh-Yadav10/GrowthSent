"""Inbound entry points: synthetic MIME and a real localhost SMTP conversation."""
import asyncio
from email.message import EmailMessage
from email import policy
import smtplib
from tempfile import TemporaryDirectory
import unittest

from growthsent_workspace.mail_inbound import ingest, InvalidMail, MailTooLarge, MAX_BYTES, start_listener


class MemoryStore:
    def __init__(self):
        self.deliveries = []

    def resolve(self, address):
        return "inbox" if address == "bugs@tenant.test" else None

    def deliver_inbound(self, **kw):
        if any(not self.resolve(a) for a in kw["rcpt_to"]):
            raise KeyError("recipient unavailable")
        self.deliveries.append(kw)
        return {"count": 1, "messages": [{"id": "sample"}]}


def sample():
    message = EmailMessage()
    message["From"] = "Visitor <visitor@external.test>"
    message["To"] = "header-only@different.test"
    message["Subject"] = "Monthly receipts"
    message["X-Spam-Flag"] = "YES"
    message["Authentication-Results"] = "test; dkim=pass"
    message["Message-ID"] = "<sample@external.test>"
    message.set_content("Please review this receipt.\n.leading period")
    message.add_alternative("<strong>HTML version</strong>",subtype="html")
    message.add_attachment(b"demo document", maintype="application", subtype="octet-stream",
                           filename="../file.txt")
    return message


class InboundTests(unittest.TestCase):
    def test_mime_and_authoritative_envelope(self):
        store = MemoryStore()
        content = sample().as_bytes(policy=policy.SMTP)
        inputs = dict(envelope_from="bounce@external.test",rcpt_to=["BUGS@tenant.test"],raw=content)
        self.assertEqual(ingest(store, **inputs)["count"],1)
        k = store.deliveries[-1]
        self.assertEqual(k["rcpt_to"], ["bugs@tenant.test"])
        self.assertEqual(k["envelope_from"],"bounce@external.test")
        self.assertEqual(k["parsed"]["from_addr"], "visitor@external.test")
        self.assertEqual(k["parsed"]["to"], ["header-only@different.test"])
        self.assertEqual(k["parsed"]["message_id"], "<sample@external.test>")
        self.assertFalse(k["spam"])
        self.assertEqual(k["parsed"]["auth_verdict"],"unknown")
        self.assertIn("review this receipt", k["parsed"]["text"])
        self.assertNotIn("HTML version", k["parsed"]["text"])
        self.assertEqual(k["parsed"]["attachments"],[
            {"filename":"file.txt","content_type":"application/octet-stream","data":b"demo document"}])
        ingest(store, **inputs, spam=True, auth_verdict="fail")
        self.assertEqual(store.deliveries[-1]["delivery_key"], k["delivery_key"])
        self.assertTrue(store.deliveries[-1]["spam"])
        self.assertEqual(store.deliveries[-1]["parsed"]["auth_verdict"], "fail")

    def test_html_only_plain_preview(self):
        store = MemoryStore()
        m = EmailMessage()
        m["From"] = "trader@external.test"
        m.set_content("<style>.thing{color: blue}</style><p>Hi &amp; hello</p>", subtype="html")
        ingest(store, rcpt_to=["bugs@tenant.test"], envelope_from="",raw=m.as_bytes())
        parsed = store.deliveries[0]["parsed"]
        self.assertEqual(parsed["text"],"Hi & hello")
        self.assertEqual(parsed["html"],"")

    def test_html_only_table_preview_separates_cells_and_rows(self):
        store = MemoryStore()
        message = EmailMessage()
        message["From"] = "trader@external.test"
        message.set_content(
            "<table><tr><th>Name</th><th>Plan</th></tr>"
            "<tr><td>Ada</td><td> Pro</td></tr></table><p>Thanks</p>",
            subtype="html",
        )
        ingest(store, rcpt_to=["bugs@tenant.test"], envelope_from="",
               raw=message.as_bytes(policy=policy.SMTP))
        parsed = store.deliveries[0]["parsed"]
        self.assertEqual(parsed["text"], "Name Plan\n\nAda Pro\n\nThanks")

    def test_blank_plain_alternative_uses_html_preview(self):
        cases = [
            ("empty plain text", "", "<p>Hello from support</p>", "Hello from support"),
            ("whitespace-only plain text", " \t\n", "<p>Hello from support</p>", "Hello from support"),
            ("nonblank plain text takes precedence", "Plain text takes precedence",
             "<p>Hello from support</p>", "Plain text takes precedence"),
            ("both alternatives blank", "", "<p> </p>", ""),
        ]
        for label, plain, html, expected in cases:
            with self.subTest(case=label):
                store = MemoryStore()
                message = EmailMessage()
                message["From"] = "trader@external.test"
                message.set_content(plain)
                message.add_alternative(html, subtype="html")
                ingest(store, rcpt_to=["bugs@tenant.test"], envelope_from="",
                       raw=message.as_bytes(policy=policy.SMTP))
                parsed = store.deliveries[0]["parsed"]
                self.assertEqual(parsed["text"].strip(), expected)
                self.assertEqual(parsed["html"], "")

    def test_size_and_malformed_rejected(self):
        store = MemoryStore()
        for raw, err in [(b"mail without headers",InvalidMail),(b"x"*(MAX_BYTES+1),MailTooLarge)]:
            with self.assertRaises(err):
                ingest(store,rcpt_to=["bugs@tenant.test"],envelope_from="",raw=raw)
        self.assertEqual(store.deliveries,[])

    def test_message_body_not_routing(self):
        store = MemoryStore()
        with self.assertRaises(KeyError):
            ingest(store,rcpt_to=["other@different.test"],envelope_from="",raw=sample().as_bytes())
        self.assertFalse(store.deliveries)

    def test_persistent_verified_alias_replay(self):
        from growthsent_workspace.mail_store import MailStore
        with TemporaryDirectory() as root:
            from growthsent_workspace.storage import initialize
            initialize(root)
            store = MailStore(root)
            for p,d in [("a","alpha.test"),("b","beta.test")]:
                setup = store.create_domain(p,d)
                with self.assertRaises(ValueError):
                    store.create_mailbox(p,"team@"+d)
                store.verify_domain(p,d,setup["txt_value"])  # trusted test fixture
                store.create_mailbox(p,"team@"+d)
            store.create_alias("a","bug@alpha.test","team@alpha.test")
            raw = sample().as_bytes(policy=policy.SMTP)
            kw = dict(envelope_from="",raw=raw,spam=True,auth_verdict="neutral",delivery_id="fixture:receipt-1")
            with self.assertRaises(KeyError):
                ingest(store,rcpt_to=["bug@alpha.test","missing@alpha.test"],**kw)
            self.assertFalse(store.list_messages("a",folder="spam"))
            recipients = ["team@alpha.test","bug@alpha.test","team@beta.test"]
            first = ingest(store,rcpt_to=recipients,**kw)
            self.assertEqual(first["count"],2)
            reopened = MailStore(root)
            again = ingest(reopened,rcpt_to=recipients,**kw)
            self.assertTrue(all(row["duplicate"] for row in again["messages"]))
            one, = reopened.list_messages("a",folder="spam")
            other, = reopened.list_messages("b",folder="spam")
            self.assertEqual(one["auth_verdict"],"neutral")
            self.assertEqual(set(one["envelope_to"]),set(recipients[:-1]))
            self.assertEqual(other["envelope_to"],[recipients[-1]])
            self.assertEqual(reopened.get_raw("a",one["id"]),raw)
            self.assertEqual(reopened.get_attachment("a",one["id"],0)["data"],b"demo document")
            with self.assertRaises(KeyError):
                reopened.get_raw("b",one["id"])

    def test_mime_structure_limits(self):
        store = MemoryStore()
        msg = EmailMessage()
        msg.set_content("brief")
        for n in range(31):
            msg.add_attachment(b"x",maintype="text",subtype="plain",filename=f"{n}.txt")
        with self.assertRaises(MailTooLarge):
            ingest(store,rcpt_to=["bugs@tenant.test"],envelope_from="",raw=msg.as_bytes())
        self.assertEqual(store.deliveries,[])

    def test_local_smtp_protocol(self):
        store = MemoryStore()
        async def scenario():
            async with await start_listener(store,0) as server:
                address, port = server.sockets[0].getsockname()
                self.assertEqual(address,"127.0.0.1")
                def client():
                    with smtplib.SMTP(address,port,timeout=2) as smtp:
                        self.assertEqual(smtp.ehlo()[0],250)
                        self.assertEqual(smtp.mail("visitor@external.test")[0],250)
                        self.assertEqual(smtp.rcpt("unknown@other.test")[0],550)
                        self.assertEqual(smtp.rset()[0],250)
                        self.assertFalse(smtp.send_message(sample(),to_addrs=["bugs@tenant.test"]))
                await asyncio.to_thread(client)
        asyncio.run(scenario())
        self.assertEqual(len(store.deliveries),1)
        self.assertIn(".leading period",store.deliveries[0]["parsed"]["text"])

if __name__ == "__main__":
    unittest.main()

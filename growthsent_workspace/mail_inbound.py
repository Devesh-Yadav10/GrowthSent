"""Local SMTP receiving adapter and provider-neutral, envelope-routed MIME ingestion.

Never fetches message resources, sends email, contacts DNS, or trusts inbound
headers for routing, spam or authentication. The listener is a loopback test
transport, not an Internet-facing MTA. In production use a trusted receiving
MTA/provider, verified envelope metadata and an authenticated internal adapter.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import re
import sqlite3
from email import policy
from email.message import EmailMessage
from email.feedparser import BytesFeedParser
from . import mail_content_policy as content_policy
from email.utils import getaddresses
from html.parser import HTMLParser
from pathlib import Path

MAX_BYTES = 5 * 1024 * 1024
MAX_PARTS = 120
MAX_DEPTH = 18
MAX_ATTACHMENTS = 30
MAX_TEXT = 256 * 1024
MAX_RECIPIENTS = 32
MAX_SESSION_SECONDS = 180
_HEADER = re.compile(r"[^\x00-\x1F\x7F]+")
_ADDR = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^`_{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^`_{|}~-]+)*@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_ID = re.compile(r"<[^<>\x00-\x20\x7f]{1,250}>")
_DROP = {"script","style","head","template","iframe","object","svg","noscript"}
_BLOCK = {"p","br","li","tr","div","blockquote","h1","h2","h3","h4"}
_CELL = {"td","th"}


class InvalidMail(ValueError):
    """Permanently invalid or unsupported message/envelope."""


class MailTooLarge(InvalidMail):
    """Resource limit exceeded, not a transient SMTP failure."""


class _PlainHTML(HTMLParser):
    """Produce plain text only. Never render HTML or fetch linked content."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.out = []
        self.cell_separator_pending = False

    def handle_starttag(self, tag, attrs):
        if tag in _DROP:
            self.hidden.append(tag)
        if tag in _BLOCK and not self.hidden:
            self.cell_separator_pending = False
            self.out.append("\n")
        elif tag in _CELL and not self.hidden:
            self.cell_separator_pending = bool(
                self.out and self.out[-1] and not self.out[-1][-1].isspace()
            )

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if tag in _BLOCK and not self.hidden:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            if self.cell_separator_pending and data:
                if not data[0].isspace():
                    self.out.append(" ")
                self.cell_separator_pending = False
            self.out.append(data)


def _header(value, limit=1024):
    return " ".join(_HEADER.findall(str(value or "")))[:limit].strip()


def _address(value, allow_empty=False):
    if not isinstance(value, str):
        raise InvalidMail("Expected an envelope address")
    if allow_empty and value == "":
        return value
    if (not value.isascii() or len(value) > 254 or
        not _ADDR.fullmatch(value) or len(value.split("@")[0]) > 64):
        raise InvalidMail("Invalid or unsupported envelope address")
    return value.lower()


def _decode_text(data, charset):
    try:
        return data[:MAX_TEXT * 4].decode(charset or "utf-8", errors="replace")[:MAX_TEXT]
    except (LookupError, UnicodeError, TypeError):
        return data[:MAX_TEXT * 4].decode("utf-8", errors="replace")[:MAX_TEXT]


MAX_PART_HEADER_BYTES = 64 * 1024
MAX_ALL_HEADER_BYTES = 256 * 1024
MAX_HEADER_LINES = 512
MAX_HEADER_LINE_BYTES = 8192


class _BoundedParser(BytesFeedParser):
    """CPython email parser hooks: reject deep trees before constructing children."""
    def __init__(self):
        super().__init__(_factory=EmailMessage, policy=policy.default)
        self.part_count = self.header_bytes = 0

    def _new_message(self):
        self.part_count += 1
        if self.part_count > MAX_PARTS or len(self._msgstack) > MAX_DEPTH:
            raise MailTooLarge("MIME part or nesting limit exceeded")
        return super()._new_message()

    def _parse_headers(self, lines):
        # BytesFeedParser maps every byte to one char via ASCII/surrogateescape.
        size = sum(map(len, lines))
        self.header_bytes += size
        if (len(lines) > MAX_HEADER_LINES or size > MAX_PART_HEADER_BYTES
                or self.header_bytes > MAX_ALL_HEADER_BYTES
                or any(len(line) > MAX_HEADER_LINE_BYTES for line in lines)):
            raise MailTooLarge("Message headers exceed mailbox limits")
        return super()._parse_headers(lines)


def _parse(raw):
    if len(raw) > MAX_BYTES:
        raise MailTooLarge("Message too large")
    parser = _BoundedParser()
    parser.feed(raw)
    message = parser.close()
    if not message.keys() or message.defects:
        raise InvalidMail("Malformed message headers or MIME structure")
    plain, html_text, attachments = [], [], []
    stack = [(message, 0)]
    parts = 0
    while stack:
        part, depth = stack.pop()
        parts += 1
        if depth > MAX_DEPTH or parts > MAX_PARTS:
            raise MailTooLarge("Too many MIME parts or nesting levels")
        if part.defects:
            raise InvalidMail("Malformed MIME part")
        filename = part.get_filename()
        media = part.get_content_type()
        # Encapsulated messages are attachments, not extra sender headers/body.
        if media == "message/rfc822" and part.is_multipart():
            data = b"\r\n".join(x.as_bytes(policy=policy.SMTP) for x in part.get_payload())
            filename = filename or "attached-message.eml"
        elif part.is_multipart() and (filename or part.get_content_disposition() == "attachment" or media.startswith("message/")):
            data = part.as_bytes(policy=policy.SMTP)
            filename = filename or "attached-content"
        elif part.is_multipart():
            stack.extend((child, depth + 1) for child in reversed(list(part.iter_parts())))
            continue
        else:
            data = part.get_payload(decode=True) or b""
        # The email package reports some transfer defects only during decoding.
        if part.defects:
            raise InvalidMail("Malformed transfer encoding")
        if len(data) > MAX_BYTES:
            raise MailTooLarge("Part too large")
        if filename or part.get_content_disposition() == "attachment" or media not in ("text/plain", "text/html"):
            if len(attachments) >= MAX_ATTACHMENTS:
                raise MailTooLarge("Too many attachments")
            basename = content_policy.stored_name(filename, media)
            attachments.append(dict(filename=basename, content_type=_header(media, 127),
                                    data=data))
        else:
            text = _decode_text(data, part.get_content_charset()).replace("\x00", "")
            if media == "text/plain":
                plain.append(text)
            else:
                parser = _PlainHTML()
                parser.feed(text)
                parser.close()
                html_text.append("".join(parser.out).strip())
    def ids(field):
        return _ID.findall(str(message.get(field, ""))[:32768])
    def addrs(field):
        # Metadata for display only; never an authorization or envelope source.
        headers = [_header(h, 16384) for h in message.get_all(field, [])[:32]]
        return [_header(addr, 254) for _, addr in getaddresses(headers) if addr][:100]
    def reply_address():
        # Composer suggestion only, never delivery/authentication evidence. Respect
        # supported mailbox syntax and validate the full address without truncation.
        for header in message.get_all("Reply-To", [])[:4]:
            for candidate in getattr(header, "addresses", ())[:32]:
                try:
                    return _address(candidate.addr_spec)
                except InvalidMail:
                    continue
        return ""
    return {
        "subject": _header(message.get("subject"), 998), "from_addr": next(iter(addrs("from")), ""),
        "to": addrs("to"), "cc": addrs("cc"), "reply_to": reply_address(), "sent_at": _header(message.get("date"), 128),
        "message_id": next(iter(ids("message-id")), ""),
        "in_reply_to": next(iter(ids("in-reply-to")), ""), "references": ids("references")[-64:],
        "text": "\n".join(plain if any(part.strip() for part in plain) else html_text)[:MAX_TEXT], "html": "",
        "attachments": attachments,
    }


def ingest(store, *, rcpt_to, envelope_from, raw, delivery_id=None, spam=False, auth_verdict="unknown"):
    """Ingest bytes with externally supplied trusted envelope and verdict.

    delivery_id, when present, should be a stable, provider-namespaced ID.
    No provider credentials are needed. Route all envelope recipients atomically
    through the store, never To/Cc/Bcc. SMTP itself supplies no auth verdict.
    """
    if not isinstance(raw, bytes) or not raw:
        raise InvalidMail("Expected a non-empty raw message")
    if len(raw) > MAX_BYTES:
        raise MailTooLarge("Message too large")
    if (not isinstance(rcpt_to, (list, tuple)) or not 1 <= len(rcpt_to) <= MAX_RECIPIENTS or
        not isinstance(spam, bool) or auth_verdict not in ("unknown","pass","fail","neutral")):
        raise InvalidMail("Invalid envelope or delivery metadata")
    recipients = list(dict.fromkeys(_address(x) for x in rcpt_to))
    sender = _address(envelope_from, allow_empty=True)
    if delivery_id is not None and (not isinstance(delivery_id,str) or not 1 <= len(delivery_id) <= 250 or _header(delivery_id) != delivery_id):
        raise InvalidMail("Invalid delivery ID")
    try:
        parsed = _parse(raw)
    except (TypeError, ValueError, UnicodeError, IndexError, KeyError, RecursionError, AssertionError) as exc:
        if isinstance(exc, InvalidMail):
            raise
        raise InvalidMail("Malformed message") from exc
    parsed["auth_verdict"] = auth_verdict
    key = hashlib.sha256((b"id:" + delivery_id.encode()) if delivery_id else
                         (b"smtp:" + sender.encode() + b"\0" + raw)).hexdigest()
    return store.deliver_inbound(rcpt_to=recipients, envelope_from=sender, raw=raw, parsed=parsed,
                                 delivery_key=key, spam=spam or any(
                                     content_policy.blocked(a["filename"], a["content_type"])
                                     for a in parsed["attachments"]))


async def start_listener(store, port=8025):
    """Return a started asyncio.Server, bound only to IPv4 loopback. port=0 picks a free port."""
    count = 0
    async def handle(reader, writer):
        nonlocal count
        if count >= 8:
            writer.close()
            return
        count += 1
        async def send(s):
            writer.write(s.encode("ascii") + b"\r\n")
            await writer.drain()
        async def line(maxlen):
            data = await asyncio.wait_for(reader.readline(), 30)
            if not data:
                raise EOFError()
            if len(data) > maxlen or not data.endswith(b"\r\n"):
                raise InvalidMail("Invalid SMTP line")
            return data[:-2]
        async def session():
            await send("220 growthsent.local ESMTP local development receiver")
            greeted, sender, rcpts = False, None, []
            while True:
                cmd = (await line(512)).decode("ascii", errors="strict")
                verb, _, arg = cmd.partition(" ")
                verb = verb.upper()
                if verb in ("HELO","EHLO") and arg:
                    greeted, sender, rcpts = True, None, []
                    if verb == "EHLO":
                        await send("250-growthsent.local")
                        await send("250-8BITMIME")
                        await send(f"250 SIZE {MAX_BYTES}")
                    else:
                        await send("250 growthsent.local")
                elif verb == "QUIT":
                    await send("221 goodbye")
                    return
                elif verb == "NOOP":
                    await send("250 OK")
                elif verb == "RSET":
                    sender, rcpts = None, []
                    await send("250 reset")
                elif verb == "MAIL":
                    if not greeted or sender is not None:
                        await send("503 HELO/EHLO or RSET required")
                        continue
                    match = re.fullmatch(r"FROM:<([^<>]*)>((?: [^ ]+)*)", arg, re.I)
                    if not match:
                        await send("501 invalid MAIL FROM")
                        continue
                    try:
                        candidate = _address(match[1], allow_empty=True)
                        opts = match[2].upper().split()
                        for opt in opts:
                            if opt in ("BODY=7BIT","BODY=8BITMIME"):
                                continue
                            if opt.startswith("SIZE=") and opt[5:].isdigit():
                                if int(opt[5:]) > MAX_BYTES:
                                    raise MailTooLarge()
                                continue
                            raise InvalidMail()
                    except MailTooLarge:
                        await send("552 message too large")
                    except ValueError:
                        await send("501 invalid or unsupported MAIL parameter")
                    else:
                        sender, rcpts = candidate, []
                        await send("250 sender accepted")
                elif verb == "RCPT":
                    if sender is None:
                        await send("503 MAIL FROM required")
                        continue
                    match = re.fullmatch(r"TO:<([^<>]+)>",arg,re.I)
                    try:
                        if not match:
                            raise InvalidMail()
                        address = _address(match[1])
                    except InvalidMail:
                        await send("501 invalid RCPT TO")
                        continue
                    if len(rcpts) >= MAX_RECIPIENTS:
                        await send("452 too many recipients")
                    elif not await asyncio.to_thread(store.resolve, address):
                        await send("550 recipient not hosted here")
                    else:
                        if address not in rcpts:
                            rcpts.append(address)
                        await send("250 recipient accepted")
                elif verb == "DATA" and not arg:
                    if not rcpts:
                        await send("503 accepted recipient required")
                        continue
                    await send("354 send message ending with CRLF dot CRLF")
                    raw = bytearray()
                    while True:
                        chunk = await line(1001)
                        if chunk == b".":
                            break
                        if chunk.startswith(b"."):
                            chunk = chunk[1:]
                        if len(raw) + len(chunk) + 2 > MAX_BYTES:
                            await send("552 message too large; connection closing")
                            return
                        raw.extend(chunk + b"\r\n")
                    try:
                        await asyncio.to_thread(ingest, store, rcpt_to=rcpts, envelope_from=sender, raw=bytes(raw))
                    except KeyError:
                        await send("550 recipient unavailable")
                    except MailTooLarge:
                        await send("552 message exceeds supported size or complexity")
                    except InvalidMail:
                        await send("554 malformed message")
                    except ValueError:
                        # Store rejected a full mailbox, invalid metadata, or a conflicting receipt.
                        await send("552 mailbox or message limits exceeded")
                    except (sqlite3.Error, OSError, RuntimeError):
                        await send("451 local storage unavailable")
                    else:
                        await send("250 message stored")
                    sender, rcpts = None, []
                else:
                    await send("502 unsupported command")
        try:
            await asyncio.wait_for(session(), MAX_SESSION_SECONDS)
        except (EOFError, TimeoutError, ConnectionError, ValueError, sqlite3.Error, OSError):
            pass
        finally:
            writer.close()
            count -= 1
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError):
                pass
    return await asyncio.start_server(handle, "127.0.0.1", port, limit=1024)


def main(argv=None):
    p = argparse.ArgumentParser(description="Loopback-only GrowthSent development SMTP receiver (no relay).")
    p.add_argument("--data-dir", "--data", type=Path, required=True)
    p.add_argument("--port", type=int, default=8025)
    args = p.parse_args(argv)
    from .mail_store import MailStore
    from .recovery import lease
    with lease(args.data_dir):
        store = MailStore(args.data_dir)
        async def run():
            async with await start_listener(store, args.port) as server:
                print(f"GrowthSent local SMTP receiver: {server.sockets[0].getsockname()}", flush=True)
                await server.serve_forever()
        try:
            asyncio.run(run())
        except KeyboardInterrupt:
            pass
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

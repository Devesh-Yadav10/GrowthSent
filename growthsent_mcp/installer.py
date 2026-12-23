"""Preview and apply one bounded, local GrowthSent embed. No repository code runs."""
from __future__ import annotations

import difflib
import hashlib
import html
import json
import os
import re
import secrets
import stat
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from .scanner import scan


_LIMIT = 512 * 1024
_DIR = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_NEXT = re.compile(r"(?:src/)?app/layout\.(?:jsx?|tsx?)\Z")
_MARK = re.compile(r"\bdata-growthsent\b", re.I)


def _embed_url(value: str) -> str:
    if (not isinstance(value, str) or not value or len(value) > 2048
            or not value.isascii() or re.search(r'[\x00-\x20\x7f\\?#]', value)):
        raise ValueError("Use an absolute HTTPS service URL (HTTP is allowed on loopback).")
    u = urlsplit(value)
    host = u.hostname or ""
    port = u.port  # urlsplit rejects malformed ports here
    local = host in {"localhost", "127.0.0.1", "::1"}
    if not host or u.username is not None or u.password is not None or (
        u.scheme != "https" and not (u.scheme == "http" and local)
    ):
        raise ValueError("The service needs HTTPS; HTTP is permitted only on loopback.")
    if not (re.fullmatch(r"[A-Za-z0-9.-]+", host) or
            (":" in host and re.fullmatch(r"[0-9A-Fa-f:]+", host))):
        raise ValueError("Unsupported service hostname.")
    prefix = "" if u.path in ("", "/") else u.path
    # Only dashboard-generated project IDs may scope an install. Never accept
    # arbitrary script paths, encoded separators, query strings or fragments.
    if prefix and not re.fullmatch(r"/p/(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})", prefix):
        raise ValueError("Use a service origin or its exact /p/<project-id> install URL.")
    # Rebuild rather than reusing an untrusted authority or URL suffix.
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    return f"{u.scheme}://{authority}{prefix}/embed.js"


def _check_platform():
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("Automatic source editing requires a POSIX checkout (Linux/macOS/WSL).")


@contextmanager
def _directory(path: Path):
    """Open the whole path by directory descriptor, rejecting symlinks at every level."""
    _check_platform()
    path = Path(path).absolute()
    if ".." in path.parts:
        raise ValueError("Use a checkout path without '..'.")
    fd = os.open(path.anchor, _DIR)
    try:
        for part in path.parts[1:]:
            new = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = new
        yield fd
    finally:
        os.close(fd)


def _version(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_mtime_ns, st.st_ctime_ns, st.st_size)


def _read(fd, name):
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as inp:
        st = os.fstat(inp.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > _LIMIT:
            raise ValueError("The install target must be one regular, unlinked file under 512 KiB.")
        raw = inp.read(_LIMIT + 1)
        if len(raw) > _LIMIT or b"\0" in raw or _version(st) != _version(os.fstat(inp.fileno())):
            raise ValueError("The install target is binary, too large, or changing.")
        return raw.decode("utf-8"), st


class _BodyParser(HTMLParser):
    """Find a document body boundary, ignoring comments, script/style text, and attributes."""
    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.lines = [0] + [m.end() for m in re.finditer("\n", source)]
        self.opened = []
        self.closed = []
        self.nested = 0

    def _source_offset(self):
        row, column = self.getpos()
        return self.lines[row - 1] + column

    def handle_starttag(self, tag, attrs):
        if tag in {"template", "svg", "math", "textarea", "title", "noscript"}:
            self.nested += 1
        if tag == "body" and not self.nested:
            self.opened.append(self._source_offset())

    def handle_endtag(self, tag):
        if tag in {"template", "svg", "math", "textarea", "title", "noscript"}:
            self.nested = max(0, self.nested - 1)
        if tag == "body" and not self.nested:
            self.closed.append(self._source_offset())


# Mask comments and JS string literals so an example string is never an install target.
_JS_TEXT = re.compile(r"""//[^\r\n]*|/\*[\s\S]*?\*/|'(?:\\[\s\S]|[^'\\])*'|"(?:\\[\s\S]|[^"\\])*"|`(?:\\[\s\S]|[^`\\])*`""")


def _bounds(source, framework):
    if framework == "static":
        parser = _BodyParser(source)
        parser.feed(source)
        parser.close()
        opens, closes = parser.opened, parser.closed
    else:
        clean = _JS_TEXT.sub(lambda m: " " * len(m[0]), source)
        def hits(regex):
            return [m.start() for m in re.finditer(regex, clean)]
        opens, closes = hits(r"<body(?=[\s>])"), hits(r"</body\s*>")
        outer, end = hits(r"<html(?=[\s>])"), hits(r"</html\s*>")
        if (len(outer) != 1 or len(end) != 1 or len(opens) != 1 or len(closes) != 1
                or not (outer[0] < opens[0] < closes[0] < end[0])):
            raise ValueError("No single literal <html>/<body> root layout. No edits made.")
    if len(opens) != 1 or len(closes) != 1 or opens[0] >= closes[0]:
        raise ValueError("Expected exactly one explicit <body>...</body>. No edits made.")
    return opens[0], closes[0]


def _tag(result, url, mode):
    config = {"spaces": result["spaces"], "rules": result["rules"]}
    if mode == "overlay_and_page":
        config["mode"] = mode
    payload = json.dumps(config, separators=(",", ":"), ensure_ascii=True)
    if len(payload) > 64 * 1024:
        raise ValueError("Route configuration is too large for an embedded widget.")
    if result["framework"] == "static":
        return ('<script defer referrerpolicy="no-referrer" data-growthsent="1" data-config="' + html.escape(payload, quote=True)
                + '" src="' + html.escape(url, quote=True) + '"></script>')
    quoted = json.dumps(payload).replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    return ('<script defer referrerPolicy="no-referrer" data-growthsent="1" data-config={' + quoted
            + '} src={' + json.dumps(url) + '} />')


def _owned(source, url, framework, opening, closing):
    """Recognize only canonical generated markup, including an older route catalogue."""
    if len(list(_MARK.finditer(source)))!=1 or source.count(url)!=1:
        return None
    start=source.rfind("<script ",opening,closing)
    if start<opening:return None
    tag=source[start:closing].rstrip()
    if len(tag)>440*1024:return None
    try:
        if framework=="static":
            prefix='<script defer referrerpolicy="no-referrer" data-growthsent="1" data-config="'
            tail='" src="'+html.escape(url,quote=True)+'"></script>'
            if not tag.startswith(prefix) or not tag.endswith(tail):return None
            cfg=json.loads(html.unescape(tag[len(prefix):-len(tail)]))
        else:
            prefix='<script defer referrerPolicy="no-referrer" data-growthsent="1" data-config={'
            tail='} src={'+json.dumps(url)+'} />'
            if not tag.startswith(prefix) or not tag.endswith(tail):return None
            cfg=json.loads(json.loads(tag[len(prefix):-len(tail)]))
        if not isinstance(cfg,dict) or not {"spaces","rules"}<=cfg.keys()<= {"spaces","rules","mode"}:return None
        mode=cfg.get("mode","overlay")
        if mode not in {"overlay","overlay_and_page"}:return None
        if not isinstance(cfg["spaces"],list) or not isinstance(cfg["rules"],list):return None
        if any(x not in ("general","bugs","billing","privacy","apps") for x in cfg["spaces"]):return None
        if len(cfg["rules"])>258 or any(not isinstance(r,dict) or set(r)!={"prefix","space"} or
                r["space"] not in cfg["spaces"] or not isinstance(r["prefix"],str) or
                not re.fullmatch(r"/(?:[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*)?",r["prefix"]) for r in cfg["rules"]):return None
        generated=_tag({"framework":framework,**cfg},url,mode)
        if tag==generated:return start,tag
    except (TypeError,ValueError,UnicodeError,RecursionError):
        pass
    return None


def _removed(source,url,framework):
    opening,closing=_bounds(source,framework)
    if not _MARK.search(source) and url not in source:return source
    owned=_owned(source,url,framework,opening,closing)
    if not owned:raise ValueError("Cannot safely remove a modified or ambiguous embed; no edits made.")
    start,tag=owned;end=start+len(tag)
    newline="\r\n" if source.startswith("\r\n",end) else "\n"
    line=source.rfind("\n",0,start)+1
    prefix=source[line:start]
    if source.startswith(newline,end) and not prefix.strip():
        if prefix: return source[:line]+source[end+len(newline):]
        if line>=len(newline) and source[line-len(newline):line]==newline:
            return source[:line-len(newline)]+source[end+len(newline):]
    # An operator may have formatted surrounding whitespace. Only remove exact tag.
    return source[:start]+source[end:]


def _patched(source, tag, previous_tag, url, framework):
    opening, closing = _bounds(source, framework)
    marks = list(_MARK.finditer(source))
    if marks or url in source:
        if (len(marks) == 1 and source.count(tag) == 1 and source.count(url) == 1 and
                source[opening:closing].rstrip().endswith(tag)):
            return source
        if (len(marks) == 1 and source.count(previous_tag) == 1 and source.count(url) == 1 and
                source[opening:closing].rstrip().endswith(previous_tag)):
            return source.replace(previous_tag, tag, 1)
        owned=_owned(source,url,framework,opening,closing)
        if owned:
            start,old_tag=owned
            return source[:start]+tag+source[start+len(old_tag):]
        raise ValueError("Existing GrowthSent embed differs or is ambiguous. Review it manually; no edits made.")
    newline = "\r\n" if "\r\n" in source else "\n"
    line = source.rfind("\n", 0, closing) + 1
    prefix = source[line:closing]
    if prefix.strip() == "":
        unit = "\t" if "\t" in prefix else "  "
        return source[:line] + prefix + unit + tag + newline + source[line:]
    return source[:closing] + newline + tag + newline + source[closing:]


def _prepare(root, service_url, mode, support_origin, *, remove=False):
    if mode not in {"overlay", "overlay_and_page"} or (mode == "overlay_and_page") != bool(support_origin):
        raise ValueError("Choose overlay, or overlay_and_page with a registered support origin.")
    _check_platform()
    root = Path(root).absolute()
    url = _embed_url(service_url)
    with _directory(root):
        result = dict(scan(root))
    target = result["target"]
    if not ((result["framework"] == "static" and target == "index.html") or
            (result["framework"] == "next-app" and isinstance(target, str) and _NEXT.fullmatch(target))):
        raise ValueError("Unsupported install target; no edits made.")
    path = root / target
    with _directory(path.parent) as parent:
        before, st = _read(parent, path.name)
    other = "overlay" if mode == "overlay_and_page" else "overlay_and_page"
    after = _removed(before,url,result["framework"]) if remove else _patched(before, _tag(result, url, mode), _tag(result, url, other), url, result["framework"])
    if len(after.encode()) > _LIMIT:
        raise ValueError("Patched file would exceed the edit limit.")
    binding = json.dumps([str(root), result, url, before, "remove" if remove else mode, support_origin], ensure_ascii=True,
                         separators=(",", ":"), sort_keys=True).encode()
    lines = difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                 f"a/{target}", f"b/{target}", n=1)
    diff = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                   for line in lines)
    plan = {**result, "fingerprint": hashlib.sha256(binding).hexdigest(), "diff": diff,
            "changed": before != after, "mode": mode, "support_origin": support_origin}
    if remove: plan["operation"]="remove"
    else: plan["requirements"]={"host_csp":{"script-src":urlsplit(url).scheme+"://"+urlsplit(url).netloc,
                                           "frame-src":urlsplit(url).scheme+"://"+urlsplit(url).netloc,
                                           "style-src":urlsplit(url).scheme+"://"+urlsplit(url).netloc},
                                "coverage":"Shared App Router root layout" if result["framework"]=="next-app" else "Selected index document and client-side routes only",
                                "deploy":"Rebuild/deploy the founder site after review. The MCP never changes DNS, CSP, or deployment."}
    return plan, path, before, after, st


def plan_install(root: Path, service_url: str, mode="overlay", support_origin=None) -> dict:
    """Read-only preview; the opaque fingerprint binds the source, routing and service."""
    return _prepare(root, service_url, mode, support_origin)[0]


def _apply(root: Path, service_url: str, expected_fingerprint: str, mode="overlay", support_origin=None, *, remove=False) -> dict:
    """Re-scan, verify the reviewed plan, then replace only that file on the same filesystem."""
    plan, path, before, after, old_st = _prepare(root, service_url, mode, support_origin,remove=remove)
    if not isinstance(expected_fingerprint, str) or expected_fingerprint != plan["fingerprint"]:
        raise ValueError("Stale or missing fingerprint. Preview the current plan before applying.")
    if not plan["changed"]:
        return {**plan, "applied": False}
    with _directory(path.parent) as parent:
        tmp = ".growthsent-install-" + secrets.token_hex(12)
        out = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        try:
            with os.fdopen(out, "wb") as f:
                f.write(after.encode("utf-8"))
                f.flush()
                os.fchmod(f.fileno(), stat.S_IMODE(old_st.st_mode) & 0o777)
                os.fsync(f.fileno())
            current, st = _read(parent, path.name)
            if current != before or _version(st) != _version(old_st):
                raise ValueError("Target changed during apply. Preview again; no edits made.")
            os.replace(tmp, path.name, src_dir_fd=parent, dst_dir_fd=parent)
        finally:
            try:
                os.unlink(tmp, dir_fd=parent)
            except FileNotFoundError:
                pass
    return {**plan, "applied": True}


def apply_install(root:Path, service_url:str,expected_fingerprint:str,mode="overlay",support_origin=None)->dict:
    return _apply(root,service_url,expected_fingerprint,mode,support_origin)


def plan_remove(root:Path,service_url:str)->dict:
    return _prepare(root,service_url,"overlay",None,remove=True)[0]


def apply_remove(root:Path,service_url:str,expected_fingerprint:str)->dict:
    return _apply(root,service_url,expected_fingerprint,remove=True)

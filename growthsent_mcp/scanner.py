"""Read-only, bounded discovery of GrowthSent installation points.

Only an explicitly selected project is inspected. Never import, evaluate or run
project code. Feature evidence is a real app-route *filename*, not a guess from
the contents of a CSS class, environment file, dependency or marketing link.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
import re
import stat
from pathlib import Path

from .html_body import body_bounds

_LIMIT_BYTES = 512 * 1024
_MAX_ENTRIES = 4096
_MAX_DEPTH = 12
_MAX_ROUTES = 256
_LAYOUTS = ("layout.tsx", "layout.jsx", "layout.js")
_PAGES = {"page.tsx", "page.jsx", "page.js"}
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z")
_GROUP = re.compile(r"\([A-Za-z0-9_-]{1,80}\)\Z")
_SKIP = {"node_modules", "vendor", "dist", "coverage", "build", "out", "api"}
_KINDS = {
    "billing": "billing", "invoices": "billing", "subscriptions": "billing",
    "privacy": "privacy", "privacy-policy": "privacy",
    "apps": "apps", "integrations": "apps", "connected-apps": "apps",
    "bugs": "bugs", "bug-report": "bugs", "report-a-bug": "bugs",
}
_SPACE_ORDER = ("general", "bugs", "billing", "privacy", "apps")


class ScanError(ValueError):
    """The repository does not have one safe, supported installation point."""


def _selected_root(root: Path) -> Path:
    path = Path(root)
    if not path.is_absolute() or ".." in path.parts:
        raise ScanError("Select the absolute path to one project root.")
    if path == Path(path.anchor):
        raise ScanError("Select a project directory, not the filesystem root.")
    try:
        if path != path.resolve(strict=True) or not path.is_dir():
            raise ScanError("Select a real project directory, not a symlink.")
    except (OSError, RuntimeError) as exc:
        raise ScanError("The selected project directory is unavailable.") from exc
    return path


@contextmanager
def _directory(path: Path):
    """Pin each directory by descriptor, including the project root's ancestors."""
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ScanError("Automatic discovery requires a POSIX checkout (Linux/macOS/WSL).")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for component in path.parts[1:]:
            new = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = new
        yield fd
    finally:
        os.close(fd)


def _file(root: Path, rel: Path) -> bool:
    """Check fixed entrypoint names, rejecting symlinked parents or files."""
    path = root / rel
    try:
        with _directory(path.parent) as fd:
            mode = os.stat(path.name, dir_fd=fd, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return False
    except NotADirectoryError:
        # macOS/Linux may use ENOTDIR, rather than ELOOP, for O_NOFOLLOW.
        if any((root / Path(*rel.parts[:i])).is_symlink() for i in range(1, len(rel.parts))):
            raise ScanError(f"Cannot use a symlinked installation path: {rel.as_posix()}")
        return False
    if not stat.S_ISREG(mode):
        raise ScanError(f"Installation target is not a regular file: {rel.as_posix()}")
    return True


def _entry_text(path: Path) -> str:
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    with _directory(path.parent) as parent:
        with os.fdopen(os.open(path.name, flags, dir_fd=parent), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _LIMIT_BYTES:
                raise ScanError("Installation entrypoint must be a small regular file, not a link.")
            data = stream.read(_LIMIT_BYTES + 1)
    if len(data) > _LIMIT_BYTES or b"\0" in data:
        raise ScanError("Installation entrypoint is binary or too large.")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ScanError("Installation entrypoint must be UTF-8 text.") from exc


def _next_routes(root: Path, app: Path) -> dict[str, tuple[str, str]]:
    seen = 0
    found: dict[str, tuple[str, str]] = {}
    stack = [(root / app, (), 0)]
    while stack:
        folder, segments, depth = stack.pop()
        with _directory(folder) as directory, os.scandir(directory) as entries:
            for entry in entries:
                seen += 1
                if seen > _MAX_ENTRIES:
                    raise ScanError("Route tree exceeds scan limit; select a narrower project root.")
                name = entry.name
                if name.startswith((".", "_", "@", "[")) or name in _SKIP or entry.is_symlink():
                    continue
                if name in _PAGES and entry.is_file(follow_symlinks=False):
                    if not segments:
                        continue
                    kind = _KINDS.get(segments[-1].lower())
                    if not kind:
                        continue
                    prefix = "/" + "/".join(segments)
                    rel = (folder / name).relative_to(root).as_posix()
                    if prefix in found:
                        raise ScanError(f"Ambiguous Next.js page files for {prefix}.")
                    if len(found) >= _MAX_ROUTES:
                        raise ScanError("Too many feature routes; select one application.")
                    found[prefix] = (kind, rel)
                elif entry.is_dir(follow_symlinks=False):
                    if _GROUP.fullmatch(name):
                        child_segments = segments
                    elif _SLUG.fullmatch(name):
                        child_segments = segments + (name,)
                    else:
                        continue
                    if depth >= _MAX_DEPTH:
                        raise ScanError("Route tree is deeper than the discovery limit.")
                    stack.append((folder / name, child_segments, depth + 1))
    return found


def scan(root: Path) -> dict:
    """Return the unique host target, spaces, URL-prefix rules and their evidence.

    Static HTML only mounts on its selected index. Do not claim other physical
    documents or hash links are routes. A Next root layout wraps every page;
    routing rules are most-specific-first, with a final general fallback.
    """
    root = _selected_root(root)
    choices = [
        ("next-app", Path(base) / name)
        for base in ("app", "src/app")
        for name in _LAYOUTS
        if _file(root, Path(base) / name)
    ]
    if _file(root, Path("index.html")):
        choices.append(("static", Path("index.html")))
    if not choices:
        raise ScanError("Unsupported project: select a Next App Router root layout or a site with index.html.")
    if len(choices) != 1:
        raise ScanError("Ambiguous entrypoints: select exactly one supported application.")
    framework, target = choices[0]
    text = _entry_text(root / target)
    if framework == "static":
        try:
            body_bounds(text)
        except ValueError as exc:
            raise ScanError(str(exc)) from exc
    elif text.count("</body>") != 1:
        raise ScanError("Entrypoint needs exactly one literal </body> for a safe widget insertion.")
    found = _next_routes(root, target.parent) if framework == "next-app" else {}
    active = {"general", "bugs"} | {kind for kind, _ in found.values()}
    rules = [{"prefix": prefix, "space": found[prefix][0]}
             for prefix in sorted(found, key=lambda key: (-len(key), key))]
    rules.append({"prefix": "/", "space": "general"})
    return {
        "framework": framework,
        "target": target.as_posix(),
        "spaces": [kind for kind in _SPACE_ORDER if kind in active],
        "rules": rules,
        "evidence": [target.as_posix()] + [found[prefix][1] for prefix in sorted(found)],
    }

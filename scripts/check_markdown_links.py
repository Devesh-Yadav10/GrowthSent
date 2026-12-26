#!/usr/bin/env python3
"""Check repository-relative Markdown links in active documentation."""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit


SKIPPED_DIRECTORIES = {".git", ".venv", "__pycache__", "node_modules", "venv"}
INLINE_LINK = re.compile(r"!?\[[^\]\n]*\]\(\s*(?:<([^>\n]*)>|([^\s)]+))")
REFERENCE_DEFINITION = re.compile(
    r"^[ \t]{0,3}\[[^\]\n]+\]:[ \t]*(?:<([^>\n]*)>|(\S+))"
)
FENCE_START = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


@dataclass(frozen=True)
class BrokenLink:
    source: Path
    line: int
    target: str


def markdown_files(root: Path) -> list[Path]:
    """Return active Markdown files, excluding archived documentation."""
    files: list[Path] = []
    for current, directories, names in os.walk(root):
        directories[:] = sorted(
            name for name in directories if name not in SKIPPED_DIRECTORIES
        )
        current_path = Path(current)
        for name in sorted(names):
            path = current_path / name
            relative = path.relative_to(root)
            if path.suffix.lower() != ".md":
                continue
            in_docs_archive = (
                len(relative.parts) > 1
                and relative.parts[0] == "docs"
                and relative.parts[1] == "archive"
            )
            if not in_docs_archive:
                files.append(path)
    return sorted(files)


def _link_destinations(text: str):
    fence_character: str | None = None
    fence_length = 0

    for line_number, line in enumerate(text.splitlines(), start=1):
        if fence_character is not None:
            closing_fence = re.compile(
                rf"^[ \t]{{0,3}}{re.escape(fence_character)}"
                rf"{{{fence_length},}}[ \t]*$"
            )
            if closing_fence.match(line):
                fence_character = None
            continue

        fence = FENCE_START.match(line)
        if fence:
            marker = fence.group(1)
            fence_character = marker[0]
            fence_length = len(marker)
            continue

        for match in INLINE_LINK.finditer(line):
            yield line_number, match.group(1) or match.group(2)

        definition = REFERENCE_DEFINITION.match(line)
        if definition:
            yield line_number, definition.group(1) or definition.group(2)


def _is_external_or_fragment_only(target: str) -> bool:
    if not target or target.startswith("//"):
        return True
    parsed = urlsplit(target)
    return bool(parsed.scheme or not parsed.path)


def check_links(root: Path) -> list[BrokenLink]:
    root = root.resolve()
    broken: list[BrokenLink] = []
    for source in markdown_files(root):
        text = source.read_text(encoding="utf-8")
        for line_number, target in _link_destinations(text):
            if _is_external_or_fragment_only(target):
                continue
            parsed = urlsplit(target)
            relative_target = Path(unquote(parsed.path))
            resolved_target = (source.parent / relative_target).resolve()
            try:
                resolved_target.relative_to(root)
            except ValueError:
                is_missing = True
            else:
                is_missing = not resolved_target.exists()
            if is_missing:
                broken.append(
                    BrokenLink(
                        source=source.relative_to(root),
                        line=line_number,
                        target=target,
                    )
                )
    return broken


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repository root (defaults to this script's parent repository)",
    )
    args = parser.parse_args(argv)

    broken = check_links(args.root)
    if broken:
        for link in broken:
            print(
                f"{link.source.as_posix()}:{link.line}: "
                f"missing target {link.target!r}",
                file=sys.stderr,
            )
        return 1

    print("No broken repository-relative Markdown links found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

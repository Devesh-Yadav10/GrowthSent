import subprocess
import sys
from pathlib import Path

from scripts.check_markdown_links import check_links


ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "scripts" / "check_markdown_links.py"


def test_checker_accepts_local_links_and_ignores_external_urls_and_fences(tmp_path):
    docs = tmp_path / "docs"
    assets = docs / "assets"
    guide = docs / "guide"
    assets.mkdir(parents=True)
    guide.mkdir()
    (guide / "next.md").write_text("# Next\n", encoding="utf-8")
    (assets / "diagram.svg").write_text("<svg />\n", encoding="utf-8")
    (docs / "section").mkdir()

    source = docs / "README.md"
    source.write_text(
        "\n".join(
            [
                "[guide](guide/next.md#setup)",
                "[directory](section/)",
                "[same page](#overview)",
                "![diagram](assets/diagram.svg)",
                "[website](https://example.test/guide)",
                "[email](mailto:docs@example.test)",
                "[network path](//example.test/guide)",
                "```markdown",
                "[example](missing-in-fence.md)",
                "```",
                "~~~",
                "![example](missing-image.png)",
                "~~~",
            ]
        ),
        encoding="utf-8",
    )

    assert check_links(tmp_path) == []


def test_checker_reports_missing_markdown_and_image_targets_with_lines(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text(
        "# Guide\n[missing page](missing.md#section)\n"
        "![missing asset](images/missing.svg)\n",
        encoding="utf-8",
    )

    broken = check_links(tmp_path)

    assert [(link.source, link.line, link.target) for link in broken] == [
        (Path("README.md"), 2, "missing.md#section"),
        (Path("README.md"), 3, "images/missing.svg"),
    ]


def test_checker_scans_active_markdown_outside_docs_but_skips_archives(tmp_path):
    active = tmp_path / "tests" / "MAIL_UI_ACCEPTANCE.md"
    archived = tmp_path / "docs" / "archive" / "old.md"
    active.parent.mkdir()
    archived.parent.mkdir(parents=True)
    active.write_text("[missing](not-here.md)\n", encoding="utf-8")
    archived.write_text("[historical](not-here.md)\n", encoding="utf-8")

    broken = check_links(tmp_path)

    assert [(link.source, link.target) for link in broken] == [
        (Path("tests/MAIL_UI_ACCEPTANCE.md"), "not-here.md")
    ]


def test_checker_cli_returns_nonzero_and_prints_source_line(tmp_path):
    source = tmp_path / "CONTRIBUTING.md"
    source.write_text("Intro\n[broken](not-here.md)\n", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert "CONTRIBUTING.md:2: missing target 'not-here.md'" in result.stderr

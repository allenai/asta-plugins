import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).parents[3] / "plugins/asta-tools/skills/workspace/assets"


@pytest.mark.parametrize(
    ("claim", "expected_status"),
    [
        pytest.param('[a claim]{.ev key="known"}', 0, id="valid"),
        pytest.param(
            '[a claim]{.ev key="missing" quote="an inline quote"}', 2, id="unknown-key"
        ),
        pytest.param("[a claim]{.ev}", 2, id="missing-quote"),
    ],
)
def test_make_check_with_real_evidence_filter(
    tmp_path, monkeypatch, claim, expected_status
):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copyfile(ASSETS / "quarto-check.sh", scripts / "quarto-check.sh")
    shutil.copyfile(ASSETS / "Makefile", tmp_path / "Makefile")
    shutil.copytree(ASSETS / "_extensions/evidence", tmp_path / "_extensions/evidence")
    subprocess.run(["git", "add", "_extensions/evidence"], cwd=tmp_path, check=True)
    (tmp_path / "_quarto.yml").write_text(
        "project:\n  type: website\nformat: html\n"
        "metadata-files:\n  - evidence.yml\n"
        "filters:\n  - _extensions/evidence/snippet.lua\n"
    )
    (tmp_path / "evidence.yml").write_text(
        'evidence:\n  known:\n    quote: "a quote"\n'
    )
    (tmp_path / "index.qmd").write_text(f"---\ntitle: Home\n---\n\n{claim}\n")

    result = subprocess.run(
        ["make", "check"], cwd=tmp_path, capture_output=True, text=True
    )

    assert result.returncode == expected_status, result.stdout + result.stderr
    page = tmp_path / "_site/index.html"
    assert page.is_file(), result.stdout + result.stderr
    if expected_status == 0:
        assert 'class="ev-pop' in page.read_text()
    else:
        _, separator, summary = result.stdout.partition(
            "::error::Quarto warnings found"
        )
        assert separator and "a claim" in summary, result.stdout

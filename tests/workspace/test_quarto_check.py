import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).parents[2]
    / "plugins/asta-tools/skills/workspace/assets/quarto-check.sh"
)


def run_check(tmp_path, render_output):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    quarto = bin_dir / "quarto"
    quarto.write_text(
        "#!/bin/sh\n"
        "mkdir -p _site && echo '<html></html>' > _site/index.html\n"
        f"printf '%s\\n' {render_output!r} >&2\n"
    )
    quarto.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    env.pop("GITHUB_STEP_SUMMARY", None)
    return subprocess.run(
        ["sh", str(SCRIPT)], cwd=tmp_path, env=env, capture_output=True, text=True
    )


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell stub")
@pytest.mark.parametrize(
    "diagnostic",
    [
        '[evidence] .ev span references unknown key "k1": "a claim"',
        '[evidence] .ev span with no quote= (or resolvable key): "a claim"',
    ],
)
def test_evidence_filter_diagnostics_fail_the_check(tmp_path, diagnostic):
    result = run_check(tmp_path, diagnostic)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "unresolved evidence" in result.stdout
    assert diagnostic in result.stdout


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell stub")
def test_clean_render_passes(tmp_path):
    result = run_check(tmp_path, "Output created: _site/index.html")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "quarto render OK" in result.stdout

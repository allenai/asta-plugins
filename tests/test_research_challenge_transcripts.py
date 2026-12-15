"""Regression coverage for OpenCode transcript collection."""

import os
import subprocess
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins/asta-dev/skills/research-challenge/scripts/copy-transcripts.sh"
)


def test_opencode_copies_only_selected_exports(tmp_path):
    project = tmp_path / "project"
    exports = project / ".opencode-chat"
    exports.mkdir(parents=True)
    session = exports / "session one.json"
    session.write_text('{"messages": []}\n')
    (exports / "notes.txt").write_text("unrelated")
    (exports / "linked.json").symlink_to(exports / "notes.txt")
    destination = tmp_path / "conversation"
    test_home = tmp_path / "home"
    test_home.mkdir()

    result = subprocess.run(
        ["bash", str(SCRIPT), str(project), str(destination)],
        env={**os.environ, "HOME": str(test_home)},
        capture_output=True,
        text=True,
        check=True,
    )

    assert "agent: opencode\nstatus: copied\ncount: 1\n" in result.stdout
    copied = destination / "opencode"
    assert list(copied.iterdir()) == [copied / session.name]
    assert (copied / session.name).read_bytes() == session.read_bytes()

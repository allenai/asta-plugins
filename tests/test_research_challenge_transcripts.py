"""Regression coverage for OpenCode transcript collection."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins/asta-dev/skills/research-challenge/scripts/copy-transcripts.sh"
)


def copy_transcripts(project, destination, *exports):
    test_home = project.parent / "home"
    test_home.mkdir()
    return subprocess.run(
        ["bash", str(SCRIPT), str(project), str(destination), *map(str, exports)],
        env={**os.environ, "HOME": str(test_home)},
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_opencode_copies_only_selected_exports(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    exports = tmp_path / "selected"
    exports.mkdir()
    old_exports = project / ".opencode-chat"
    old_exports.mkdir()
    (old_exports / "stale.json").write_text('{"messages": []}\n')
    session = exports / "session one.json"
    session.write_text('{"messages": []}\n')
    (exports / "notes.txt").write_text("unrelated")
    (exports / "linked.json").symlink_to(session)
    (exports / "empty.json").touch()
    destination = tmp_path / "conversation"
    stdout = copy_transcripts(project, destination, exports)

    copied = destination / "opencode"
    assert stdout.endswith(
        f"agent: opencode\nstatus: copied\ncount: 1\npath: {copied}\n\n"
        f"total_bytes: {session.stat().st_size}\n"
    )
    assert list(copied.iterdir()) == [copied / session.name]
    assert (copied / session.name).read_bytes() == session.read_bytes()


@pytest.mark.parametrize("source", ["missing", "empty", "file", "symlink"])
def test_opencode_skips_unavailable_exports(tmp_path, source):
    project = tmp_path / "project"
    project.mkdir()
    exports = tmp_path / "selected"
    if source == "empty":
        exports.mkdir()
    elif source == "file":
        exports.touch()
    elif source == "symlink":
        target = tmp_path / "other-project"
        target.mkdir()
        (target / "session.json").write_text('{"messages": []}\n')
        exports.symlink_to(target, target_is_directory=True)

    destination = tmp_path / "conversation"
    stdout = copy_transcripts(project, destination, exports)

    assert stdout.endswith("agent: opencode\nstatus: none\n\ntotal_bytes: 0\n")
    assert not (destination / "opencode").exists()


def test_opencode_ignores_project_exports_without_an_explicit_source(tmp_path):
    project = tmp_path / "project"
    old_exports = project / ".opencode-chat"
    old_exports.mkdir(parents=True)
    (old_exports / "stale.json").write_text('{"messages": []}\n')
    destination = tmp_path / "conversation"

    stdout = copy_transcripts(project, destination)

    assert stdout.endswith("agent: opencode\nstatus: none\n\ntotal_bytes: 0\n")
    assert not (destination / "opencode").exists()

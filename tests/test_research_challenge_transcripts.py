"""Regression coverage for OpenCode transcript collection."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPTS = (
    Path(__file__).resolve().parents[1]
    / "plugins/asta-dev/skills/research-challenge/scripts"
)


def copy_transcripts(project, destination, *exports):
    test_home = project.parent / "home"
    test_home.mkdir()
    return subprocess.run(
        [
            "bash",
            str(SCRIPTS / "copy-transcripts.sh"),
            str(project),
            str(destination),
            *map(str, exports),
        ],
        env={**os.environ, "HOME": str(test_home)},
        capture_output=True,
        text=True,
        check=True,
    ).stdout


@pytest.mark.parametrize("suffix", ["", "/"])
def test_opencode_copies_only_selected_exports(tmp_path, suffix):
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
    stdout = copy_transcripts(project, destination, f"{exports}{suffix}")

    copied = destination / "opencode"
    assert stdout.endswith(
        f"agent: opencode\nstatus: copied\ncount: 1\npath: {copied}\n\n"
        f"total_bytes: {session.stat().st_size}\n"
    )
    assert list(copied.iterdir()) == [copied / session.name]
    assert (copied / session.name).read_bytes() == session.read_bytes()


@pytest.fixture(params=["missing", "file", "symlink", "symlink/", "symlink/."])
def invalid_export_source(tmp_path, request):
    exports = tmp_path / "selected"
    if request.param == "file":
        exports.touch()
    elif request.param.startswith("symlink"):
        target = tmp_path / "other-project"
        target.mkdir()
        (target / "session.json").write_text('{"messages": []}\n')
        exports.symlink_to(target, target_is_directory=True)
        return f"{exports}{request.param.removeprefix('symlink')}"
    return str(exports)


def test_opencode_skips_unavailable_exports(tmp_path, invalid_export_source):
    project = tmp_path / "project"
    project.mkdir()
    destination = tmp_path / "conversation"
    stdout = copy_transcripts(project, destination, invalid_export_source)

    assert stdout.endswith("agent: opencode\nstatus: none\n\ntotal_bytes: 0\n")
    assert not (destination / "opencode").exists()


@pytest.mark.parametrize("source", ["omitted", "empty-argument", "empty-directory"])
def test_opencode_ignores_project_exports(tmp_path, source):
    project = tmp_path / "project"
    old_exports = project / ".opencode-chat"
    old_exports.mkdir(parents=True)
    (old_exports / "stale.json").write_text('{"messages": []}\n')
    destination = tmp_path / "conversation"

    exports = tmp_path / "selected"
    exports.mkdir()
    arguments = {"omitted": (), "empty-argument": ("",), "empty-directory": (exports,)}
    stdout = copy_transcripts(project, destination, *arguments[source])

    assert stdout.endswith("agent: opencode\nstatus: none\n\ntotal_bytes: 0\n")
    assert not (destination / "opencode").exists()


def test_prepare_submission_rejects_invalid_exports_before_github(
    tmp_path, monkeypatch, invalid_export_source
):
    (tmp_path / "RESEARCH_CHALLENGE.md").write_text("---\nproject: smoke\n---\n")
    fake_gh = tmp_path / "gh"
    fake_gh.write_text('#!/bin/sh\ntouch "$GH_CALLED"\nexit 1\n')
    fake_gh.chmod(0o755)
    gh_called = tmp_path / "gh-called"
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GH_CALLED", str(gh_called))

    result = subprocess.run(
        [
            "bash",
            str(SCRIPTS / "prepare-submission.sh"),
            str(tmp_path),
            "--opencode-exports",
            invalid_export_source,
        ],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "--opencode-exports needs an existing directory" in result.stderr
    assert not gh_called.exists()

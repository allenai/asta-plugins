"""Workspace asset sync uses the project's workflow version."""

import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from asta.cli import cli
from asta.commands import workspace as workspace_module
from tests._workspace_helpers import _archive, project_with_ref, system_tools_path

pytestmark = pytest.mark.usefixtures("pinned_workspace")


def test_sync_uses_workflow_ref_and_refreshes_only_when_requested(
    tmp_path: Path, monkeypatch
) -> None:
    project = project_with_ref(tmp_path, "main")
    calls = []

    def fetch(repository, ref):
        calls.append((repository, ref))
        return f"rule-{len(calls)}".encode(), _archive(
            {"revision": str(len(calls)).encode()}
        )

    monkeypatch.setattr(workspace_module, "load_asset", fetch)
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    assert runner.invoke(cli, args).exit_code == 0
    assert runner.invoke(cli, args).exit_code == 0
    assert calls == [("allenai/asta-plugins", "main")]
    assert runner.invoke(cli, args + ["--refresh"]).exit_code == 0
    assert calls == [("allenai/asta-plugins", "main")] * 2
    cached_rules = (project / ".asta/cache/workspace.mk").read_bytes()
    assert cached_rules.endswith(b"rule-2")
    assert b"override ASTA_PLUGINS_REF := main\n" in cached_rules
    assert b"override ASTA_WORKSPACE_ARCHIVE := .asta/cache/archives/" in cached_rules
    assert (project / ".asta/cache/workspace.mk").stat().st_mode & 0o777 == 0o644
    assert len(list((project / ".asta/cache/archives").iterdir())) == 2

    workflow = project / ".github/workflows/docs.yml"
    workflow.write_text(workflow.read_text().replace("@main", "@v0.105.0"))
    assert runner.invoke(cli, args).exit_code == 0
    assert calls[-1] == ("allenai/asta-plugins", "v0.105.0")


def test_sync_uses_resolved_workflow_sha_in_ci(tmp_path: Path, monkeypatch) -> None:
    project = project_with_ref(tmp_path, "main")
    calls = []

    def fetch(repository, ref):
        calls.append((repository, ref))
        return b"rule", _archive({})

    monkeypatch.setattr(workspace_module, "load_asset", fetch)
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    monkeypatch.setenv("ASTA_WORKSPACE_RESOLVED_SHA", "a" * 40)
    assert runner.invoke(cli, args).exit_code == 0
    monkeypatch.setenv("ASTA_WORKSPACE_RESOLVED_SHA", "b" * 40)
    assert runner.invoke(cli, args).exit_code == 0
    assert calls == [
        ("allenai/asta-plugins", "a" * 40),
        ("allenai/asta-plugins", "b" * 40),
    ]


def test_sync_uses_called_workflow_repository_in_ci(
    tmp_path: Path, monkeypatch
) -> None:
    project = project_with_ref(tmp_path, "main", "example/asta-plugins")
    calls = []

    def fetch(repository, ref):
        calls.append((repository, ref))
        return b"rule", _archive({})

    monkeypatch.setattr(workspace_module, "load_asset", fetch)
    monkeypatch.setenv("ASTA_WORKSPACE_RESOLVED_SHA", "a" * 40)
    monkeypatch.setenv("ASTA_WORKSPACE_RESOLVED_REPOSITORY", "example/asta-plugins")
    args = ["workspace", "sync", "--project", str(project)]
    result = CliRunner().invoke(cli, args)
    assert result.exit_code == 0, result.output
    assert calls == [("example/asta-plugins", "a" * 40)]
    workflow = project / ".github/workflows/docs.yml"
    workflow.write_text(workflow.read_text().replace("example/", "Example/"))
    assert CliRunner().invoke(cli, args).exit_code == 0
    assert calls == [("example/asta-plugins", "a" * 40)]
    monkeypatch.setenv("ASTA_WORKSPACE_RESOLVED_REPOSITORY", "allenai/asta-plugins")
    assert CliRunner().invoke(cli, args).exit_code != 0


def test_moving_ref_uses_tag_before_branch_and_fetches_commit(monkeypatch) -> None:
    def refs(*args, **kwargs):
        return subprocess.CompletedProcess(
            args,
            0,
            stdout=(f"{'a' * 40}\trefs/heads/latest\n{'b' * 40}\trefs/tags/latest\n"),
        )

    monkeypatch.setattr(workspace_module.subprocess, "run", refs)
    assert workspace_module.archive_url("allenai/asta-plugins", "latest") == (
        f"https://github.com/allenai/asta-plugins/archive/{'b' * 40}.tar.gz"
    )


def test_other_branch_ref_resolves_to_commit(monkeypatch) -> None:
    def refs(*args, **kwargs):
        return subprocess.CompletedProcess(
            args, 0, stdout=f"{'c' * 40}\trefs/heads/feature/paper\n"
        )

    monkeypatch.setattr(workspace_module.subprocess, "run", refs)
    assert workspace_module.archive_url("allenai/asta-plugins", "feature/paper") == (
        f"https://github.com/allenai/asta-plugins/archive/{'c' * 40}.tar.gz"
    )


def test_version_shaped_branch_without_tag_resolves_to_commit(monkeypatch) -> None:
    def refs(*args, **kwargs):
        return subprocess.CompletedProcess(
            args, 0, stdout=f"{'c' * 40}\trefs/heads/v1.2.3\n"
        )

    monkeypatch.setattr(workspace_module.subprocess, "run", refs)
    assert workspace_module.archive_url("allenai/asta-plugins", "v1.2.3") == (
        f"https://github.com/allenai/asta-plugins/archive/{'c' * 40}.tar.gz"
    )


def test_cached_version_shaped_branch_prompts_refresh(
    tmp_path: Path, monkeypatch
) -> None:
    project = project_with_ref(tmp_path, "v1.2.3")
    monkeypatch.setattr(
        workspace_module,
        "load_asset",
        lambda *_args: (b"rules", _archive({})),
    )
    args = ["workspace", "sync", "--project", str(project)]
    runner = CliRunner()
    assert runner.invoke(cli, args).exit_code == 0
    cached = runner.invoke(cli, args)
    assert cached.exit_code == 0
    assert "run 'asta workspace sync --refresh' to update" in cached.output


def test_sync_replaces_corrupt_cached_archive(tmp_path: Path, monkeypatch) -> None:
    project = project_with_ref(tmp_path, "main")
    calls = []
    archive = _archive({})

    def fetch(repository, ref):
        calls.append((repository, ref))
        return b"rule", archive

    monkeypatch.setattr(workspace_module, "load_asset", fetch)
    args = ["workspace", "sync", "--project", str(project)]
    runner = CliRunner()
    assert runner.invoke(cli, args).exit_code == 0
    archive_path = next((project / ".asta/cache/archives").iterdir())
    archive_path.write_bytes(b"corrupt")

    result = runner.invoke(cli, args)
    assert result.exit_code == 0, result.output
    assert calls == [("allenai/asta-plugins", "main")] * 2
    assert workspace_module.load_scripts(archive_path.read_bytes()) == {
        name: b"script" for name in workspace_module.SCRIPTS
    }


def test_sync_keeps_local_override_and_never_fetches(
    tmp_path: Path, monkeypatch
) -> None:
    project = project_with_ref(tmp_path, "main")
    (project / "workspace.mk").write_text("local")
    monkeypatch.setattr(
        workspace_module,
        "load_asset",
        lambda repository, ref: (_ for _ in ()).throw(
            AssertionError("unexpected fetch")
        ),
    )
    result = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(project)])
    assert result.exit_code == 0
    assert (project / "workspace.mk").read_text() == "local"
    assert not (project / ".asta/cache/workspace.mk").exists()


def test_sync_offline_uses_only_matching_verified_cache(
    tmp_path: Path, monkeypatch
) -> None:
    project = project_with_ref(tmp_path, "main")
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    monkeypatch.setattr(
        workspace_module,
        "load_asset",
        lambda repository, ref: (b"cached", _archive({})),
    )
    assert runner.invoke(cli, args).exit_code == 0

    def fail(repository, ref):
        raise workspace_module.click.ClickException("offline")

    monkeypatch.setattr(workspace_module, "load_asset", fail)
    assert runner.invoke(cli, args + ["--refresh"]).exit_code == 0
    workflow = project / ".github/workflows/docs.yml"
    workflow.write_text(workflow.read_text().replace("@main", "@latest"))
    assert runner.invoke(cli, args).exit_code != 0
    assert (project / ".asta/cache/workspace.mk").read_bytes().endswith(b"cached")


def test_sync_rejects_invalid_ref(tmp_path: Path) -> None:
    project = project_with_ref(tmp_path, "../../other")
    result = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(project)])
    assert result.exit_code != 0
    assert "Invalid asta-plugins" in result.output


def test_sync_reads_quoted_ref_with_comment(tmp_path: Path, monkeypatch) -> None:
    project = project_with_ref(tmp_path, "main")
    workflow = project / ".github/workflows/docs.yml"
    workflow.write_text(
        workflow.read_text()
        .replace("@main", "@main' # canary")
        .replace("uses: allenai", "uses: 'allenai")
    )
    monkeypatch.setattr(
        workspace_module,
        "load_asset",
        lambda repository, ref: (ref.encode(), _archive({})),
    )
    result = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(project)])
    assert result.exit_code == 0, result.output
    assert (project / ".asta/cache/workspace.mk").read_bytes().endswith(b"main")


def test_multiple_workflow_calls_must_select_one_source(
    tmp_path: Path, monkeypatch
) -> None:
    project = project_with_ref(tmp_path, "main")
    workflow = project / ".github/workflows/docs.yml"
    original = workflow.read_text()
    other_job = original.removeprefix("jobs:\n").replace("  docs:", "  other:", 1)
    workflow.write_text(original + other_job)
    monkeypatch.setattr(
        workspace_module,
        "load_asset",
        lambda *_args: (b"rules", _archive({})),
    )
    args = ["workspace", "sync", "--project", str(project)]
    assert CliRunner().invoke(cli, args).exit_code == 0

    workflow.write_text(original + other_job.replace("@main", "@latest"))
    result = CliRunner().invoke(cli, args)
    assert result.exit_code != 0
    assert "Expected one asta-plugins workspace source" in result.output


def test_sync_rejects_mismatched_quotes(tmp_path: Path) -> None:
    project = project_with_ref(tmp_path, "main")
    workflow = project / ".github/workflows/docs.yml"
    workflow.write_text(workflow.read_text().replace("@main", "@main'"))
    result = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(project)])
    assert result.exit_code != 0


def test_sync_recovers_from_non_object_manifest(tmp_path: Path, monkeypatch) -> None:
    project = project_with_ref(tmp_path, "main")
    cache = project / ".asta/cache"
    cache.mkdir(parents=True)
    (cache / "workspace.json").write_text("[]")
    monkeypatch.setattr(
        workspace_module, "load_asset", lambda repository, ref: (b"rule", _archive({}))
    )
    result = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(project)])
    assert result.exit_code == 0, result.output


def test_cached_sync_updates_target_mtime(tmp_path: Path, monkeypatch) -> None:
    project = project_with_ref(tmp_path, "main")
    monkeypatch.setattr(
        workspace_module, "load_asset", lambda repository, ref: (b"rule", _archive({}))
    )
    args = ["workspace", "sync", "--project", str(project)]
    runner = CliRunner()
    assert runner.invoke(cli, args).exit_code == 0
    target = project / ".asta/cache/workspace.mk"
    old = time.time() - 60
    os.utime(target, (old, old))
    assert runner.invoke(cli, args).exit_code == 0
    assert target.stat().st_mtime > old


def test_sync_requires_ignored_cache_in_git_project(
    tmp_path: Path, monkeypatch
) -> None:
    project = project_with_ref(tmp_path, "main")
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    monkeypatch.setattr(
        workspace_module,
        "load_asset",
        lambda repository, ref: (b"shared", _archive({})),
    )
    args = ["workspace", "sync", "--project", str(project)]
    runner = CliRunner()
    result = runner.invoke(cli, args)
    assert result.exit_code != 0
    assert "Add .asta/cache/" in result.output
    (project / ".gitignore").write_text(".asta/cache/\n")
    assert runner.invoke(cli, args).exit_code == 0


def test_sync_rejects_tracked_cache_even_when_ignore_rule_exists(
    tmp_path: Path, monkeypatch
) -> None:
    project = project_with_ref(tmp_path, "main")
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / ".gitignore").write_text(".asta/cache/\n")
    cache = project / ".asta/cache"
    cache.mkdir(parents=True)
    (cache / "workspace.mk").write_text("tracked rules\n")
    subprocess.run(
        ["git", "-C", str(project), "add", "-f", ".asta/cache/workspace.mk"],
        check=True,
    )
    monkeypatch.setattr(
        workspace_module,
        "load_asset",
        lambda *_args: (_ for _ in ()).throw(AssertionError("unexpected fetch")),
    )

    result = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(project)])
    assert result.exit_code != 0
    assert "Workspace cache is tracked by Git" in result.output
    assert "git rm --cached -r .asta/cache" in result.output
    assert (cache / "workspace.mk").read_text() == "tracked rules\n"


def test_atomic_write_cleans_temp_file_after_write_failure(
    tmp_path: Path, monkeypatch
) -> None:
    original = tempfile.NamedTemporaryFile

    class FailingFile:
        def __init__(self, **kwargs):
            self.file = original(**kwargs)
            self.name = self.file.name

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.file.close()

        def write(self, _data):
            raise OSError("disk full")

    monkeypatch.setattr(workspace_module.tempfile, "NamedTemporaryFile", FailingFile)
    with pytest.raises(OSError, match="disk full"):
        workspace_module._atomic_write(tmp_path / "workspace.mk", b"rules")
    assert list(tmp_path.iterdir()) == []


def test_thin_makefile_bootstraps_managed_targets(tmp_path: Path) -> None:
    if shutil.which("make") is None:
        pytest.skip("make not installed")
    project = project_with_ref(tmp_path, "main")
    source = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets/Makefile.managed"
    )
    (project / "Makefile").write_text(source.read_text())
    tool_dir = tmp_path / "bin"
    tool_dir.mkdir()
    fake_cli = tool_dir / "asta"
    fake_cli.write_text(
        "#!/bin/sh\n"
        'if [ "$3" = --help ]; then exit 0; fi\n'
        "mkdir -p .asta/cache\n"
        "printf 'preview:\\n\\t@echo managed-preview\\n' > .asta/cache/workspace.mk\n"
    )
    fake_cli.chmod(0o755)
    result = subprocess.run(
        ["make", "preview"],
        cwd=project,
        env={**os.environ, "PATH": str(tool_dir) + os.pathsep + os.environ["PATH"]},
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert "managed-preview" in result.stdout


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("site_dir", [".", "site"])
def test_thin_makefile_requires_a_workflow_even_with_cached_rules(
    tmp_path: Path, cached: bool, site_dir: str
) -> None:
    if shutil.which("make") is None:
        pytest.skip("make not installed")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    project = tmp_path / site_dir
    project.mkdir(exist_ok=True)
    source = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets/Makefile.managed"
    )
    (project / "Makefile").write_text(source.read_text())
    if cached:
        rules = project / ".asta/cache/workspace.mk"
        rules.parent.mkdir(parents=True)
        rules.write_text("preview:\n\t@echo stale-managed-preview\n")
    result = subprocess.run(
        ["make", "preview"], cwd=project, text=True, capture_output=True
    )
    assert result.returncode != 0
    # GNU make 3.81 quotes the target as `name', later versions as 'name'.
    assert re.search(
        r"No rule to make target [`']\.github/workflows/docs\.yml'", result.stderr
    )
    assert "stale-managed-preview" not in result.stdout


@pytest.mark.parametrize("site_dir", ["site", "research/site notes"])
@pytest.mark.parametrize("source", ["other-site", "other-repository", "missing-input"])
def test_thin_makefile_rejects_unrelated_root_with_newer_cached_rules(
    tmp_path: Path, site_dir: str, source: str
) -> None:
    if shutil.which("make") is None:
        pytest.skip("make not installed")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    project = tmp_path / site_dir
    project.mkdir(parents=True)
    workflow = tmp_path / workspace_module.WORKFLOW_FILE
    workflow.parent.mkdir(parents=True)
    repository = (
        "example/custom" if source == "other-repository" else "allenai/asta-plugins"
    )
    selected_site = site_dir if source == "other-repository" else "other"
    workflow.write_text(
        f"jobs:\n  docs:\n    uses: {repository}{workspace_module.WORKFLOW}main\n"
        + (
            ""
            if source == "missing-input"
            else f"    with:\n      site-dir: {selected_site}\n"
        )
    )
    assets = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets"
    )
    (project / "Makefile").write_bytes((assets / "Makefile.managed").read_bytes())
    rules = project / ".asta/cache/workspace.mk"
    rules.parent.mkdir(parents=True)
    rules.write_text("preview:\n\t@echo stale-managed-preview\n")
    # Avoid the independent CLI-version guard: only workflow selection may force sync.
    tools = tmp_path / "bin"
    tools.mkdir()
    executable = tools / "asta"
    executable.write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then exit 0; fi\n'
        f"exec {shlex.quote(sys.executable)} -c 'from asta.cli import cli; cli()' \"$@\"\n"
    )
    executable.chmod(0o755)
    old = time.time() - 10
    os.utime(workflow, (old, old))
    os.utime(rules, (old + 1, old + 1))
    result = subprocess.run(
        ["make", "preview"],
        cwd=project,
        text=True,
        capture_output=True,
        env={**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"]},
        timeout=10,
    )
    assert result.returncode != 0
    assert f"Missing {project / workspace_module.WORKFLOW_FILE}" in result.stderr
    assert "stale-managed-preview" not in result.stdout


@pytest.mark.skipif(not shutil.which("make"), reason="requires GNU Make")
@pytest.mark.parametrize("site_dir", ["site", "research/site notes"])
@pytest.mark.parametrize("invalid_root", ["yaml", "ambiguous"])
@pytest.mark.parametrize("same_mtime", [False, True])
def test_cached_subfolder_with_local_workflow_rejects_invalid_root(
    tmp_path, site_dir, invalid_root, same_mtime
):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    project = tmp_path / site_dir
    local = project / workspace_module.WORKFLOW_FILE
    local.parent.mkdir(parents=True)
    local.write_text(
        f"jobs:\n  docs:\n    uses: allenai/asta-plugins{workspace_module.WORKFLOW}v0.114.0\n"
    )
    root = tmp_path / workspace_module.WORKFLOW_FILE
    root.parent.mkdir(parents=True)
    original = (
        f"jobs:\n  docs:\n    uses: allenai/asta-plugins{workspace_module.WORKFLOW}v0.115.0\n"
        f"    with:\n      site-dir: {site_dir}\n"
    )
    root.write_text(original)
    assert workspace_module.workflow_file(project) == root
    assets = Path(__file__).resolve().parents[2] / workspace_module.ASSET_DIR
    (project / "Makefile").write_bytes((assets / "Makefile.managed").read_bytes())
    rules = project / ".asta/cache/workspace.mk"
    rules.parent.mkdir(parents=True)
    rules.write_text("preview:\n\t@echo stale-managed-preview\n")
    if invalid_root == "yaml":
        root.write_text(original + "broken: [\n")
        diagnostic = "Invalid YAML"
    else:
        root.write_text(
            original
            + f"  other:\n    uses: allenai/asta-plugins{workspace_module.WORKFLOW}v0.115.0\n"
            "    with:\n      site-dir: other-site\n"
        )
        diagnostic = "Ambiguous workspace workflow"
    # A restored/coarsely timestamped root must not bypass selection validation.
    old = time.time() - 10
    for path in (root, local):
        os.utime(path, (old, old))
    os.utime(rules, (old if same_mtime else old + 1,) * 2)
    tools = tmp_path / "tools"
    tools.mkdir()
    executable = tools / "asta"
    executable.write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then exit 0; fi\n'
        f"exec {shlex.quote(sys.executable)} -c 'from asta.cli import cli; cli()' \"$@\"\n"
    )
    executable.chmod(0o755)
    before = {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in (root, local, rules)
    }
    result = subprocess.run(
        ["make", "preview"],
        cwd=project,
        env={**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"]},
        text=True,
        capture_output=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert diagnostic in result.stderr
    assert str(root) in result.stderr
    assert "stale-managed-preview" not in result.stdout
    assert before == {
        path: (path.read_bytes(), path.stat().st_mtime_ns) for path in before
    }


@pytest.mark.parametrize("fail_once", [False, True])
@pytest.mark.parametrize(
    "guard", ["CI", "GITHUB_ACTIONS", "ASTA_WORKSPACE_RESOLVED_SHA"]
)
def test_thin_makefile_resyncs_after_the_asta_version_or_pin_mode_changes(
    tmp_path: Path, fail_once: bool, guard: str
) -> None:
    if shutil.which("make") is None:
        pytest.skip("make not installed")
    project = project_with_ref(tmp_path, "v0.110.0")
    source = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets/Makefile.managed"
    )
    (project / "Makefile").write_text(source.read_text())
    tool_dir = tmp_path / "bin"
    tool_dir.mkdir()
    version = tmp_path / "version"
    syncs = tmp_path / "syncs"
    failure = tmp_path / "fail-sync"
    fake_cli = tool_dir / "asta"
    fake_cli.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = --version ]; then echo "asta, version $(cat {version})"; exit 0; fi\n'
        'if [ "$3" = --help ]; then exit 0; fi\n'
        f"echo sync >> {syncs}\n"
        f'if [ -f "{failure}" ]; then rm "{failure}"; exit 1; fi\n'
        "mkdir -p .asta/cache\n"
        "printf 'preview:\\n\\t@echo managed-preview\\n' > .asta/cache/workspace.mk\n"
    )
    fake_cli.chmod(0o755)
    env = {**os.environ, "PATH": str(tool_dir) + os.pathsep + os.environ["PATH"]}
    for name in ("CI", "GITHUB_ACTIONS", "ASTA_WORKSPACE_RESOLVED_SHA"):
        env.pop(name, None)
    env[guard] = "a" * 40 if guard == "ASTA_WORKSPACE_RESOLVED_SHA" else "true"

    def preview(cli_version: str, succeeds: bool = True) -> int:
        version.write_text(cli_version)
        result = subprocess.run(
            ["make", "preview"],
            cwd=project,
            env=env,
            text=True,
            capture_output=True,
            timeout=10,
        )
        if succeeds:
            assert result.returncode == 0, result.stderr
            assert "managed-preview" in result.stdout
        else:
            assert result.returncode != 0
        return len(syncs.read_text().splitlines())

    assert preview("0.110.0") == 1
    assert preview("0.110.0") == 1
    stamp = project / ".asta/cache/asta-version"
    original_stamp = stamp.read_text()
    assert original_stamp.startswith("asta, version 0.110.0 ")
    # Equal, future mtimes simulate a coarse clock and rule out timestamp ordering.
    coarse_time = int(time.time()) + 60
    for path in (stamp, project / ".asta/cache/workspace.mk"):
        os.utime(path, (coarse_time, coarse_time))
    if fail_once:
        failure.touch()
        assert preview("0.113.0", succeeds=False) == 2
        assert stamp.read_text() == original_stamp
    assert preview("0.113.0") == 2 + fail_once
    unattended_stamp = stamp.read_text()
    assert unattended_stamp.startswith("asta, version 0.113.0 ")
    assert preview("0.113.0") == 2 + fail_once

    # The same CLI must check for a pin move on the first local run after CI.
    env.pop(guard)
    assert preview("0.113.0") == 3 + fail_once
    assert stamp.read_text() != unattended_stamp
    assert preview("0.113.0") == 3 + fail_once
    # Reusing the cache in unattended mode must also restore the pinned rules.
    env[guard] = "a" * 40 if guard == "ASTA_WORKSPACE_RESOLVED_SHA" else "true"
    assert preview("0.113.0") == 4 + fail_once
    assert stamp.read_text() == unattended_stamp
    assert preview("0.113.0") == 4 + fail_once


def test_thin_makefile_rejects_ref_override(tmp_path: Path) -> None:
    if shutil.which("make") is None:
        pytest.skip("make not installed")
    project = project_with_ref(tmp_path, "main")
    source = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets/Makefile.managed"
    )
    (project / "Makefile").write_text(source.read_text())
    env = {**os.environ, "ASTA_PLUGINS_REF": "v0.104.1"}
    commands = (
        (["make", "preview"], env),
        (["make", "preview", "ASTA_PLUGINS_REF=v0.104.1"], os.environ),
    )
    for command, variables in commands:
        result = subprocess.run(
            command, cwd=project, env=variables, text=True, capture_output=True
        )
        assert result.returncode != 0
        assert "ASTA_PLUGINS_REF cannot select managed rules" in result.stderr
        assert "unset ASTA_PLUGINS_REF" in result.stderr

    (project / "workspace.mk").write_text("preview:\n\t@echo customized\n")
    result = subprocess.run(
        ["make", "preview"], cwd=project, env=env, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stderr
    assert "customized" in result.stdout


def test_thin_makefile_dev_needs_no_cli(tmp_path: Path) -> None:
    if shutil.which("make") is None:
        pytest.skip("make not installed")
    project = project_with_ref(tmp_path, "main")
    source = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets/Makefile.managed"
    )
    (project / "Makefile").write_text(source.read_text())
    result = subprocess.run(
        [shutil.which("make"), "-n", "dev"],
        cwd=project,
        env={**os.environ, "PATH": "/usr/bin:/bin"},
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert "vscode-remote://dev-container+" in result.stdout
    assert not (project / ".asta").exists()


def test_thin_makefile_explains_older_cli(tmp_path: Path) -> None:
    make = shutil.which("make")
    if make is None:
        pytest.skip("make not installed")
    project = project_with_ref(tmp_path, "latest")
    source = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets/Makefile.managed"
    )
    (project / "Makefile").write_text(source.read_text())
    tools = tmp_path / "tools"
    tools.mkdir()
    old_cli = tools / "asta"
    old_cli.write_text("#!/bin/sh\necho 'No such command: workspace' >&2\nexit 2\n")
    old_cli.chmod(0o755)
    result = subprocess.run(
        [make, "preview"],
        cwd=project,
        env={"PATH": str(tools) + ":/usr/bin:/bin"},
        text=True,
        capture_output=True,
    )
    assert result.returncode != 0
    assert "Install the Asta CLI 0.105.0 or newer" in result.stderr
    assert "No such command" not in result.stderr
    assert not (project / ".asta").exists()


@pytest.mark.skipif(not shutil.which("make"), reason="requires GNU Make")
@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("local_workflow", [False, True])
@pytest.mark.parametrize("cli_support", ["missing", "no-workspace", "old-sync"])
def test_subfolder_make_explains_missing_selection_support(
    tmp_path, cached, local_workflow, cli_support
):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    workflow = tmp_path / workspace_module.WORKFLOW_FILE
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        f"jobs:\n  docs:\n    uses: allenai/asta-plugins{workspace_module.WORKFLOW}main\n"
        "    with:\n      site-dir: site\n"
    )
    project = tmp_path / "site"
    project.mkdir()
    if local_workflow:
        local = project / workspace_module.WORKFLOW_FILE
        local.parent.mkdir(parents=True)
        local.write_text(
            f"jobs:\n  docs:\n    uses: allenai/asta-plugins{workspace_module.WORKFLOW}main\n"
        )
    assets = Path(__file__).resolve().parents[2] / workspace_module.ASSET_DIR
    (project / "Makefile").write_bytes((assets / "Makefile.managed").read_bytes())
    if cached:
        rules = project / ".asta/cache/workspace.mk"
        rules.parent.mkdir(parents=True)
        rules.write_text("preview:\n\t@echo stale-preview\n")
    tools = tmp_path / "tools"
    tools.mkdir()
    if cli_support != "missing":
        executable = tools / "asta"
        executable.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = --version ]; then exit 0; fi\n'
            + (
                "echo 'No such command: workspace' >&2\nexit 2\n"
                if cli_support == "no-workspace"
                else 'if [ "$3" = --help ]; then echo "Usage: asta workspace sync [OPTIONS]"; exit 0; fi\n'
                'echo "No such option: --check-selection" >&2\nexit 2\n'
            )
        )
        executable.chmod(0o755)
    before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    result = subprocess.run(
        [shutil.which("make"), "preview"],
        cwd=project,
        env={"PATH": str(tools) + ":/usr/bin:/bin"},
        text=True,
        capture_output=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert (
        "Install an Asta CLI with 'workspace sync --check-selection' support"
        in result.stderr
    )
    assert "ref containing root-workflow support" in result.stderr
    assert "No such command" not in result.stderr
    assert "No such option" not in result.stderr
    assert "not found" not in result.stderr
    assert "stale-preview" not in result.stdout
    assert {p: p.read_bytes() for p in project.rglob("*") if p.is_file()} == before


def test_sync_parses_the_saved_workflow_snapshot(tmp_path, monkeypatch):
    project = project_with_ref(tmp_path, "main")
    workflow = project / workspace_module.WORKFLOW_FILE
    original = workflow.read_bytes()
    read_text = Path.read_text

    def concurrent_read(path, *args, **kwargs):
        if path == workflow:
            # An edit/revert between separate reads must not select different
            # rules from those named by the saved workflow snapshot.
            return original.decode().replace("@main", "@other")
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", concurrent_read)
    calls = []

    def fetch(repository, ref):
        calls.append((repository, ref))
        return b"rules", _archive({})

    monkeypatch.setattr(workspace_module, "load_asset", fetch)
    result = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(project)])
    assert result.exit_code == 0, result.output
    assert calls == [("allenai/asta-plugins", "main")]
    assert workflow.read_bytes() == original
    assert (
        json.loads((project / ".asta/cache/workspace.json").read_text())["ref"]
        == "main"
    )


@pytest.mark.parametrize("site_dir", [".", "site"])
@pytest.mark.parametrize(
    "command", [["sync"], ["sync", "--check-selection"], ["bump-pin"]]
)
def test_deeply_nested_workflow_reports_validation_error(
    tmp_path, monkeypatch, site_dir, command
):
    root = project_with_ref(tmp_path, "main")
    (root / ".git").mkdir()
    workflow = root / workspace_module.WORKFLOW_FILE
    workflow.write_text(
        workflow.read_text()
        + "    with:\n      site-dir: site\nignored: "
        + "[" * 1500
        + "value"
        + "]" * 1500
        + "\n"
    )
    project = root / site_dir
    project.mkdir(exist_ok=True)
    original = workflow.read_bytes()
    monkeypatch.setattr(
        workspace_module, "load_asset", lambda *_: pytest.fail("must not fetch")
    )
    result = CliRunner().invoke(cli, ["workspace", *command, "--project", str(project)])
    assert result.exit_code == 1
    assert "Invalid YAML" in result.output
    assert workflow.read_bytes() == original
    assert not (project / ".asta").exists()


@pytest.mark.parametrize("root_source", ["absent", "unrelated"])
@pytest.mark.parametrize(
    "command", [["sync"], ["sync", "--check-selection"], ["bump-pin"]]
)
def test_missing_subfolder_workflow_explains_root_site_input(
    tmp_path, monkeypatch, root_source, command
):
    root = project_with_ref(tmp_path, "main")
    (root / ".git").mkdir()
    if root_source == "absent":
        (root / workspace_module.WORKFLOW_FILE).unlink()
    project = root / "site"
    project.mkdir()
    monkeypatch.setattr(
        workspace_module, "load_asset", lambda *_: pytest.fail("must not fetch")
    )
    result = CliRunner().invoke(cli, ["workspace", *command, "--project", str(project)])
    assert result.exit_code == 1
    assert f"Missing {project / workspace_module.WORKFLOW_FILE}" in result.output
    assert "repository root" in result.output
    assert "with.site-dir" in result.output
    assert not (project / ".asta").exists()


@pytest.mark.parametrize(
    "goals", [("catalogue",), ("pull",), ("catalogue", "pull"), ("dev", "catalogue")]
)
def test_thin_makefile_local_goals_need_no_cli(tmp_path: Path, goals) -> None:
    make = shutil.which("make")
    if make is None:
        pytest.skip("make not installed")
    project = tmp_path / "project"
    project.mkdir()
    source = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets/Makefile.managed"
    )
    (project / "Makefile").write_text(
        "ASTA_WORKSPACE_LOCAL_GOALS := catalogue pull\n"
        + source.read_text()
        + "\ncatalogue pull:\n\t@echo project-only\n"
    )
    result = subprocess.run(
        [make, "-n", *goals],
        cwd=project,
        env={"PATH": "/usr/bin:/bin"},
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert "project-only" in result.stdout
    assert not (project / ".asta").exists()


@pytest.mark.parametrize(
    "goals", [(), ("preview", "catalogue"), ("catalogue", "preview")]
)
def test_thin_makefile_local_goals_do_not_skip_shared_targets(
    tmp_path: Path, goals
) -> None:
    make = shutil.which("make")
    if make is None:
        pytest.skip("make not installed")
    project = project_with_ref(tmp_path, "latest")
    source = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets/Makefile.managed"
    )
    (project / "Makefile").write_text(
        "ASTA_WORKSPACE_LOCAL_GOALS := catalogue\n"
        + source.read_text()
        + "\ncatalogue:\n\t@echo project-only\n"
    )
    result = subprocess.run(
        [make, *goals],
        cwd=project,
        env={"PATH": "/usr/bin:/bin"},
        text=True,
        capture_output=True,
    )
    assert result.returncode != 0
    assert "Install the Asta CLI" in result.stderr


def test_thin_makefile_local_override_precedes_local_goals(tmp_path: Path) -> None:
    make = shutil.which("make")
    if make is None:
        pytest.skip("make not installed")
    project = tmp_path / "project"
    project.mkdir()
    source = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets/Makefile.managed"
    )
    (project / "Makefile").write_text(
        "ASTA_WORKSPACE_LOCAL_GOALS := catalogue\n" + source.read_text()
    )
    (project / "workspace.mk").write_text("catalogue:\n\t@echo customized\n")
    result = subprocess.run(
        [make, "catalogue"],
        cwd=project,
        env={"PATH": "/usr/bin:/bin"},
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert "customized" in result.stdout
    assert not (project / ".asta").exists()


def test_full_and_managed_makefiles_share_their_build_recipes() -> None:
    assets = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets"
    )

    def recipe(source: str, target: str) -> str:
        lines = source.splitlines()
        start = next(i for i, line in enumerate(lines) if line.startswith(f"{target}:"))
        commands = []
        for line in lines[start + 1 :]:
            if line.startswith("\t"):
                commands.append(line)
            elif commands:
                break
        return "\n".join(commands)

    full = (assets / "Makefile").read_text()
    managed = (assets / "workspace.mk").read_text()
    for target in (
        "preview",
        "render",
        "clean",
        "dev",
        "deployed-url",
        "preview-baseline",
        "preview-ready",
    ):
        shared = recipe(managed, target).replace(
            "$(call workspace_script,wait-for-preview.sh)",
            "scripts/wait-for-preview.sh",
        )
        assert recipe(full, target) == shared, target
    thin = (assets / "Makefile.managed").read_text()
    assert recipe(thin, "dev") == recipe(managed, "dev")
    assert recipe(full, "check") == "\tsh scripts/quarto-check.sh"
    assert "workspace_script,quarto-check.sh" in recipe(
        managed, "workspace-shared-check"
    )
    assert "ASTA_WORKSPACE_ARCHIVE" in recipe(managed, "workspace-assets")
    assert "ASTA_WORKSPACE_ARCHIVE" not in recipe(full, "workspace-assets")


@pytest.mark.parametrize(
    "scenario", ["same repo", "fork", "no PR", "detached", "invalid remote", "main"]
)
def test_deployed_url_uses_rest_with_the_pushed_branch(tmp_path: Path, scenario: str):
    for command in ("make", "jq"):
        if shutil.which(command) is None:
            pytest.skip(f"{command} not installed")

    repo = tmp_path / "workspace"
    repo.mkdir()
    branch = "main" if scenario == "main" else "topic/quarto+tex&refs#1"
    commands = [
        ["init", "-q", "-b", branch],
        [
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "Start workspace",
            "--allow-empty",
        ],
        ["remote", "add", "origin", "https://github.com/base/workspace.git"],
    ]
    head = f"base:{branch}"
    if scenario == "fork":
        commands.extend(
            [
                ["remote", "add", "fork", "https://github.com/base/workspace.git"],
                [
                    "remote",
                    "set-url",
                    "--push",
                    "fork",
                    "git@github.com:author/workspace.git",
                ],
                ["config", f"branch.{branch}.pushRemote", "fork"],
                ["config", "remote.fork.push", "refs/heads/*:refs/heads/published/*"],
            ]
        )
        head = f"author:published/{branch}"
    elif scenario == "detached":
        commands.append(["switch", "--quiet", "--detach"])
    elif scenario == "invalid remote":
        commands.append(["remote", "set-url", "--push", "origin", "invalid-repo"])
    for command in commands:
        subprocess.run(["git", *command], cwd=repo, check=True)

    review_url = "https://github.com/base/workspace/pull/7"
    preview_url = "https://base.github.io/workspace/pr-preview/pr-7/"
    data = {
        "repo": {"owner": {"login": "base"}, "name": "workspace"},
        "pulls": [] if scenario == "no PR" else [{"number": 7, "html_url": review_url}],
        "comments-1": [
            {
                "user": {"login": "github-actions[bot]"},
                "body": "📄 Preview: https://base.github.io/workspace/old/",
            }
        ],
        "comments-2": [
            {
                "user": {"login": "github-actions[bot]"},
                "body": f"Deployment details\r\n📄 Preview: {preview_url}\r\n🔎 What changed: {preview_url}what-changed.html",
            },
            {
                "user": {"login": "someone"},
                "body": "📄 Preview: https://example.org/",
            },
            {"user": {"login": "github-actions[bot]"}, "body": None},
        ],
    }
    for name, payload in data.items():
        (tmp_path / f"{name}.json").write_text(json.dumps(payload))

    gh = tmp_path / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        '[ "$1" = api ]\n'
        'case "$2" in\n'
        "  'repos/{owner}/{repo}')\n"
        '    [ "$3" = "--jq" ]\n'
        '    jq -r "$4" "$FIXTURES/repo.json";;\n'
        "  'repos/{owner}/{repo}/pulls')\n"
        '    [ "$3 $4 $5 $6 $7" = "-X GET -f state=open -f" ]\n'
        f'    [ "$8" = {shlex.quote(f"head={head}")} ]\n'
        '    [ "$9" = "--jq" ]\n'
        '    jq -r "${10}" "$FIXTURES/pulls.json";;\n'
        "  'repos/{owner}/{repo}/issues/7/comments')\n"
        '    [ "$3 $4" = "--paginate --jq" ]\n'
        '    jq -r "$5" "$FIXTURES/comments-1.json" "$FIXTURES/comments-2.json";;\n'
        "  *) exit 1;;\n"
        "esac\n"
    )
    gh.chmod(0o755)
    rules = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets/workspace.mk"
    )
    result = subprocess.run(
        ["make", "-f", str(rules), "deployed-url"],
        cwd=repo,
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "FIXTURES": str(tmp_path)},
        capture_output=True,
    )
    errors = {
        "no PR": f"No PR for {branch} yet",
        "detached": "Check out the branch used to open the PR",
        "invalid remote": "Could not determine the GitHub owner for push remote origin",
    }
    if scenario in errors:
        assert result.returncode != 0
        assert errors[scenario] in result.stderr.decode()
        assert result.stdout == b""
    elif scenario == "main":
        assert result.returncode == 0, result.stderr
        assert result.stdout == b"https://base.github.io/workspace/\n"
    else:
        assert result.returncode == 0, result.stderr
        assert (
            result.stdout.decode() == f"PR: {review_url}\n📄 Preview: {preview_url}\n"
        )


def test_shared_workflow_installs_cli_from_its_own_commit_for_all_projects() -> None:
    workflow = (
        Path(__file__).resolve().parents[2]
        / ".github/workflows/workspace-quarto-site.yml"
    ).read_text()
    steps = yaml.load(workflow, Loader=yaml.BaseLoader)["jobs"]["build"]["steps"]
    installs = [step for step in steps if "uv tool install" in step.get("run", "")]
    assert len(installs) == 1
    install = installs[0]
    assert "if" not in install
    # A failed install warns instead of failing the job, so the deploy still runs.
    lines = [
        line.strip()
        for line in install["run"].splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines[0] == (
        'if uv tool install "git+https://github.com/${{ job.workflow_repository }}'
        '.git@${{ steps.workflow-commit.outputs.sha }}"; then'
    )
    assert lines[1] == 'uv tool dir --bin >> "$GITHUB_PATH"'
    assert lines[2] == "else"
    assert lines[3].startswith('echo "::warning::')
    assert lines[4:] == ["fi"]
    assert (
        "ASTA_WORKSPACE_RESOLVED_SHA: ${{ steps.workflow-commit.outputs.sha }}"
        in workflow
    )
    assert (
        "ASTA_WORKSPACE_RESOLVED_REPOSITORY: ${{ job.workflow_repository }}" in workflow
    )
    assert "git+https://github.com/${{ job.workflow_repository }}.git@" in workflow


def test_managed_archive_supplies_evidence_extension(
    tmp_path: Path, monkeypatch
) -> None:
    if shutil.which("make") is None:
        pytest.skip("make not installed")
    project = project_with_ref(tmp_path, "main")
    assets = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets"
    )
    (project / "Makefile").write_text((assets / "Makefile.managed").read_text())
    archive_file = io.BytesIO()
    with tarfile.open(fileobj=archive_file, mode="w:gz") as bundle:
        payload = b"evidence filter\n"
        member = tarfile.TarInfo(
            "asta-plugins-test/plugins/asta-tools/skills/workspace/assets/"
            "_extensions/evidence/snippet.lua"
        )
        member.size = len(payload)
        bundle.addfile(member, io.BytesIO(payload))
    monkeypatch.setattr(
        workspace_module,
        "load_asset",
        lambda *_args: (
            (assets / "workspace.mk").read_bytes(),
            archive_file.getvalue(),
        ),
    )
    result = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(project)])
    assert result.exit_code == 0, result.output

    built = subprocess.run(
        ["make", "workspace-assets"], cwd=project, text=True, capture_output=True
    )
    assert built.returncode == 0, built.stderr
    assert (project / "_extensions/evidence/snippet.lua").read_bytes() == payload


def test_repository_archive_fits_workspace_sync_limits() -> None:
    root = Path(__file__).resolve().parents[2]
    archive = subprocess.run(
        ["git", "archive", "--format=tar.gz", "HEAD"],
        cwd=root,
        capture_output=True,
        check=True,
    ).stdout
    assert len(archive) < workspace_module.MAX_ARCHIVE_BYTES
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as bundle:
        members = bundle.getmembers()
    assert len(members) < 10000
    assert (
        sum(member.size for member in members) < workspace_module.MAX_UNCOMPRESSED_BYTES
    )


def test_archive_reader_accepts_only_the_expected_regular_file(monkeypatch) -> None:
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as bundle:
        payload = b"check:\n\t@true\n"
        entry = tarfile.TarInfo("asta-plugins-test/" + workspace_module.ASSET)
        entry.size = len(payload)
        bundle.addfile(entry, io.BytesIO(payload))
        nested = tarfile.TarInfo("asta-plugins-test/fixture/" + workspace_module.ASSET)
        nested.size = len(payload)
        bundle.addfile(nested, io.BytesIO(payload))

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def read(self, *_):
            return archive.getvalue()

    monkeypatch.setattr(
        workspace_module, "urlopen", lambda *_args, **_kwargs: Response()
    )
    assert workspace_module.load_asset("allenai/asta-plugins", "a" * 40) == (
        payload,
        archive.getvalue(),
    )


def test_archive_reader_wraps_incomplete_http_response(monkeypatch) -> None:
    def interrupted(*args, **kwargs):
        raise workspace_module.http.client.IncompleteRead(b"partial")

    monkeypatch.setattr(workspace_module, "urlopen", interrupted)
    with pytest.raises(workspace_module.click.ClickException):
        workspace_module.load_asset("allenai/asta-plugins", "a" * 40)


def test_sync_caches_managed_scripts_from_archive(tmp_path: Path, monkeypatch) -> None:
    project = project_with_ref(tmp_path, "v0.106.0")
    archive = _archive(
        {
            workspace_module.ASSET_DIR + name: f"echo {name}".encode()
            for name in workspace_module.SCRIPTS
        }
    )
    monkeypatch.setattr(workspace_module, "load_asset", lambda r, f: (b"rule", archive))
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    assert runner.invoke(cli, args).exit_code == 0
    for name in workspace_module.SCRIPTS:
        cached = cached_scripts(project) / name
        assert cached.read_bytes() == f"echo {name}".encode()


@pytest.mark.parametrize("mode", ["fresh", "cached", "offline-refresh"])
def test_require_scripts_allows_removal_only_with_working_managed_targets(
    tmp_path: Path, monkeypatch, mode: str
) -> None:
    make = shutil.which("make")
    if make is None:
        pytest.skip("make not installed")
    project = project_with_ref(tmp_path, "main")
    assets = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets"
    )
    (project / "Makefile").write_text((assets / "Makefile.managed").read_text())
    archive = _archive(
        {
            workspace_module.ASSET_DIR + name: (
                (assets / name).read_bytes()
                if name.endswith(".py")
                else f"echo managed-{name}\n".encode()
            )
            for name in workspace_module.SCRIPTS
        }
    )
    monkeypatch.setattr(
        workspace_module,
        "load_asset",
        lambda *_args: ((assets / "workspace.mk").read_bytes(), archive),
    )
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    if mode != "fresh":
        assert runner.invoke(cli, args).exit_code == 0
        (cached_scripts(project) / "quarto-check.sh").unlink()

        def offline(*_args):
            raise workspace_module.click.ClickException("offline")

        monkeypatch.setattr(workspace_module, "load_asset", offline)
    (project / "scripts").mkdir()
    for name in workspace_module.SCRIPTS:
        (project / "scripts" / name).write_text("echo project-copy\n")
    flags = ["--require-scripts"]
    if mode == "offline-refresh":
        flags.append("--refresh")
    checked = runner.invoke(cli, args + flags)
    assert checked.exit_code == 0, checked.output
    for name in workspace_module.SCRIPTS:
        (project / "scripts" / name).unlink()
    built = subprocess.run(
        [make, "-o", "workspace-assets", "check", "preview-baseline", "preview-ready"],
        cwd=project,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    assert "managed-quarto-check.sh" in built.stdout
    assert built.stdout.count("managed-wait-for-preview.sh") == 2


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("source", ["old-rules", "no-scripts", "one-script"])
def test_require_scripts_rejects_unsupported_source_without_changing_project(
    tmp_path: Path, monkeypatch, cached: bool, source: str
) -> None:
    project = project_with_ref(tmp_path, "v0.105.0")
    rules = workspace_module.MANAGED_SCRIPTS_MARKER + b"\ncheck:\n\t@true\n"
    if source == "old-rules":
        rules = b"check:\n\tsh scripts/quarto-check.sh\n"
    scripts = (
        {workspace_module.ASSET_DIR + "quarto-check.sh": b"echo check\n"}
        if source == "one-script"
        else {}
    )
    archive = _archive(scripts, scripts=source == "old-rules")
    monkeypatch.setattr(workspace_module, "load_asset", lambda *_args: (rules, archive))
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    if cached:
        assert runner.invoke(cli, args).exit_code == 0
    (project / "scripts").mkdir()
    custom = project / "scripts/quarto-check.sh"
    custom.write_text("customized\n")
    before = {
        p.relative_to(project): p.read_bytes()
        for p in project.rglob("*")
        if p.is_file()
    }
    result = runner.invoke(cli, args + ["--require-scripts"])
    assert result.exit_code != 0
    assert "keep the project scripts or select a newer ref" in result.output
    after = {
        p.relative_to(project): p.read_bytes()
        for p in project.rglob("*")
        if p.is_file()
    }
    assert before == after


def test_require_scripts_does_not_certify_local_rules_override(tmp_path: Path) -> None:
    project = project_with_ref(tmp_path, "main")
    (project / "workspace.mk").write_text("check:\n\tsh scripts/custom.sh\n")
    result = CliRunner().invoke(
        cli, ["workspace", "sync", "--project", str(project), "--require-scripts"]
    )
    assert result.exit_code != 0
    assert "Local workspace.mk overrides managed rules" in result.output
    assert not (project / ".asta").exists()


@pytest.mark.parametrize(
    "damage", ["missing", "corrupt", "legacy-manifest", "legacy-layout"]
)
@pytest.mark.parametrize("refresh", [False, True])
def test_sync_repairs_scripts_offline_from_verified_archive(
    tmp_path: Path, monkeypatch, damage: str, refresh: bool
) -> None:
    project = project_with_ref(tmp_path, "main")
    payloads = {name: f"echo {name}".encode() for name in workspace_module.SCRIPTS}
    archive = _archive(
        {workspace_module.ASSET_DIR + name: data for name, data in payloads.items()}
    )
    monkeypatch.setattr(workspace_module, "load_asset", lambda r, f: (b"rule", archive))
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    assert runner.invoke(cli, args).exit_code == 0
    cache = project / ".asta/cache"
    rules = (cache / "workspace.mk").read_bytes()
    script = cached_scripts(project) / "quarto-check.sh"
    if damage == "missing":
        script.unlink()
    elif damage == "corrupt":
        script.write_text("corrupt")
    elif damage == "legacy-manifest":
        manifest = cache / "workspace.json"
        state = json.loads(manifest.read_text())
        del state["scripts"]
        manifest.write_text(json.dumps(state))
        shutil.rmtree(cache / "scripts")
    else:
        manifest = cache / "workspace.json"
        state = json.loads(manifest.read_text())
        generation = cached_scripts(project)
        for name in payloads:
            (generation / name).rename(cache / "scripts" / name)
        generation.rmdir()
        rules = rules.split(b"\n", 1)[1]
        (cache / "workspace.mk").write_bytes(rules)
        state["sha256"] = workspace_module.hashlib.sha256(rules).hexdigest()
        manifest.write_text(json.dumps(state))
    (project / "scripts").mkdir()
    override = project / "scripts/quarto-check.sh"
    override.write_text("custom check")
    calls = []

    def offline(*_args):
        calls.append(True)
        raise workspace_module.click.ClickException("offline")

    monkeypatch.setattr(workspace_module, "load_asset", offline)
    result = runner.invoke(cli, args + (["--refresh"] if refresh else []))
    assert result.exit_code == 0, result.output
    assert len(calls) == int(refresh)
    if damage == "legacy-layout":
        assert (cache / "workspace.mk").read_bytes().endswith(rules)
    else:
        assert (cache / "workspace.mk").read_bytes() == rules
    assert override.read_text() == "custom check"
    for name, data in payloads.items():
        assert (cached_scripts(project) / name).read_bytes() == data
    assert json.loads((cache / "workspace.json").read_text())["scripts"] == (
        workspace_module._scripts_state(
            cached_scripts(project), {name: "" for name in payloads}
        )
    )
    assert runner.invoke(cli, args).exit_code == 0
    assert len(calls) == int(refresh)


@pytest.mark.parametrize("invalid", ["archive", "ref", "source-sha", "repository"])
def test_script_repair_rejects_unverified_or_mismatched_cache(
    tmp_path: Path, monkeypatch, invalid: str
) -> None:
    project = project_with_ref(tmp_path, "main")
    archive = _archive(
        {
            workspace_module.ASSET_DIR + name: b"script"
            for name in workspace_module.SCRIPTS
        }
    )
    monkeypatch.setattr(workspace_module, "load_asset", lambda r, f: (b"rule", archive))
    args = ["workspace", "sync", "--project", str(project)]
    runner = CliRunner()
    assert runner.invoke(cli, args).exit_code == 0
    missing = cached_scripts(project) / "quarto-check.sh"
    missing.unlink()
    if invalid == "archive":
        next((project / ".asta/cache/archives").iterdir()).write_bytes(b"corrupt")
    elif invalid == "source-sha":
        monkeypatch.setenv("ASTA_WORKSPACE_RESOLVED_SHA", "a" * 40)
    else:
        workflow = project / ".github/workflows/docs.yml"
        old, new = (
            ("@main", "@latest") if invalid == "ref" else ("allenai/", "example/")
        )
        workflow.write_text(workflow.read_text().replace(old, new))

    def offline(*_args):
        raise workspace_module.click.ClickException("offline")

    monkeypatch.setattr(workspace_module, "load_asset", offline)
    result = runner.invoke(cli, args)
    assert result.exit_code != 0
    assert "offline" in result.output
    assert not missing.exists()


def cached_scripts(project: Path) -> Path:
    state = json.loads((project / ".asta/cache/workspace.json").read_text())
    return project / ".asta/cache/scripts" / state["archive_sha256"]


@pytest.mark.parametrize(
    "digest", ["../outside", "/outside", "$(shell false)", "A" * 64, None, 123]
)
def test_invalid_archive_digest_cannot_certify_or_repair_cache(
    tmp_path: Path, monkeypatch, digest
) -> None:
    project = project_with_ref(tmp_path, "main")
    rules = workspace_module.MANAGED_SCRIPTS_MARKER + b"\n"
    monkeypatch.setattr(
        workspace_module, "load_asset", lambda *_: (rules, _archive({}))
    )
    args = ["workspace", "sync", "--project", str(project), "--require-scripts"]
    runner = CliRunner()
    assert runner.invoke(cli, args).exit_code == 0
    missing = cached_scripts(project) / "quarto-check.sh"
    missing.unlink()
    manifest = project / ".asta/cache/workspace.json"
    state = json.loads(manifest.read_text())
    state["archive_sha256"] = digest
    manifest.write_text(json.dumps(state))
    before = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}

    def offline(*_args):
        raise workspace_module.click.ClickException("offline")

    monkeypatch.setattr(workspace_module, "load_asset", offline)
    result = runner.invoke(cli, args)
    assert result.exit_code != 0
    assert "offline" in result.output
    assert not missing.exists()
    assert before == {
        path: path.read_bytes() for path in project.rglob("*") if path.is_file()
    }


@pytest.mark.parametrize("present", [[], ["quarto-check.sh"]])
def test_sync_accepts_older_archives_with_missing_scripts(
    tmp_path, monkeypatch, present
) -> None:
    project = project_with_ref(tmp_path, "v0.105.0")
    archive = _archive(
        {workspace_module.ASSET_DIR + name: b"echo old" for name in present},
        scripts=False,
    )
    monkeypatch.setattr(workspace_module, "load_asset", lambda *_: (b"rule", archive))
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    result = runner.invoke(cli, args)
    assert result.exit_code == 0, result.output
    state = json.loads((project / ".asta/cache/workspace.json").read_text())
    assert set(state["scripts"]) == set(present)
    monkeypatch.setattr(
        workspace_module, "load_asset", lambda *_: pytest.fail("offline cache fetched")
    )
    assert runner.invoke(cli, args).exit_code == 0


@pytest.mark.parametrize("mode", ["fresh", "cached", "offline-refresh"])
def test_require_scripts_accepts_pre_viewer_managed_rules(tmp_path, monkeypatch, mode):
    project = project_with_ref(tmp_path, "older-managed-release")
    rules = workspace_module.MANAGED_SCRIPTS_MARKER + b"\ncheck:\n\t@true\n"
    archive = _archive(
        {
            workspace_module.ASSET_DIR + name: b"echo old"
            for name in workspace_module.CHECK_SCRIPTS
        },
        scripts=False,
    )
    monkeypatch.setattr(workspace_module, "load_asset", lambda *_: (rules, archive))
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    if mode != "fresh":
        assert runner.invoke(cli, args).exit_code == 0

        def offline(*_args):
            raise workspace_module.click.ClickException("offline")

        monkeypatch.setattr(workspace_module, "load_asset", offline)
    result = runner.invoke(
        cli,
        args
        + ["--require-scripts"]
        + (["--refresh"] if mode == "offline-refresh" else []),
    )
    assert result.exit_code == 0, result.output
    assert set(
        json.loads((project / ".asta/cache/workspace.json").read_text())["scripts"]
    ) == set(workspace_module.CHECK_SCRIPTS)


@pytest.mark.parametrize("cached", [False, True])
def test_require_scripts_accepts_viewer_rules_without_optional_diff(
    tmp_path, monkeypatch, cached
):
    project = project_with_ref(tmp_path, "pre-local-diff-release")
    rules = workspace_module.MANAGED_SCRIPTS_MARKER + b"\nworkspace-viewers:\n\t@true\n"
    required = workspace_module.CHECK_SCRIPTS + workspace_module.VIEWER_SCRIPTS
    archive = _archive(
        {workspace_module.ASSET_DIR + name: b"script" for name in required},
        scripts=False,
    )
    monkeypatch.setattr(workspace_module, "load_asset", lambda *_: (rules, archive))
    args = ["workspace", "sync", "--project", str(project), "--require-scripts"]
    runner = CliRunner()
    assert runner.invoke(cli, args).exit_code == 0
    if cached:
        monkeypatch.setattr(
            workspace_module, "load_asset", lambda *_: pytest.fail("unexpected fetch")
        )
        assert runner.invoke(cli, args).exit_code == 0
    state = json.loads((project / ".asta/cache/workspace.json").read_text())
    assert set(state["scripts"]) == set(required)
    assert workspace_module.DIFF_SCRIPT not in state["scripts"]


@pytest.mark.parametrize("cached", [False, True])
def test_viewer_rules_require_the_viewer_helpers(tmp_path, monkeypatch, cached):
    project = project_with_ref(tmp_path, "main")
    rules = workspace_module.MANAGED_SCRIPTS_MARKER + b"\nworkspace-viewers:\n\t@true\n"
    archive = _archive(
        {
            workspace_module.ASSET_DIR + name: b"echo check"
            for name in workspace_module.CHECK_SCRIPTS
        },
        scripts=False,
    )
    monkeypatch.setattr(workspace_module, "load_asset", lambda *_: (rules, archive))
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    if cached:
        assert runner.invoke(cli, args).exit_code == 0
    result = runner.invoke(cli, args + ["--require-scripts"])
    assert result.exit_code != 0
    assert "does not support all managed workspace scripts" in result.output


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
def test_missing_managed_script_reports_sync_guidance(tmp_path: Path) -> None:
    assets = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets"
    )
    shutil.copy(assets / "workspace.mk", tmp_path / "Makefile")
    result = subprocess.run(
        ["make", "-s", "preview-ready"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "update the Asta CLI" in result.stderr
    assert "asta workspace sync --refresh" in result.stderr
    assert "add scripts/wait-for-preview.sh to customize it" in result.stderr


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
@pytest.mark.parametrize("committed", [False, True])
def test_workspace_rules_prefer_committed_script(tmp_path: Path, committed) -> None:
    assets = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets"
    )
    shutil.copy(assets / "workspace.mk", tmp_path / "workspace.mk")
    cached = tmp_path / ".asta/cache/scripts/wait-for-preview.sh"
    cached.parent.mkdir(parents=True)
    cached.write_text('echo "cached $1"\n')
    if committed:
        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts/wait-for-preview.sh").write_text('echo "project $1"\n')
    result = subprocess.run(
        ["make", "-s", "-f", "workspace.mk", "preview-ready"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == ("project wait" if committed else "cached wait")


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
@pytest.mark.parametrize("interrupted_at", ["script", "rules", "manifest", None])
def test_refresh_keeps_rules_and_scripts_on_one_version(
    tmp_path, monkeypatch, interrupted_at
) -> None:
    project = project_with_ref(tmp_path, "main")
    version = 1

    def fetch(*_args):
        rules = (
            f"probe:\n\t@echo rules-{version}\n"
            "\t@sh $(ASTA_WORKSPACE_SCRIPTS)/quarto-check.sh\n"
        ).encode()
        archive = _archive(
            {
                workspace_module.ASSET: rules,
                workspace_module.ASSET_DIR
                + "quarto-check.sh": f"echo script-{version}\n".encode(),
            }
        )
        return rules, archive

    monkeypatch.setattr(workspace_module, "load_asset", fetch)
    runner = CliRunner()
    args = ["workspace", "sync", "--project", str(project)]
    assert runner.invoke(cli, args).exit_code == 0
    old_scripts = cached_scripts(project)
    old_rules = (project / ".asta/cache/workspace.mk").read_bytes()
    write = workspace_module._atomic_write
    version = 2

    def interrupt(path, data):
        if (
            (interrupted_at == "script" and path.name == "wait-for-preview.sh")
            or (interrupted_at == "rules" and path.name == "workspace.mk")
            or (interrupted_at == "manifest" and path.name == "workspace.json")
        ):
            raise OSError("interrupted")
        write(path, data)

    monkeypatch.setattr(workspace_module, "_atomic_write", interrupt)
    result = runner.invoke(cli, args + ["--refresh"])
    assert (result.exit_code == 0) == (interrupted_at is None)
    assert (old_scripts / "quarto-check.sh").read_text() == "echo script-1\n"
    old_reader = project / "old-rules.mk"
    old_reader.write_bytes(old_rules)
    for path, expected in (
        (old_reader, 1),
        (
            project / ".asta/cache/workspace.mk",
            2 if interrupted_at in ("manifest", None) else 1,
        ),
    ):
        result = subprocess.run(
            ["make", "-s", "-f", str(path), "probe"],
            cwd=project,
            text=True,
            capture_output=True,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout == f"rules-{expected}\nscript-{expected}\n"


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
def test_ejected_rules_and_scripts_work_without_cli_or_cache(tmp_path) -> None:
    assets = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets"
    )
    shutil.copy(assets / "workspace.mk", tmp_path / "workspace.mk")
    (tmp_path / "Makefile").write_text("include workspace.mk\n")
    (tmp_path / "scripts").mkdir()
    for name in workspace_module.SCRIPTS:
        (tmp_path / "scripts" / name).write_bytes(
            (assets / name).read_bytes()
            if name.endswith(".py")
            else f'echo "ejected-{name} $1"\n'.encode()
        )
    result = subprocess.run(
        [
            shutil.which("make"),
            "-s",
            "-o",
            "workspace-assets",
            "check",
            "preview-baseline",
            "preview-ready",
        ],
        cwd=tmp_path,
        env={"PATH": system_tools_path(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "ejected-quarto-check.sh ",
        "ejected-wait-for-preview.sh baseline",
        "ejected-wait-for-preview.sh wait",
    ]
    assert not (tmp_path / ".asta").exists()


@pytest.mark.parametrize("name", workspace_module.SCRIPTS)
def test_empty_archived_script_is_rejected(name) -> None:
    with pytest.raises(
        workspace_module.click.ClickException, match="Empty or oversized"
    ):
        workspace_module.load_scripts(
            _archive({workspace_module.ASSET_DIR + name: b""})
        )


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
def test_full_makefile_preview_helpers_need_no_cli_or_cache(tmp_path) -> None:
    assets = (
        Path(__file__).resolve().parents[2]
        / "plugins/asta-tools/skills/workspace/assets"
    )
    shutil.copy(assets / "Makefile", tmp_path / "Makefile")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/wait-for-preview.sh").write_text('echo "project $1"\n')
    for target, expected in [
        ("preview-baseline", "baseline"),
        ("preview-ready", "wait"),
    ]:
        result = subprocess.run(
            [shutil.which("make"), "-s", target],
            cwd=tmp_path,
            env={"PATH": "/usr/bin:/bin"},
            text=True,
            capture_output=True,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == f"project {expected}"
    assert not (tmp_path / ".asta").exists()


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
@pytest.mark.parametrize("goal", ["preview", "render", "check"])
def test_local_managed_viewer_precedes_render_and_preserves_custom_pages(
    tmp_path, monkeypatch, goal
):
    project = project_with_ref(tmp_path, "main")
    assets = Path("plugins/asta-tools/skills/workspace/assets").resolve()
    (project / "Makefile").write_text((assets / "Makefile.managed").read_text())
    papers = ("paper", "research/nested")
    for name in papers:
        directory = project / name
        directory.mkdir(parents=True)
        (directory / "main.tex").write_text("paper source")
        (directory / "latexmkrc").write_text("# config")
    custom = project / "research/nested/html/index.qmd"
    custom.parent.mkdir()
    custom.write_text("custom viewer")
    for name in workspace_module.SCRIPTS:
        assert (assets / name).is_file(), f"Missing managed asset: {name}"
    archive = _archive(
        {
            workspace_module.ASSET_DIR + name: (assets / name).read_bytes()
            for name in workspace_module.SCRIPTS
        }
    )
    monkeypatch.setattr(
        workspace_module,
        "load_asset",
        lambda *_: ((assets / "workspace.mk").read_bytes(), archive),
    )
    synced = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(project)])
    assert synced.exit_code == 0, synced.output
    # Check the consumer sees the generated page before rendering an explicit list.
    tools = project / "bin"
    tools.mkdir()
    quarto = tools / "quarto"
    quarto.write_text(
        "#!/bin/sh\ntest -f paper/html/index.qmd || exit 9\necho rendered\n"
    )
    quarto.chmod(0o755)
    checker = project / "scripts/quarto-check.sh"
    checker.parent.mkdir()
    checker.write_text("test -f paper/html/index.qmd || exit 9\necho checked\n")
    (project / ".gitignore").write_text(".asta/cache/\n/paper/html/index.qmd\n")
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    result = subprocess.run(
        ["make", "-o", "workspace-assets", goal],
        cwd=project,
        env={**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"]},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert (project / "paper/html/index.qmd").is_file()
    assert custom.read_text() == "custom viewer"
    assert (
        subprocess.run(
            ["git", "check-ignore", "-q", "paper/html/index.qmd"], cwd=project
        ).returncode
        == 0
    )


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
def test_local_viewer_discovery_failure_prevents_generation(tmp_path):
    assets = Path("plugins/asta-tools/skills/workspace/assets").resolve()
    (tmp_path / "Makefile").write_text((assets / "workspace.mk").read_text())
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "paper-discovery.py").write_text(
        "import json\nprint(json.dumps({'papers': ['paper']}))\nraise SystemExit(1)\n"
    )
    (scripts / "paper-viewer.py").write_text(
        'from pathlib import Path\nPath("unexpected").touch()\n'
    )
    result = subprocess.run(
        ["make", "workspace-viewers"], cwd=tmp_path, capture_output=True, text=True
    )
    assert result.returncode != 0
    assert not (tmp_path / "unexpected").exists()


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
@pytest.mark.parametrize("paper", [False, True])
def test_older_cli_cache_keeps_existing_projects_working(tmp_path, paper):
    assets = Path("plugins/asta-tools/skills/workspace/assets").resolve()
    (tmp_path / "Makefile").write_text((assets / "workspace.mk").read_text())
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "quarto-check.sh").write_text("echo checked\n")
    if paper:
        (tmp_path / "paper").mkdir()
        (tmp_path / "paper/main.tex").write_text("source")
    result = subprocess.run(
        ["make", "-o", "workspace-assets", "check"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "checked" in result.stdout
    assert ("--require-scripts" in result.stderr) == paper


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
def test_local_viewer_skips_without_python_and_keeps_existing_pages(tmp_path):
    assets = Path("plugins/asta-tools/skills/workspace/assets").resolve()
    (tmp_path / "Makefile").write_text((assets / "workspace.mk").read_text())
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in workspace_module.VIEWER_SCRIPTS:
        (scripts / name).write_bytes((assets / name).read_bytes())
    (scripts / "quarto-check.sh").write_text("echo checked\n")
    existing = tmp_path / "paper/html/index.qmd"
    existing.parent.mkdir(parents=True)
    existing.write_text("custom viewer")
    (tmp_path / "sh").symlink_to(shutil.which("sh"))
    result = subprocess.run(
        [shutil.which("make"), "-s", "-o", "workspace-assets", "check"],
        cwd=tmp_path,
        env={"PATH": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "python3 is unavailable" in result.stderr
    assert existing.read_text() == "custom viewer"


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
def test_local_viewer_accepts_apostrophe_in_cache_path(tmp_path):
    assets = Path("plugins/asta-tools/skills/workspace/assets").resolve()
    (tmp_path / "Makefile").write_text((assets / "workspace.mk").read_text())
    scripts = tmp_path / "cache'custom"
    scripts.mkdir()
    for name in workspace_module.VIEWER_SCRIPTS:
        (scripts / name).write_bytes((assets / name).read_bytes())
    paper = tmp_path / "paper"
    paper.mkdir()
    (paper / "main.tex").write_text("source")
    result = subprocess.run(
        ["make", "-s", "workspace-viewers", "ASTA_WORKSPACE_SCRIPTS=cache'custom"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert (paper / "html/index.qmd").is_file()


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
def test_workflow_viewers_are_not_regenerated_by_managed_check(tmp_path):
    assets = Path("plugins/asta-tools/skills/workspace/assets").resolve()
    (tmp_path / "Makefile").write_text((assets / "workspace.mk").read_text())
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in workspace_module.VIEWER_SCRIPTS:
        (scripts / name).write_text('raise SystemExit("wrong cached version")\n')
    (scripts / "quarto-check.sh").write_text("test -f paper/html/index.qmd\n")
    page = tmp_path / "paper/html/index.qmd"
    page.parent.mkdir(parents=True)
    page.write_text("workflow viewer")
    result = subprocess.run(
        ["make", "-s", "-o", "workspace-assets", "check"],
        cwd=tmp_path,
        env={**os.environ, "ASTA_WORKSPACE_VIEWERS": "0"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert page.read_text() == "workflow viewer"


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
def test_viewer_python_can_be_selected_by_project(tmp_path):
    assets = Path("plugins/asta-tools/skills/workspace/assets").resolve()
    (tmp_path / "Makefile").write_text((assets / "workspace.mk").read_text())
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in workspace_module.VIEWER_SCRIPTS:
        (scripts / name).write_bytes((assets / name).read_bytes())
    log = tmp_path / "interpreter.log"
    interpreter = tmp_path / "selected-python"
    interpreter.write_text(
        f"#!/bin/sh\necho selected >> {shlex.quote(str(log))}\n"
        f'exec {shlex.quote(sys.executable)} "$@"\n'
    )
    interpreter.chmod(0o755)
    result = subprocess.run(
        ["make", "-s", "workspace-viewers", f"PYTHON={interpreter}"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert log.read_text().splitlines() == ["selected", "selected"]


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
@pytest.mark.parametrize(
    "directory", ["node_modules", "_site", ".asta", "venv", "paper-previews"]
)
def test_missing_helpers_do_not_warn_about_build_or_dependency_papers(
    tmp_path, directory
):
    assets = Path("plugins/asta-tools/skills/workspace/assets").resolve()
    (tmp_path / "Makefile").write_text((assets / "workspace.mk").read_text())
    folder = tmp_path / directory / "example"
    folder.mkdir(parents=True)
    (folder / "main.tex").write_text("dependency paper")
    result = subprocess.run(
        ["make", "-s", "workspace-viewers"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stderr


def test_adopt_asta_theme_upgrades_only_the_scaffold_default(tmp_path: Path) -> None:
    config = tmp_path / "_quarto.yml"
    config.write_text("format:\n  html:\n    theme: cosmo\n    toc: true\n")
    assert workspace_module.adopt_asta_theme(tmp_path)
    text = config.read_text()
    assert "_extensions/asta-theme/light.scss" in text
    assert "respect-user-color-scheme: false" in text
    # Listed first: dark by default.
    assert text.index("      dark:") < text.index("      light:")
    assert "    toc: true\n" in text
    assert not workspace_module.adopt_asta_theme(tmp_path)
    assert config.read_text() == text

    config.write_text("format:\n  html:\n    theme: cosmo\n    css: styles.css\n")
    assert workspace_module.adopt_asta_theme(tmp_path)
    text = config.read_text()
    assert text.count("css:") == 1
    assert (
        "    css:\n      - _extensions/asta-theme/asta.css\n      - styles.css\n"
        in text
    )

    config.write_text(
        "format:\n  html:\n    theme: cosmo\n    css:\n      - a.css\n      - b.css\n"
    )
    assert workspace_module.adopt_asta_theme(tmp_path)
    text = config.read_text()
    assert text.count("css:") == 1
    assert (
        "    css:\n      - _extensions/asta-theme/asta.css\n      - a.css\n      - b.css\n"
        in text
    )

    # A final block-list item with no trailing newline is kept, not dropped.
    config.write_text("format:\n  html:\n    theme: cosmo\n    css:\n      - a.css")
    assert workspace_module.adopt_asta_theme(tmp_path)
    assert (
        "    css:\n      - _extensions/asta-theme/asta.css\n      - a.css\n"
        in config.read_text()
    )

    config.write_text("format:\n  html:\n    theme: flatly\n")
    assert not workspace_module.adopt_asta_theme(tmp_path)
    assert config.read_text() == "format:\n  html:\n    theme: flatly\n"


def test_scaffold_quarto_config_uses_the_managed_asta_theme() -> None:
    root = Path(__file__).resolve().parents[2]
    assets = root / "plugins/asta-tools/skills/workspace/assets"
    for config in (assets / "_quarto.yml", root / "examples/workspace/_quarto.yml"):
        text = config.read_text()
        assert workspace_module.ASTA_THEME in text
        assert workspace_module.ASTA_CSS in text
        assert text.count("    css:") == 1  # a repeated key fails quarto render
    for name in ("light.scss", "dark.scss", "asta.css"):
        assert (assets / "_extensions/asta-theme" / name).is_file()
    # Like a scaffolded workspace, the example fetches these during its build;
    # a checkout must not supply a tracked extension or a development symlink.
    tracked = subprocess.run(
        ["git", "ls-files", "--", "examples/workspace/_extensions"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    assert not tracked.stdout.strip()


@pytest.mark.parametrize(
    "config",
    [
        "format:\n  pdf:\n    theme: cosmo\n",
        "other:\n  html:\n    theme: cosmo\n",
        "format:\n  html:\n    theme: flatly\n  pdf:\n    theme: cosmo\n",
        "format:\n  html:\n    theme: [cosmo, custom.scss]\n",
        "format:\n  html:\n    theme: flatly\n    metadata:\n      theme: cosmo\n",
        "format:\n  html:\n    theme: cosmo\n    include-in-header:\n      text: '<style></style>'\n",
        "format: {html: {theme: cosmo}}\n",
    ],
)
def test_theme_adoption_preserves_project_and_other_format_settings(tmp_path, config):
    path = tmp_path / "_quarto.yml"
    path.write_text(config)
    assert not workspace_module.adopt_asta_theme(tmp_path)
    assert path.read_text() == config


@pytest.mark.parametrize(
    "css", ["styles.css", "[a.css, b.css]", "\n      - a.css\n      - b.css", "null"]
)
@pytest.mark.parametrize("respect_system", [True, False])
def test_theme_adoption_scopes_css_to_html_and_keeps_preferences(
    tmp_path, css, respect_system
):
    import yaml

    path = tmp_path / "_quarto.yml"
    path.write_text(
        "# Project notes\nformat:\n"
        "  pdf:\n    theme: cosmo\n    css: pdf.css\n"
        f"  html:\n    theme: cosmo\n    respect-user-color-scheme: {str(respect_system).lower()}\n"
        f"    css: {css}\n"
        "  revealjs:\n    theme: cosmo\n    css: slides.css\n"
        "website:\n  title: Project\n"
    )
    before = yaml.safe_load(path.read_text())
    assert workspace_module.adopt_asta_theme(tmp_path)
    text = path.read_text()
    after = yaml.safe_load(text)
    assert text.startswith("# Project notes\n")
    assert after["format"]["pdf"] == before["format"]["pdf"]
    assert after["format"]["revealjs"] == before["format"]["revealjs"]
    assert after["website"] == before["website"]
    html = after["format"]["html"]
    assert html["respect-user-color-scheme"] is respect_system
    assert "dark by default" not in text
    own = before["format"]["html"]["css"] or []
    if isinstance(own, str):
        own = [own]
    assert html["css"] == [workspace_module.ASTA_CSS, *own]
    assert not workspace_module.adopt_asta_theme(tmp_path)
    assert path.read_text() == text


@pytest.mark.parametrize(
    "css,files",
    [
        ("styles.css", ["styles.css"]),
        ("[a.css, b.css]", ["a.css", "b.css"]),
        ("\n      - a.css\n      - b.css", ["a.css", "b.css"]),
        ("null", []),
        ("~", []),
        ("[]", []),
    ],
)
def test_theme_adoption_warns_once_about_project_css(tmp_path, capsys, css, files):
    path = tmp_path / "_quarto.yml"
    path.write_text(f"format:\n  html:\n    theme: cosmo\n    css: {css}\n")
    assert workspace_module.adopt_asta_theme(tmp_path)
    warning = capsys.readouterr().err
    if files:
        assert "Review its colors in dark and light mode" in warning
        assert warning.rstrip().endswith(", ".join(files))
    else:
        assert warning == ""
    assert "respect-user-color-scheme: false" in path.read_text()
    assert not workspace_module.adopt_asta_theme(tmp_path)
    assert capsys.readouterr().err == ""


def test_theme_adoption_preserves_utf8_under_ascii_locale(tmp_path):
    path = tmp_path / "_quarto.yml"
    original = "title: Café — 研究\nformat:\n  html:\n    theme: cosmo\n"
    path.write_bytes(original.encode("utf-8"))
    result = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8=0",
            "-c",
            "import sys; from pathlib import Path; "
            "from asta.commands.workspace import adopt_asta_theme; "
            "assert adopt_asta_theme(Path(sys.argv[1]))",
            str(tmp_path),
        ],
        env={**os.environ, "LC_ALL": "C", "PYTHONCOERCECLOCALE": "0"},
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert path.read_bytes().startswith(original.split("format:")[0].encode("utf-8"))
    assert workspace_module.ASTA_CSS in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "missing_asset", [None, "all", *workspace_module.ASTA_THEME_FILES]
)
@pytest.mark.parametrize("mode", ["fresh", "cached", "offline-refresh"])
def test_sync_only_adopts_theme_from_its_selected_archive(
    tmp_path, monkeypatch, missing_asset, mode
):
    project = project_with_ref(tmp_path, "main")
    (project / "Makefile").write_text("include .asta/cache/workspace.mk\n")
    path = project / "_quarto.yml"
    original = "format:\n  html:\n    theme: cosmo\n"
    path.write_text(original)
    theme = (
        {
            f"{workspace_module.ASSET_DIR}_extensions/asta-theme/{name}": b"theme asset"
            for name in workspace_module.ASTA_THEME_FILES
            if name != missing_asset
        }
        if missing_asset != "all"
        else {}
    )
    archive = _archive(theme)
    monkeypatch.setattr(workspace_module, "load_asset", lambda *_: (b"rule", archive))
    args = ["workspace", "sync", "--project", str(project)]
    runner = CliRunner()
    if mode != "fresh":
        assert runner.invoke(cli, args).exit_code == 0
        path.write_text(original)
        if mode == "offline-refresh":

            def offline(*_):
                raise workspace_module.click.ClickException("offline")

            monkeypatch.setattr(workspace_module, "load_asset", offline)
            args += ["--refresh"]
    result = runner.invoke(cli, args)
    assert result.exit_code == 0, result.output
    assert ("_extensions/asta-theme/light.scss" in path.read_text()) is (
        missing_asset is None
    )
    if missing_asset is not None:
        assert path.read_text() == original


def test_sync_local_rules_do_not_adopt_managed_theme(tmp_path):
    (tmp_path / "workspace.mk").write_text("# project rules\n")
    path = tmp_path / "_quarto.yml"
    original = "format:\n  html:\n    theme: cosmo\n"
    path.write_text(original)
    result = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert path.read_text() == original


@pytest.mark.parametrize(
    "header",
    ["custom.html", "[one.html, two.html]", "\n      - one.html\n      - two.html"],
)
def test_theme_adoption_keeps_existing_head_resources(tmp_path, header):
    import yaml

    path = tmp_path / "_quarto.yml"
    path.write_text(
        f"format:\n  html:\n    theme: cosmo\n    include-in-header: {header}\n"
    )
    before = yaml.safe_load(path.read_text())["format"]["html"]["include-in-header"]
    assert workspace_module.adopt_asta_theme(tmp_path)
    after = yaml.safe_load(path.read_text())["format"]["html"]["include-in-header"]
    assert after == [
        workspace_module.ASTA_HEADER,
        *([before] if isinstance(before, str) else before),
    ]


@pytest.mark.parametrize("customized", [False, True])
@pytest.mark.parametrize("previous_ignore", ["", ".asta/cache/\n"])
def test_sync_ignores_fetched_theme_but_preserves_custom_copy(
    tmp_path, monkeypatch, customized, previous_ignore
):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "Makefile").write_text("include .asta/cache/workspace.mk\n")
    (tmp_path / "_quarto.yml").write_text("format:\n  html:\n    theme: cosmo\n")
    (tmp_path / ".gitignore").write_text(previous_ignore)
    if customized:
        extension = tmp_path / "_extensions/asta-theme"
        extension.mkdir(parents=True)
        (extension / "dark.scss").write_text("custom")
        subprocess.run(
            ["git", "-C", str(tmp_path), "add", "_extensions/asta-theme/dark.scss"],
            check=True,
        )
    monkeypatch.setattr(workspace_module, "sync_workspace", lambda *args: b"archive")
    monkeypatch.setattr(workspace_module, "archive_has_asta_theme", lambda *args: True)
    for _ in range(2):
        workspace_module.sync.callback(tmp_path, False, False)
    ignore = (tmp_path / ".gitignore").read_text()
    assert ignore.count("_extensions/asta-theme/") == (0 if customized else 1)
    assert ignore.startswith(previous_ignore)
    assert not ignore.startswith("\n")


@pytest.mark.parametrize(
    "makefile",
    [
        None,
        "workspace-assets:\n\t@echo evidence only\n",
        "# include .asta/cache/workspace.mk\n",
    ],
)
def test_sync_does_not_adopt_theme_without_managed_asset_rules(
    tmp_path, monkeypatch, makefile
):
    project = project_with_ref(tmp_path, "main")
    if makefile is not None:
        (project / "Makefile").write_text(makefile)
    config = project / "_quarto.yml"
    original = "format:\n  html:\n    theme: cosmo\n"
    config.write_text(original)
    archive = _archive(
        {
            f"{workspace_module.ASSET_DIR}_extensions/asta-theme/{name}": b"theme asset"
            for name in workspace_module.ASTA_THEME_FILES
        }
    )
    monkeypatch.setattr(workspace_module, "load_asset", lambda *_: (b"rule", archive))
    result = CliRunner().invoke(cli, ["workspace", "sync", "--project", str(project)])
    assert result.exit_code == 0, result.output
    assert config.read_text() == original
    assert "theme adoption skipped" in result.output.lower()
    assert "include .asta/cache/workspace.mk" in result.output
    assert not (project / ".gitignore").exists()


def test_all_asset_installers_require_the_same_theme_files():
    import re

    assets = Path(__file__).resolve().parents[2] / workspace_module.ASSET_DIR
    for name in ("workspace.mk", "Makefile"):
        match = re.search(r'theme_files="([^"]+)"', (assets / name).read_text())
        assert match is not None
        assert tuple(match[1].split()) == workspace_module.ASTA_THEME_FILES


@pytest.mark.parametrize("ref", ["v0.115.0", "latest"])
def test_selection_check_is_offline_and_leaves_workflow_and_cache_untouched(
    tmp_path, monkeypatch, ref
):
    project = project_with_ref(tmp_path, ref)
    monkeypatch.setattr(
        workspace_module, "load_asset", lambda *_: (b"rule", _archive({}))
    )
    assert (
        CliRunner()
        .invoke(cli, ["workspace", "sync", "--project", str(project)])
        .exit_code
        == 0
    )
    before = {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in project.rglob("*")
        if p.is_file()
    }
    monkeypatch.setattr(
        workspace_module, "load_asset", lambda *_: pytest.fail("check must not fetch")
    )
    monkeypatch.setattr(
        workspace_module.workspace_versions,
        "installed",
        lambda: pytest.fail("check must not probe release"),
    )
    result = CliRunner().invoke(
        cli, ["workspace", "sync", "--check-selection", "--project", str(project)]
    )
    assert result.exit_code == 0, result.output
    assert before == {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in project.rglob("*")
        if p.is_file()
    }


@pytest.mark.parametrize("flag", ["--refresh", "--require-scripts"])
def test_selection_check_rejects_mutating_sync_options(flag):
    result = CliRunner().invoke(cli, ["workspace", "sync", "--check-selection", flag])
    assert result.exit_code == 2
    assert "cannot be combined" in result.output


@pytest.mark.skipif(not shutil.which("make"), reason="requires GNU Make")
@pytest.mark.parametrize("ref", ["v0.115.0", "latest"])
@pytest.mark.parametrize("outer_make", [False, True])
@pytest.mark.parametrize("local_workflow", [False, True])
def test_cached_subfolder_parallel_recursive_make_checks_once_without_sync(
    tmp_path, ref, outer_make, local_workflow
):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    workflow = tmp_path / workspace_module.WORKFLOW_FILE
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        f"jobs:\n  docs:\n    uses: allenai/asta-plugins{workspace_module.WORKFLOW}{ref}\n    with:\n      site-dir: site\n"
    )
    project = tmp_path / "site"
    project.mkdir()
    local = project / workspace_module.WORKFLOW_FILE
    if local_workflow:
        local.parent.mkdir(parents=True)
        local.write_text(
            f"jobs:\n  docs:\n    uses: allenai/asta-plugins{workspace_module.WORKFLOW}v0.114.0\n"
        )
    (project / ".gitignore").write_text(".asta/cache/\n")
    repo = Path(__file__).resolve().parents[2]
    assets = repo / "plugins/asta-tools/skills/workspace/assets"
    (project / "Makefile").write_bytes((assets / "Makefile.managed").read_bytes())
    tools = tmp_path / "tools"
    tools.mkdir()
    log = tools / "calls"
    offline = tools / "offline"
    helper = tools / "cli.py"
    rules = ".PHONY: preview left right leaf\npreview: left right\nleft right:\n\t+$(MAKE) leaf\nleaf:\n\t@echo recursive-build\n"
    helper.write_text(
        "import sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(repo / 'src')!r})\n"
        "if sys.argv[1:] == ['--version']: print('asta, version 0.124.0'); sys.exit(0)\n"
        "from asta.cli import cli\nfrom asta.commands import workspace, workspace_versions\n"
        f"offline = Path({str(offline)!r})\n"
        "workspace_versions.installed = lambda: '0.116.0' if offline.exists() else '0.115.0'\n"
        f"if sys.argv[1:3] == ['workspace', 'sync'] and '--help' not in sys.argv:\n    with open({str(log)!r}, 'a') as stream: stream.write('check\\n' if '--check-selection' in sys.argv else 'sync\\n')\n"
        "def fetch(*args):\n"
        "    if offline.exists(): raise AssertionError('offline build attempted a fetch')\n"
        f"    return {rules.encode()!r}, b'archive'\n"
        "workspace.load_asset = fetch\nworkspace.load_scripts = lambda _: {}\ncli()\n"
    )
    executable = tools / "asta"
    executable.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(helper))} "$@"\n'
    )
    executable.chmod(0o755)
    env = {**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"]}
    for name in workspace_module.UNATTENDED_ENV:
        env.pop(name, None)

    driver = tmp_path / "driver.mk"
    driver.write_text("preview:\n\t+$(MAKE) -C site preview\n")

    def build():
        result = subprocess.run(
            ["make", "-j2", "-f", str(driver), "preview"]
            if outer_make
            else ["make", "-j2", "preview"],
            cwd=tmp_path if outer_make else project,
            env=env,
            text=True,
            capture_output=True,
            timeout=20,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stdout.count("recursive-build") == 2

    build()
    assert log.read_text().splitlines().count("sync") == 1
    assert log.read_text().splitlines().count("check") == 1
    cache = project / ".asta/cache"
    before = {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in cache.rglob("*")
        if p.is_file()
    }
    original = workflow.read_bytes()
    original_local = local.read_bytes() if local_workflow else None
    log.write_text("")
    offline.touch()
    build()
    assert log.read_text() == "check\n"
    assert workflow.read_bytes() == original
    assert (local.read_bytes() if local_workflow else None) == original_local
    assert before == {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in cache.rglob("*")
        if p.is_file()
    }


def test_default_comparison_ref_prefers_branch_over_same_named_tag(tmp_path) -> None:
    import subprocess

    from asta.commands.workspace import _default_comparison_ref

    env = {
        **__import__("os").environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(tmp_path), *args],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "base")
    base = git("rev-parse", "HEAD")
    git("checkout", "-q", "-b", "feature")
    git("commit", "-q", "--allow-empty", "-m", "change")
    git("tag", "main")
    assert _default_comparison_ref(tmp_path) == base

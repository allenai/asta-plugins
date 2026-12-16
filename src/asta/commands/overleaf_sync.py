"""Runner-independent, serialized Overleaf synchronization through a GitHub PR."""

import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import click

from . import overleaf as ov

LABEL = "asta:overleaf-sync"
MARKER = "<!-- asta-overleaf-sync -->"
FORMAT_MARKER = re.compile(
    r"\A"
    + re.escape(MARKER)
    + r"[ \t]*\r?\n(?:[ \t]*\r?\n)*[ \t]*<!-- asta-overleaf-sync-format:([^\r\n]*)"
)
FORMAT_LINE = f"<!-- asta-overleaf-sync-format: {ov.FORMAT} requires-asta: {ov.FORMAT_RELEASE} -->"
LOCK_FORMAT = re.compile(r"(?m)^Asta-Sync-Format:([^\r\n]*)")
REQUIRES_ASTA = re.compile(r"requires-asta: (\S+)")
DEFAULT_BODY = (
    MARKER
    + "\n"
    + FORMAT_LINE
    + "\n\nCo-author edits from Overleaf, brought in by the Overleaf sync. "
    "Nothing to do: this PR merges itself once its checks pass and a sync run "
    "finds no newer Overleaf edits."
)
# A conflict line means a person has something to do.
CONFLICT_BODY = DEFAULT_BODY.replace("Nothing to do: this PR", "This PR")
# `"schedule": "import"` records: a person merges, and nothing goes back to Overleaf.
IMPORT_BODY = (
    MARKER
    + "\n"
    + f"<!-- asta-overleaf-sync-format: {ov.IMPORT_FORMAT} -->"
    + "\n\nCo-author edits from Overleaf, brought in by the Overleaf sync. "
    "Merge this PR to bring them into the workspace. This paper's sync imports "
    "only: it does not merge this PR or publish workspace changes back to Overleaf."
)
IMPORT_CONFLICT_BODY = IMPORT_BODY.replace(
    "Merge this PR", "Resolve, then merge this PR"
)


def import_only(config: dict) -> bool:
    """Whether the pairing record limits sync to opening import PRs."""
    return config.get("schedule") == "import"


RECORD_MARKER = "<!-- asta-overleaf-record-not-used -->"
# Replaces RECORD_MARKER once the record counts again, so a later fallback posts anew.
RECORD_RESOLVED_MARKER = "<!-- asta-overleaf-record-used-again -->"
CONFLICTS = f"{ov.RECOVERY}#conflict-markers-after-pull-exit-3"
BUILD_CONFIGS = {"latexmkrc", ".latexmkrc"}
CONFLICT_LABEL = re.compile(rb"(?m)^(?:<<<<<<<|>>>>>>>|\|{7})(?:[ \t]|\r?$)")
FIELDS = "isCrossRepository,headRepositoryOwner,number,url,headRefOid,baseRefName,body,labels,isDraft,mergeable,mergeStateStatus,statusCheckRollup,reviewDecision"
STALE_LOCK_SECONDS = 3600  # Reporting threshold only; never expires ownership.
POLL_SECONDS = 30  # Between --wait reruns; checks rarely settle faster.
# COMPLETE, PERSON and FAILED end a paper's wait; the other states retry.
COMPLETE, WAITING, LOCKED = "complete", "waiting", "locked"
PERSON, FAILED = "person", "failed"
SYNC_SUBJECTS = {
    "Sync Overleaf paper",
    "Merge current workspace paper into Overleaf sync",
}


def gh(root: Path, *args: str, payload=None):
    """Never include transport diagnostics (which may contain credentials)."""
    env = ov.git_environment()
    env.update(GH_PROMPT_DISABLED="1", GH_PAGER="cat")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            command = ["gh", *args]
            if payload is not None:
                body = Path(tmp) / "body.json"
                body.write_text(json.dumps(payload))
                if "--method" not in args:
                    command += ["--method", "POST"]
                command += ["--input", str(body)]
            result = subprocess.run(
                command,
                cwd=root,
                env=env,
                capture_output=True,
                timeout=90,
                **ov.no_terminal(),
            )
    except (OSError, subprocess.TimeoutExpired):
        raise ov.SyncError(
            "GitHub command unavailable or timed out; check gh authentication and retry."
        ) from None
    if result.returncode:
        raise ov.SyncError(
            "GitHub request refused; check repository permissions, rules and gh authentication, then retry."
        )
    if not result.stdout.strip():
        return None
    try:
        return json.loads(result.stdout)
    except ValueError:
        return result.stdout.decode(errors="replace")


@contextmanager
def lock(root: Path, project_id: str):
    """A remote compare-and-swap serializes different machines, not just processes.

    No expiring lease: a paused process cannot resume after a successor acquired
    its lock. A killed owner requires the documented explicit recovery.
    """
    ref = f"refs/asta/overleaf-sync-lock/{project_id}"
    if ov.git("ls-remote", "--refs", "origin", ref, cwd=root):
        yield False
        return
    empty = ov.git("mktree", cwd=root, input=b"")
    owner = ov.git(
        "commit-tree",
        empty,
        cwd=root,
        input=(
            f"Overleaf sync lock {uuid4().hex}\n\n"
            f"Asta-Sync-Format: {ov.FORMAT} requires-asta: {ov.FORMAT_RELEASE}\n"
        ).encode(),
    )
    try:
        ov.git(
            "push", f"--force-with-lease={ref}:", "origin", f"{owner}:{ref}", cwd=root
        )
    except ov.SyncError:
        if ov.git("ls-remote", "--refs", "origin", ref, cwd=root):
            yield False
            return
        raise
    failed = False
    try:
        yield True
    except BaseException:
        failed = True
        raise
    finally:
        try:
            ov.git(
                "push",
                f"--force-with-lease={ref}:{owner}",
                "origin",
                f":{ref}",
                cwd=root,
            )
        except ov.SyncError:
            if not failed:
                raise
            click.echo(
                "Could not release the sync lock; use interrupted-run recovery.",
                err=True,
            )


def check_stamp(value: str, where: str, *, comment: bool = False) -> None:
    # The version guards the state even if its optional release hint is absent
    # or unrecognized. check_format validates the hint before displaying it.
    try:
        value = value.strip()
        if comment:
            if not value.endswith("-->"):
                raise ValueError("unterminated sync format stamp")
            value = value[:-3]
        fields = value.split(maxsplit=1)
        # Bound conversion independently of the interpreter's int-string limit.
        if not fields or not re.fullmatch(r"[0-9]{1,9}", fields[0]):
            raise ValueError("invalid sync format")
        release = REQUIRES_ASTA.search(fields[1]) if len(fields) > 1 else None
        ov.check_format(
            int(fields[0]),
            release[1] if release else None,
            where,
            supported=ov.IMPORT_FORMAT if comment else ov.FORMAT,
        )
    except ValueError:
        raise ov.malformed_format(where) from None


def stale_lock(root: Path, project_id: str) -> bool:
    ref = f"refs/asta/overleaf-sync-lock/{project_id}"
    gate = f"refs/asta/overleaf-lock-gate/{uuid4().hex}"
    try:
        ov.git(
            "fetch",
            "--no-tags",
            "--no-write-fetch-head",
            "--refmap=",
            "origin",
            f"{ref}:{gate}",
            cwd=root,
        )
        stamp = LOCK_FORMAT.search(ov.git("show", "-s", "--format=%B", gate, cwd=root))
        if stamp:
            check_stamp(stamp[1], f"The sync lock {ref}")
        created = int(ov.git("show", "-s", "--format=%ct", gate, cwd=root))
        return time.time() - created >= STALE_LOCK_SECONDS
    finally:
        ov.git("update-ref", "-d", gate, cwd=root)


def waiting_message(pr: dict, head: str) -> str:
    state = pr.get("mergeStateStatus", "UNKNOWN")
    mergeable = pr.get("mergeable", "UNKNOWN")
    actions = {
        "BLOCKED": "A person must supply required approvals or satisfy repository rules; inspect required reviews and checks.",
        "UNSTABLE": "A person must fix failing checks, then rerun sync.",
        "UNKNOWN": "GitHub is still computing merge eligibility; retry sync after it settles.",
        "BEHIND": "Update the sync branch with the default branch and rerun its checks.",
        "DIRTY": "A person must resolve merge conflicts on the sync PR.",
        "DRAFT": "A person must mark the sync PR ready when its review is complete.",
    }
    if pr.get("isDraft"):
        action = actions["DRAFT"]
    elif state in actions:
        action = actions[state]
    elif not pr.get("statusCheckRollup"):
        action = (
            "No checks have appeared yet; wait for CI to start. If no checks are "
            "configured for this PR, a person must merge it."
        )
    else:
        action = "Wait for completed successful checks; fix any failing checks."
    if pr.get("headRefOid") != head:
        action = (
            "The sync head changed; rerun sync and wait for checks on the new head."
        )
    elif mergeable == "CONFLICTING":
        action = "A person must resolve merge conflicts on the sync PR."
    return f"Sync PR mergeStateStatus={state}, mergeable={mergeable}. {action}"


# A cancelled check cannot finish on its own, so a person must rerun or fix it.
FAILED_CHECKS = {
    "FAILURE",
    "ERROR",
    "TIMED_OUT",
    "STARTUP_FAILURE",
    "ACTION_REQUIRED",
    "CANCELLED",
}


def check_outcome(check: dict) -> str:
    if "conclusion" in check and check.get("status") != "COMPLETED":
        return "PENDING"
    return str(check.get("conclusion") or check.get("state") or "PENDING")


def person_action(pr: dict, head: str) -> str | None:
    """Who must act, from failed checks or a review decision on this head only."""
    if pr.get("headRefOid") != head:
        return None
    # Only stated facts count; empty, pending or blocked-for-no-reason states wait.
    actions = []
    failed = [
        f"{check.get('name') or check.get('context') or 'unnamed check'}: "
        f"{outcome.lower()}"
        for check in pr.get("statusCheckRollup") or []
        if (outcome := check_outcome(check)) in FAILED_CHECKS
    ]
    if failed:
        actions.append(
            "A person must fix or rerun failed checks "
            f"({', '.join(sorted(set(failed)))})."
        )
    review = pr.get("reviewDecision")
    if review == "CHANGES_REQUESTED":
        actions.append("A reviewer requested changes; a person must address them.")
    elif review == "REVIEW_REQUIRED":
        actions.append("A required review is missing; a person must approve the PR.")
    if not actions:
        return None
    return f"{' '.join(actions)} Then rerun sync."


def observed_state(pr: dict, head: str) -> str:
    """What GitHub last showed for the sync PR, without inferring who must act."""
    if pr.get("headRefOid") != head:
        return f"GitHub showed head {str(pr.get('headRefOid'))[:12]}, not {head[:12]}."
    outcomes = [check_outcome(check) for check in pr.get("statusCheckRollup") or []]
    checks = ", ".join(
        f"{outcomes.count(outcome)} {outcome.lower()}"
        for outcome in sorted(set(outcomes))
    )
    return (
        f"Last seen at {head[:12]}: {'draft, ' if pr.get('isDraft') else ''}"
        f"mergeStateStatus={pr.get('mergeStateStatus', 'UNKNOWN')}, "
        f"mergeable={pr.get('mergeable', 'UNKNOWN')}, "
        f"reviewDecision={pr.get('reviewDecision') or 'none'}, "
        f"checks: {checks or 'none visible'}."
    )


def checks_pass(pr: dict) -> bool:
    checks = pr.get("statusCheckRollup") or []
    if not checks:
        return False
    outcomes = []
    for check in checks:
        if "conclusion" in check:
            if check.get("status") != "COMPLETED":
                return False
            outcomes.append(check.get("conclusion"))
        else:
            outcomes.append(check.get("state"))
    return "SUCCESS" in outcomes and all(
        x in {"SUCCESS", "NEUTRAL", "SKIPPED"} for x in outcomes
    )


def record_notice(body: str) -> str:
    """Read the retained single-line fallback notice from a managed PR."""
    match = re.search(re.escape(RECORD_MARKER) + r"\n([^\n]+)", body)
    return match.group(1) if match else ""


def with_notice(body: str, notice: str) -> str:
    body = re.sub(r"\n\n" + re.escape(RECORD_MARKER) + r"\n[^\n]+", "", body)
    return body + f"\n\n{RECORD_MARKER}\n{notice}" if notice else body


def record_issues(root: Path, repo: str, project_id: str) -> list[dict]:
    """Open and closed record notices for a project, across every page."""
    title = f"Overleaf sync record not used ({project_id})"
    pages = gh(
        root,
        "api",
        f"repos/{repo}/issues?state=all&labels={LABEL}&per_page=100",
        "--paginate",
        "--slurp",
    )
    return [
        issue
        for page in pages or []
        for issue in page
        if issue["title"] == title and RECORD_MARKER in (issue.get("body") or "")
    ]


def report_record_once(root: Path, repo: str, project_id: str, notice: str):
    """Keep the repository notice even after someone closes its issue."""
    if record_issues(root, repo, project_id):
        return
    gh(
        root,
        "api",
        f"repos/{repo}/issues",
        payload={
            "title": f"Overleaf sync record not used ({project_id})",
            "body": f"{RECORD_MARKER}\n{notice}",
            "labels": [LABEL],
        },
    )


def retire_record_notice(root: Path, repo: str, project_id: str):
    """Close the notice once a later run's record counts again."""
    for issue in record_issues(root, repo, project_id):
        body = issue["body"].replace(RECORD_MARKER, RECORD_RESOLVED_MARKER)
        gh(
            root,
            "api",
            f"repos/{repo}/issues/{issue['number']}",
            "--method",
            "PATCH",
            payload={
                "state": "closed",
                "state_reason": "completed",
                "body": body + "\n\nResolved: a later sync run's record counts again.",
            },
        )


def report(root: Path, repo: str, project_id: str, message: str, pr=None, notice=""):
    """One persistent repo-visible status, edited only when its contents change."""
    body = f"{MARKER}\n\n{message}\n\nRecovery: {ov.RECOVERY}"
    if pr:
        body = body.replace(MARKER, MARKER + "\n" + FORMAT_LINE, 1)
        body = with_notice(body, notice or record_notice(pr["body"]))
        if pr["body"] != body:
            gh(
                root,
                "api",
                f"repos/{repo}/pulls/{pr['number']}",
                "--method",
                "PATCH",
                payload={"body": body},
            )
        return
    title = f"Overleaf sync needs attention ({project_id})"
    issues = gh(
        root, "api", f"repos/{repo}/issues?state=open&labels={LABEL}&per_page=100"
    )
    matches = [
        x for x in issues if x["title"] == title and MARKER in (x.get("body") or "")
    ]
    if matches:
        if matches[0]["body"] != body:
            gh(
                root,
                "api",
                f"repos/{repo}/issues/{matches[0]['number']}",
                "--method",
                "PATCH",
                payload={"body": body},
            )
    else:
        gh(
            root,
            "api",
            f"repos/{repo}/issues",
            payload={"title": title, "body": body, "labels": [LABEL]},
        )


def pull_into(root: Path, directory: str) -> bool:
    ctx = click.get_current_context()
    ctx.meta["overleaf_sync"] = True
    try:
        ctx.invoke(ov.pull, url=None, directory=directory, project=root)
    except SystemExit as exc:
        if exc.code != ov.CONFLICT_EXIT:
            raise
        return True
    finally:
        del ctx.meta["overleaf_sync"]
    return False


def changed_paths(work: Path, *args: str) -> list[str]:
    # NUL-delimited so Git never quotes paths with newlines or unusual bytes.
    output = os.fsdecode(ov.git_bytes("diff", "-z", "--name-only", *args, cwd=work))
    return [name for name in output.split("\0") if name]


class BuildConfigError(ov.SyncError):
    """Always reported on the labeled issue, even when a sync PR is open."""


def refuse_build_configs(paths: list[str]) -> None:
    configs = [name for name in paths if Path(name).name.lower() in BUILD_CONFIGS]
    if configs:
        raise BuildConfigError(
            "Executable LaTeX build configuration changed: "
            + ", ".join(map(repr, configs))
            + "; a person must review and import these changes manually; nothing pushed."
        )


def conflict_files(root: Path, prefix: str):
    return sorted(
        name
        for name, data in ov.paper_files(root, "HEAD", prefix).items()
        if Path(name).suffix.lower() in ov.MERGE_SUFFIXES
        and b"\0" not in data
        and (
            CONFLICT_LABEL.search(data)
            or (
                Path(name).suffix.lower() not in {".md", ".txt"}
                and re.search(rb"(?m)^=======\r?$", data)
            )
        )
    )


def reset_status(
    root: Path, repo: str, pr: dict, notice="", line="", *, importing=False
):
    if importing:
        body = IMPORT_CONFLICT_BODY + f"\n\n{line}" if line else IMPORT_BODY
    else:
        body = CONFLICT_BODY + f"\n\n{line}" if line else DEFAULT_BODY
    body = with_notice(body, notice or record_notice(pr["body"]))
    if pr["body"] != body:
        gh(
            root,
            "api",
            f"repos/{repo}/pulls/{pr['number']}",
            "--method",
            "PATCH",
            payload={"body": body},
        )
        pr["body"] = body


class ConflictError(ov.SyncError):
    """Shown on the sync PR as one line naming each conflicting change's author."""

    def __init__(self, message: str, commits: list[str]):
        super().__init__(message, recovery="conflict-markers-after-pull-exit-3")
        self.commits = commits


def conflict_message(
    root: Path, tip: str, paths: list[str], pr_url: str = "the sync PR"
) -> ConflictError:
    # Name the latest workspace change to each conflicted file, not an unrelated
    # default tip or the latest edit anywhere in the paper.
    commits = sorted(
        {
            ov.git("log", "-1", "--format=%H", tip, "--", path, cwd=root)
            for path in paths
        }
        - {""}
    )
    return ConflictError(
        "Overleaf sync conflicts in "
        + ", ".join(paths)
        + "; workspace changes to these files: "
        + ", ".join(commits)
        + f"; each change's author must resolve the conflict in {pr_url}.",
        commits,
    )


def resolve_schedule_conflict(work: Path, prefix: str) -> bool:
    """Resolve a sync-base update overlapping a default-branch mode change."""
    record = ov.record_of(prefix)
    unmerged = ov.git_bytes(
        "--literal-pathspecs", "ls-files", "--unmerged", "-z", "--", record, cwd=work
    )
    entries = [
        entry.split(b"\t", 1)[0].split() for entry in unmerged.split(b"\0") if entry
    ]
    if [(mode, stage) for mode, _, stage in entries] != [
        (b"100644", b"1"),
        (b"100644", b"2"),
        (b"100644", b"3"),
    ]:
        return False
    try:
        base, ours, theirs = (
            json.loads(ov.git_bytes("cat-file", "blob", oid.decode(), cwd=work))
            for _, oid, _ in entries
        )
    except ValueError:
        return False
    if not all(isinstance(config, dict) for config in (base, ours, theirs)):
        return False
    imported = ours.get("base")
    if not isinstance(imported, str) or not ov.SHA.fullmatch(imported):
        return False
    base_schedule = base.get("schedule", False)
    default_schedule = theirs.get("schedule", False)
    if (type(base_schedule), base_schedule) == (
        type(default_schedule),
        default_schedule,
    ):
        return False

    # Apart from a format stamp, each side must have updated only its own field.
    expected_ours = {**base, "base": imported}
    base.pop("schedule", None)
    theirs.pop("schedule", None)
    stamped_ours = {**expected_ours, **ov.pairing_stamp(base_schedule)}
    stamped_default = {**base, **ov.pairing_stamp(default_schedule)}
    if base_schedule == "import":
        stamped_ours.pop("requires_asta", None)
    if default_schedule == "import":
        stamped_default.pop("requires_asta", None)
    # Python equality treats JSON booleans and numbers as interchangeable.
    for actual, expected in (
        (ours, (expected_ours, stamped_ours)),
        (theirs, (base, stamped_default)),
    ):
        if json.dumps(actual, sort_keys=True) not in (
            json.dumps(candidate, sort_keys=True) for candidate in expected
        ):
            return False
    ov.git("--literal-pathspecs", "checkout", "--theirs", "--", record, cwd=work)
    paper = work / prefix
    config = ov.load_config(paper)
    ov.save_config(paper, config["url"], imported)
    ov.git("--literal-pathspecs", "add", "--", record, cwd=work)
    return True


def conflict_line(root: Path, repo: str, commits: list[str]) -> str:
    changes = []
    for sha in commits:
        try:
            commit = gh(root, "api", f"repos/{repo}/commits/{sha}") or {}
        except ov.SyncError:
            commit = {}
        url = commit.get("html_url") or f"https://github.com/{repo}/commit/{sha}"
        # GitHub's own commit-author link; never guess a handle from a Git name.
        login = (commit.get("author") or {}).get("login")
        changes.append(f"[{sha[:12]}]({url})" + (f" by @{login}" if login else ""))
    return (
        "Conflicts with workspace change "
        + (", ".join(changes) or "on the default branch")
        + f". Fixes pushed to this branch are kept; how to resolve: {CONFLICTS}"
    )


def is_publication(
    root: Path, remote: Path, commit: str, message: str, prefix: str
) -> bool:
    source = ov.publish_source(message)
    if source is None:
        return False
    try:
        if ov.resolve_commit(root, source) is None:
            return False
        if ov.paper_files(remote, commit) != ov.paper_files(root, source, prefix):
            return False
        # Publish returns without committing when the exported tree is unchanged.
        # A human's empty commit can copy its message and contents, but is not a publish.
        return bool(
            ov.git(
                "diff-tree", "--no-commit-id", "--name-only", "-r", commit, cwd=remote
            )
        )
    except (ov.SyncError, ov.GitCommandError):
        # Unverifiable content is not evidence for dropping someone's credit.
        return False


def credits(root: Path, config: dict, new_base: str, prefix: str) -> list[str]:
    if new_base == config["base"]:
        return []
    with tempfile.TemporaryDirectory() as tmp:
        remote = Path(tmp) / "overleaf"
        ov.clone(config["url"], remote)
        commits = ov.git("rev-list", f"{config['base']}..{new_base}", cwd=remote)
        authors = set()
        for commit in commits.splitlines():
            # One response per commit: control characters in bodies cannot forge entries.
            # Read actual Git authors, never infer identities from names or handles.
            entry = ov.git("show", "-s", "--format=%aN <%aE>%x00%B", commit, cwd=remote)
            author, _, message = entry.partition("\0")
            if is_publication(root, remote, commit, message, prefix):
                continue
            if re.fullmatch(r"[^<>\r\n\0]+ <[^<>\r\n\0]+>", author):
                authors.add(author)
    return sorted(authors)


def only_recorded_base_changed(root, prefix, before, after):
    names = ov.git(
        "diff", "--name-only", "HEAD", "--", prefix, ov.record_of(prefix), cwd=root
    ).splitlines()
    if names != [ov.record_of(prefix)] or before.get("url") != after.get("url"):
        return False
    with ov.published_record(root, before["url"]) as (_, recorded, source):
        if recorded != after["base"]:
            return False
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "overleaf"
            ov.clone(before["url"], repo)
            with ov.default_branch(root) as (default, _):
                trusted = ov.reviewed_record(
                    root,
                    repo,
                    prefix,
                    default,
                    recorded,
                    source,
                )
        return trusted == after["base"]


def sync_pr(
    root: Path, repo: str, branch: str, default_name: str, *, format_only: bool = False
):
    """The open sync PR on the reserved branch, refusing duplicates or strangers."""
    prs = gh(
        root,
        "pr",
        "list",
        "--repo",
        repo,
        "--state",
        "open",
        "--head",
        branch,
        "--json",
        FIELDS,
    )
    # A fork can reuse the branch name and body marker. Never mutate its PR.
    owner = repo.split("/", 1)[0].lower()
    prs = [
        pr
        for pr in prs
        if pr.get("isCrossRepository") is False
        and (pr.get("headRepositoryOwner") or {}).get("login", "").lower() == owner
    ]
    for candidate in prs:
        body = candidate.get("body") or ""
        where = f"Sync PR {candidate.get('url') or branch}"
        # Multiple headers are ambiguous, even in prose or notice examples:
        # choosing the first could hide a newer header behind an earlier marker.
        if body.count(MARKER) > 1:
            raise ov.malformed_format(where)
        # Preserve detection if a person prepends prose or adds blank lines.
        # Only the explicit record-notice section may contain stamp examples.
        # A displaced or duplicate stamp before it is damaged state, not legacy.
        _, marker, tail = body.partition(MARKER)
        header = marker + tail.partition(RECORD_MARKER)[0]
        stamp = FORMAT_MARKER.match(header)
        if header.count("<!-- asta-overleaf-sync-format:") != (1 if stamp else 0):
            raise ov.malformed_format(where)
        if stamp:
            check_stamp(stamp[1], where, comment=True)
    if format_only:
        return None
    if len(prs) > 1:
        raise ov.SyncError(
            "Multiple sync PRs exist; close the duplicate before retrying."
        )
    pr = prs[0] if prs else None
    if pr and (
        MARKER not in (pr.get("body") or "") or pr["baseRefName"] != default_name
    ):
        raise ov.SyncError(
            "The reserved sync branch has an unrelated PR; move it aside before retrying."
        )
    return pr


def owned_branch(work: Path, tip: str, old_head: str, prefix: str) -> bool:
    """Whether a PR-less reserved branch holds only sync-created paper commits."""
    try:
        ov.git("cat-file", "-e", f"{old_head}^{{commit}}", cwd=work)
    except ov.GitCommandError:
        raise ov.SyncError("Sync branch changed while reading it; retry.")
    subjects = ov.git("log", "--format=%s", f"{tip}..{old_head}", cwd=work).splitlines()
    if any(x not in SYNC_SUBJECTS for x in subjects):
        return False
    ancestor = ov.git("merge-base", tip, old_head, cwd=work)
    changed = ov.git("diff", "--name-only", ancestor, old_head, cwd=work)
    return all(ov.in_pair(name, prefix) for name in changed.splitlines())


def already_synced(root: Path, config: dict, prefix: str, branch: str) -> bool:
    """True only when nothing can need syncing, without cloning either remote.

    Overleaf HEAD must equal the published record's Overleaf commit, origin's
    default branch must carry the paper and pairing the record published, and no
    sync branch (so no sync PR) may exist. Unverified state falls through to the
    full sync; remote access failures fail immediately. Record formats are
    checked while reading the published record and again in the full workflow;
    unverified tracked pairing metadata defers to that workflow's validation.
    Probe Overleaf even without a record so missing authentication fails before
    the full workflow's workspace clone and GitHub calls.

    Only a candidate no-op reads GitHub's defaultBranchRef, which must agree
    with origin's HEAD symref. Git access failures precede this API call. These
    remote reads are observations, not an atomic snapshot: concurrent edits may
    require another sync invocation.
    """
    record = ov.record_ref(config["url"])
    advertised = ov.git(
        "ls-remote",
        "--symref",
        "origin",
        "HEAD",
        f"refs/heads/{branch}",
        record,
        cwd=root,
    )
    refs = {}
    default_ref = ""
    for line in advertised.splitlines():
        oid, _, name = line.partition("\t")
        if oid.startswith("ref: ") and name == "HEAD":
            default_ref = oid.removeprefix("ref: ")
        elif not oid.startswith("ref:"):
            refs[name] = oid
    tip = refs.get("HEAD")
    # Probe Overleaf before any shortcut exit so a refused login fails fast.
    head = ov.overleaf_head(config["url"], root)
    if (
        not head
        or not re.fullmatch(r"refs/heads/\S+", default_ref)
        or not tip
        or f"refs/heads/{branch}" in refs
        or record not in refs
    ):
        return False
    with ov.published_record(root, config["url"], warn=False) as (
        _,
        overleaf,
        source,
    ):
        if overleaf != head or not source:
            return False
    if ov.resolve_commit(root, tip) is None:
        # Fetch the advertised branch by name: a server need not accept raw OID
        # requests, especially if its tip changed since ls-remote. The empty
        # refmap and disabled FETCH_HEAD preserve the caller's refs and state.
        ov.git(
            "fetch",
            "-q",
            "--no-tags",
            "--no-write-fetch-head",
            "--refmap=",
            "origin",
            default_ref,
            cwd=root,
        )
        if ov.resolve_commit(root, tip) is None:
            return False  # A concurrent force-push made the observed tip unavailable.
    try:
        matches = (
            ov.is_ancestor(root, source, tip)
            and ov.tree(root, source, prefix) == ov.tree(root, tip, prefix)
            and ov.tracked_record(root, prefix, source)
            == ov.tracked_record(root, prefix, tip)
        )
    except click.ClickException:
        return False
    if not matches:
        return False
    info = gh(root, "repo", "view", "--json", "defaultBranchRef")
    default = info.get("defaultBranchRef") or {}
    return default_ref == f"refs/heads/{default.get('name')}"


def close_attention(root: Path, repo: str, project_id: str):
    """Close the repo-visible failure notice once a run finishes cleanly."""
    issues = gh(
        root,
        "api",
        f"repos/{repo}/issues?state=open&labels={LABEL}&per_page=100",
    )
    for issue in issues:
        if issue[
            "title"
        ] == f"Overleaf sync needs attention ({project_id})" and MARKER in (
            issue.get("body") or ""
        ):
            gh(
                root,
                "api",
                f"repos/{repo}/issues/{issue['number']}",
                "--method",
                "PATCH",
                payload={"state": "closed"},
            )


def sync_workspace(project: Path, directory: str) -> tuple[str, str]:
    root, paper, prefix = ov.resolve(project, directory)
    # resolve() currently guarantees this; keep the write boundary explicit here.
    if not prefix or not prefix.endswith("/"):
        raise ov.SyncError("Sync requires a non-empty paper subdirectory.")
    config = ov.load_config(paper)
    if not config:
        raise ov.SyncError(
            "Import and commit the paper with overleaf pull before scheduling sync."
        )
    project_id = ov.validate_url(config["url"]).rsplit("/", 1)[1]
    importing = import_only(config)
    lock_ref = f"refs/asta/overleaf-sync-lock/{project_id}"
    # Read origin first so a refused Git login fails before any slower GitHub calls.
    held = ov.git("ls-remote", "--refs", "origin", lock_ref, cwd=root)
    branch = f"asta/overleaf-sync/{project_id}"
    # Publication state says nothing about unimported edits in import-only mode.
    if not importing and not held and already_synced(root, config, prefix, branch):
        message = "Overleaf already matches the committed paper."
        click.echo(message)
        return COMPLETE, message
    info = gh(root, "repo", "view", "--json", "nameWithOwner,defaultBranchRef")
    repo = info["nameWithOwner"]
    default_name = info["defaultBranchRef"]["name"]
    # Compatibility checks precede label updates and lock acquisition. Repeat
    # the reads under the lock below to catch state that changes during preflight.
    sync_pr(root, repo, branch, default_name, format_only=True)
    try:
        # Another run may acquire a lock during the remote/GitHub preflight.
        # Validate its format before any shared writes, even if none was held
        # during the early access probe.
        if ov.git("ls-remote", "--refs", "origin", lock_ref, cwd=root):
            stale_lock(root, project_id)
    except ov.GitCommandError:
        # A concurrent owner can release its lock between ls-remote and fetch.
        # Continue only when it is gone; an unreadable live lock could be newer.
        if ov.git("ls-remote", "--refs", "origin", lock_ref, cwd=root):
            raise
    with ov.published_record(root, config["url"], warn=False):
        pass
    # Label creation is idempotent; no repository settings or protections change.
    gh(
        root,
        "label",
        "create",
        LABEL,
        "--repo",
        repo,
        "--color",
        "5B7C99",
        "--description",
        "Overleaf paper synchronization",
        "--force",
    )
    identity = {}
    for key, variable in (
        ("user.name", "GIT_COMMITTER_NAME"),
        ("user.email", "GIT_COMMITTER_EMAIL"),
    ):
        # A fresh runner's clone may have no user.* config. Respect Git's
        # environment identity and carry it into sync's temporary clone too.
        value = os.environ.get(variable)
        if value is None:
            try:
                value = ov.git("config", "--get", key, cwd=root)
            except ov.GitCommandError as exc:
                if exc.returncode != 1:
                    raise
                value = ""
        if not value.strip():
            message = f"Configure Git {key} before scheduling sync."
            try:
                report(root, repo, project_id, message)
            except ov.SyncError:
                click.echo(
                    "Could not report the missing Git identity on GitHub.", err=True
                )
            raise ov.SyncError(message)
        identity[key] = value
    with lock(root, project_id) as acquired:
        if not acquired:
            if not stale_lock(root, project_id):
                message = "Overleaf sync lock is held by a recent run; leaving its status unchanged."
                click.echo(message)
                return LOCKED, message
            message = "Overleaf sync lock is held; confirm the owning run is active, or recover its interrupted lock."
            try:
                try:
                    pr = sync_pr(root, repo, branch, default_name)
                except ov.FormatError:
                    raise
                except ov.SyncError:
                    pr = None
                report(root, repo, project_id, message, pr)
            except ov.FormatError:
                raise
            except ov.SyncError:
                click.echo("Could not report the held lock on GitHub.", err=True)
            raise ov.SyncError(message)
        pr = None
        notice = ""
        try:
            pr = sync_pr(root, repo, branch, default_name)
            origin = ov.git("remote", "get-url", "origin", cwd=root)
            with tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp) / "workspace"
                ov.clone_workspace(origin, work, branch=default_name, cwd=root)
                record = ov.record_of(prefix)
                ov.sparse_workspace(work, prefix, record)
                # Preserve identity without copying credential configuration.
                for key, value in identity.items():
                    ov.git("config", key, value, cwd=work)
                tip = ov.git("rev-parse", f"origin/{default_name}", cwd=work)
                ov.git("checkout", "--detach", tip, cwd=work)
                default_config = ov.load_config(work / prefix)
                if not default_config or default_config["url"] != config["url"]:
                    raise ov.SyncError(
                        "The default branch changed the linked Overleaf project; update this checkout and retry."
                    )
                if importing != import_only(default_config):
                    raise ov.SyncError(
                        "The default branch changed the Overleaf sync mode; update this checkout and retry."
                    )
                old = ov.git(
                    "ls-remote", "--heads", "origin", f"refs/heads/{branch}", cwd=root
                ).split()
                old_head = old[0] if old else ""
                if pr and old_head != pr["headRefOid"]:
                    raise ov.SyncError("Sync branch changed while reading it; retry.")
                if old_head:
                    ov.git(
                        "fetch",
                        "--no-tags",
                        "origin",
                        f"refs/heads/{branch}",
                        cwd=work,
                    )
                    if ov.git("rev-parse", "FETCH_HEAD", cwd=work) != old_head:
                        raise ov.SyncError(
                            "Sync branch changed while reading it; retry."
                        )
                # A branch pushed before PR creation is replaceable; anything else
                # on the reserved name may be someone's work.
                if (
                    old_head
                    and not pr
                    and not owned_branch(work, tip, old_head, prefix)
                ):
                    raise ov.SyncError(
                        f"The reserved branch {branch} has commits sync did not create; move it aside before retrying."
                    )
                if pr and LABEL not in {x["name"] for x in pr["labels"]}:
                    gh(
                        root,
                        "api",
                        f"repos/{repo}/issues/{pr['number']}/labels",
                        payload={"labels": [LABEL]},
                    )
                # Never merge or commit files outside the linked paper directory.
                if old_head and pr:
                    ov.git("checkout", "--detach", old_head, cwd=work)
                    ancestor = ov.git("merge-base", tip, old_head, cwd=work)
                    outside = ov.git(
                        "diff", "--name-only", ancestor, old_head, cwd=work
                    ).splitlines()
                    if any(not ov.in_pair(name, prefix) for name in outside):
                        raise ov.SyncError(
                            "Sync branch changes files outside the paper; resolve it manually."
                        )
                    # Unrelated default-branch work does not invalidate this head's
                    # checks. Refresh for paper or pairing changes, or a required base.
                    if any(
                        ov.tree(work, ancestor, path) != ov.tree(work, tip, path)
                        for path in (prefix, record)
                    ) or pr["mergeStateStatus"] in {"BEHIND", "DIRTY"}:
                        merge = subprocess.run(
                            ["git", "merge", "--no-commit", "--no-ff", tip],
                            cwd=work,
                            env=ov.git_environment(),
                            capture_output=True,
                            **ov.no_terminal(),
                        )
                        if merge.returncode:
                            paths = changed_paths(work, "--diff-filter=U")
                            if not paths:
                                raise ov.SyncError(
                                    "Could not merge the workspace base; check Git merge configuration and retry."
                                )
                            if paths != [record] or not resolve_schedule_conflict(
                                work, prefix
                            ):
                                raise conflict_message(work, tip, paths, pr["url"])
                        if (work / ".git/MERGE_HEAD").exists():
                            ov.git(
                                "commit",
                                "-m",
                                "Merge current workspace paper into Overleaf sync",
                                cwd=work,
                            )
                before = ov.load_config(work / prefix)
                if not before:
                    raise ov.SyncError(
                        "The sync branch removed the paper's .asta/overleaf record; restore the linked paper configuration before retrying."
                    )
                if before.get("url") != config["url"]:
                    raise ov.SyncError(
                        "The default branch changed the linked Overleaf project; update this checkout and retry."
                    )
                if importing != import_only(before):
                    raise ov.SyncError(
                        "The sync branch changed the Overleaf sync mode; reconcile it with the default branch."
                    )
                marked = conflict_files(work, prefix)
                if marked:
                    raise conflict_message(
                        work,
                        tip,
                        [prefix + name for name in marked],
                        pr["url"] if pr else "a paper PR",
                    )
                notices = []
                ctx = click.get_current_context()
                ctx.meta["overleaf_record_notices"] = notices
                try:
                    conflicted = pull_into(work, directory)
                finally:
                    del ctx.meta["overleaf_record_notices"]
                    if notices:
                        notice = notices[-1]
                        report_record_once(root, repo, project_id, notice)
                    elif pr:
                        notice = record_notice(pr["body"])
                if not notices:
                    retire_record_notice(root, repo, project_id)
                if notice and pr and record_notice(pr["body"]) != notice:
                    body = with_notice(pr["body"], notice)
                    gh(
                        root,
                        "api",
                        f"repos/{repo}/pulls/{pr['number']}",
                        "--method",
                        "PATCH",
                        payload={"body": body},
                    )
                    pr["body"] = body
                after = ov.load_config(work / prefix)
                changed = bool(
                    ov.git("status", "--porcelain", "--", prefix, record, cwd=work)
                )
                if (
                    changed
                    and not importing
                    and only_recorded_base_changed(work, prefix, before, after)
                ):
                    ov.git("restore", "--", record, cwd=work)
                    changed = False
                if changed:
                    ov.git("add", "--", prefix, record, cwd=work)
                    refuse_build_configs(
                        changed_paths(work, "--cached", "HEAD", "--", prefix)
                    )
                    authors = credits(work, before, after["base"], prefix)
                    message = "Sync Overleaf paper\n\n" + "\n".join(
                        f"Co-authored-by: {author}" for author in authors
                    )
                    ov.git("commit", "-m", message, cwd=work)
                head = ov.git("rev-parse", "HEAD", cwd=work)
                differs = any(
                    ov.tree(work, tip, path) != ov.tree(work, head, path)
                    for path in (prefix, record)
                )
                if differs or pr:
                    final_paths = changed_paths(
                        work, ov.git("merge-base", tip, head, cwd=work), head
                    )
                    if any(not ov.in_pair(name, prefix) for name in final_paths):
                        raise ov.SyncError(
                            "A hook or branch changed files outside the paper; nothing pushed."
                        )
                    refuse_build_configs(final_paths)
                    if head != old_head:
                        ov.git(
                            "push",
                            f"--force-with-lease=refs/heads/{branch}:{old_head}",
                            "origin",
                            f"{head}:refs/heads/{branch}",
                            cwd=work,
                        )
                    opened = not pr
                    if not pr:
                        created = gh(
                            root,
                            "api",
                            f"repos/{repo}/pulls",
                            payload={
                                "title": "Sync Overleaf paper",
                                "body": with_notice(
                                    IMPORT_BODY if importing else DEFAULT_BODY,
                                    notice,
                                ),
                                "head": branch,
                                "base": default_name,
                            },
                        )
                        # Keep the newly created PR available for reporting even if
                        # labeling fails; the next run repairs its missing label.
                        pr = created
                        gh(
                            root,
                            "api",
                            f"repos/{repo}/issues/{created['number']}/labels",
                            payload={"labels": [LABEL]},
                        )
                        pr = gh(
                            root,
                            "pr",
                            "view",
                            str(created["number"]),
                            "--repo",
                            repo,
                            "--json",
                            FIELDS,
                        )
                    marked = conflict_files(work, prefix)
                    if conflicted or marked:
                        raise conflict_message(
                            work,
                            tip,
                            [prefix + name for name in marked]
                            or ov.git(
                                "diff", "--name-only", "--diff-filter=U", cwd=work
                            ).splitlines()
                            or [prefix.rstrip("/")],
                            pr["url"],
                        )
                    # New edits or a refreshed base always need their own checks and
                    # a later quiet run; never merge a just-created/updated head.
                    if importing:
                        reset_status(root, repo, pr, notice, importing=importing)
                        close_attention(root, repo, project_id)
                        verb = (
                            "Opened"
                            if opened
                            else "Updated"
                            if changed or head != old_head
                            else "Waiting on"
                        )
                        message = (
                            f"{verb} {pr['url']}; a person merges it to bring in "
                            "the Overleaf edits. Nothing is published to Overleaf."
                        )
                        click.echo(message)
                        return PERSON, message
                    if changed or head != old_head:
                        reset_status(root, repo, pr, notice, importing=importing)
                        message = (
                            f"{'Opened' if opened else 'Updated'} {pr['url']}; "
                            "waiting for checks and a run with no new Overleaf edits."
                        )
                        click.echo(message)
                        return WAITING, message
                    pr = gh(
                        root,
                        "pr",
                        "view",
                        str(pr["number"]),
                        "--repo",
                        repo,
                        "--json",
                        FIELDS,
                    )
                    if (
                        pr["headRefOid"] != head
                        or pr.get("isDraft")
                        or pr["mergeable"] != "MERGEABLE"
                        or pr["mergeStateStatus"] != "CLEAN"
                        or not checks_pass(pr)
                    ):
                        # GitHub's merge box already shows why; keep the body quiet.
                        reset_status(root, repo, pr, notice, importing=importing)
                        message = f"Waiting on {pr['url']}: {waiting_message(pr, head)}"
                        click.echo(message)
                        action = person_action(pr, head)
                        if action:
                            return PERSON, f"{pr['url']}: {action}"
                        return WAITING, f"{pr['url']}: {observed_state(pr, head)}"
                    # Derive squash credits from Overleaf's Git authors across the
                    # entire imported range, never from workspace commit bodies.
                    authors = credits(work, default_config, after["base"], prefix)
                    trailers = {f"Co-authored-by: {author}" for author in authors}
                    # Re-check the exact head being merged, independent of the
                    # earlier branch-update path.
                    refuse_build_configs(
                        changed_paths(
                            work, ov.git("merge-base", tip, head, cwd=work), head
                        )
                    )
                    ov.require_expected_tip(work, tip, f"refs/heads/{default_name}")
                    # A merged sync PR must not still show a resolved conflict.
                    reset_status(root, repo, pr, notice, importing=importing)
                    with tempfile.NamedTemporaryFile(mode="w", suffix=".md") as body:
                        body.write("\n".join(sorted(trailers)) + "\n")
                        body.flush()
                        gh(
                            root,
                            "pr",
                            "merge",
                            str(pr["number"]),
                            "--repo",
                            repo,
                            "--squash",
                            "--match-head-commit",
                            head,
                            "--subject",
                            "Sync Overleaf paper",
                            "--body-file",
                            body.name,
                        )
                    # Publication failures now belong on an open issue, not the
                    # closed sync PR.
                    pr = None
                    ov.git("fetch", "origin", default_name, cwd=work)
                    tip = ov.git("rev-parse", "FETCH_HEAD", cwd=work)
                    ov.git("checkout", "--detach", tip, cwd=work)
                    if import_only(ov.load_config(work / prefix)):
                        close_attention(root, repo, project_id)
                        message = (
                            "The sync PR merged. The default branch switched to "
                            "import-only, so this run skipped publication."
                        )
                        click.echo(message)
                        return COMPLETE, message
                if importing:
                    close_attention(root, repo, project_id)
                    message = "No new Overleaf edits to import."
                    click.echo(message)
                    return COMPLETE, message
                click.get_current_context().invoke(
                    ov.publish,
                    project=work,
                    directory=directory,
                    dry_run=False,
                    expected_commit=tip,
                    record_noop=True,
                )
                close_attention(root, repo, project_id)
                click.echo("Overleaf sync complete.")
                return COMPLETE, "Overleaf sync complete."
        except ov.FormatError:
            # An unreadable format must not be replaced by this runner's status.
            raise
        except ov.SyncError as exc:
            try:
                target = None if isinstance(exc, BuildConfigError) else pr
                if target and isinstance(exc, ConflictError):
                    line = conflict_line(root, repo, exc.commits)
                    reset_status(root, repo, target, notice, line, importing=importing)
                else:
                    report(root, repo, project_id, exc.format_message(), target, notice)
            except ov.SyncError:
                click.echo(
                    "Could not report the sync failure on GitHub; the original refusal follows.",
                    err=True,
                )
                raise exc
            # A reported conflict waits on its authors, not an operator: exit 0 so
            # a scheduler's failure alert fires only when an operator must act.
            if isinstance(exc, ConflictError):
                click.echo(exc.format_message())
                return PERSON, exc.format_message()
            raise

"""Asta Pathways CLI commands (`asta pathways`)."""

import json
import sys
from typing import Any

import click

from asta.pathways.client import (
    BUDGET_KEY,
    TERMINAL_STATUSES,
    PathwaysClient,
    PathwaysError,
    summarize_result,
    with_default_builder,
)

REQUIRED_FIELDS = ("inputs", "target", "disease_context")


def _client() -> PathwaysClient:
    try:
        return PathwaysClient()
    except Exception as e:
        raise _error(e)


def _echo_json(data: Any) -> None:
    click.echo(json.dumps(data, indent=2))


def _note(message: str) -> None:
    """A line for the person, on stderr so stdout stays parseable."""
    click.echo(message, err=True)


SIGN_IN_HINT = "Not signed in, or the token was not accepted. Run `asta auth login`."
NO_GRANT_MESSAGE = (
    "This account holds no Asta Pathways credits. Asta Pathways is in preview; "
    "ask the Asta team for access."
)
NO_BUDGET_WARNING = (
    f"Warning: no {BUDGET_KEY} in config_override. Without one, the job may "
    "spend all of your available credits."
)


def _error(e: Exception) -> click.ClickException:
    """The error to raise for `e`.

    A refusal from the server keeps its message and the numbers behind it, and
    a 401 also says how to sign in.
    """
    if not isinstance(e, PathwaysError):
        return click.ClickException(str(e))
    lines = [str(e)]
    if e.credits:
        numbers = ", ".join(
            f"{k}: {v}" for k, v in sorted(e.credits.items()) if v is not None
        )
        if numbers:
            lines.append(f"Credits: {numbers}")
    if e.status == 401:
        lines.append(SIGN_IN_HINT)
    return click.ClickException("\n".join(lines))


def _show_balance(client: PathwaysClient) -> None:
    """Print what the caller can spend before a job is submitted.

    Stops only when the server says the caller holds no grant. Whether the
    balance covers the job is the server's call at submit, so no amount is
    compared here; and if credits can't be read, the submit goes ahead.
    """
    try:
        credits = client.get_credits()
    except Exception:
        return
    if not isinstance(credits, dict) or not credits.get("enabled"):
        return
    if credits.get("exempt"):
        return
    if credits.get("enrolled") is False:
        raise click.ClickException(f"{NO_GRANT_MESSAGE} Nothing submitted.")
    if credits.get("available") is not None:
        _note(f"Available credits: {credits['available']}")


def _submitted(client: PathwaysClient, job: dict[str, Any]) -> dict[str, Any]:
    """What to print for a job just submitted: its id, status and Causal UI link.

    The server's own `url` for the job is left out. It names the host that
    answered, which is not the address this client reaches the job at.
    """
    return {
        **{k: v for k, v in job.items() if k != "url"},
        "viewer_url": client.viewer_link(job["id"]) if client.viewer_url else None,
    }


def _has_budget(request: dict[str, Any]) -> bool:
    override = request.get("config_override")
    return isinstance(override, dict) and override.get(BUDGET_KEY) is not None


def _credits_part(job: dict[str, Any]) -> str | None:
    credits = job.get("credits")
    if not isinstance(credits, dict):
        return None
    part = f"credits {credits.get('used', 0)}"
    if credits.get("budget") is not None:
        part += f"/{credits['budget']}"
    if stop := credits.get("stop_message") or credits.get("stop_reason"):
        part += f" ({stop})"
    return part


def _load_request(path: str) -> dict[str, Any]:
    try:
        with open(path) as f:
            request = json.load(f)
    except (OSError, ValueError) as e:
        raise click.ClickException(f"Cannot read {path}: {e}")
    if not isinstance(request, dict):
        raise click.ClickException(f"{path} must hold a JSON object")
    return with_default_builder(request)


def _local_problems(request: dict[str, Any]) -> list[str]:
    """Checks the server would make at submit, so they fail before a round trip."""
    problems = [
        f"missing required field '{k}'" for k in REQUIRED_FIELDS if k not in request
    ]
    inputs = request.get("inputs")
    if "inputs" in request and not inputs:
        problems.append("'inputs' is empty")
    if inputs is not None and not isinstance(inputs, (dict, list, str)):
        problems.append(
            "'inputs' must be a gene list or a {gene: {slope, intercept}} map"
        )
    override = request.get("config_override")
    if override is not None and not isinstance(override, dict):
        problems.append("'config_override' must be an object")
    return problems


def _progress_line(job: dict[str, Any]) -> str:
    progress = job.get("progress") or {}
    parts = [job.get("id", "?"), job.get("status", "?")]
    if phase := progress.get("phase"):
        parts.append(phase)
    if progress.get("step") is not None and progress.get("total_steps"):
        parts.append(f"{progress['step']}/{progress['total_steps']}")
    if message := progress.get("message"):
        parts.append(message)
    if credits := _credits_part(job):
        parts.append(credits)
    if error := job.get("error"):
        parts.append(f"error: {error}")
    return "  ".join(str(p) for p in parts)


def _brief(job: dict[str, Any]) -> dict[str, Any]:
    """The status fields an agent needs, without echoing the whole request."""
    request = job.get("request") or {}
    inputs = request.get("inputs") or {}
    return {
        "id": job.get("id"),
        "status": job.get("status"),
        "builder": request.get("builder"),
        "title": request.get("title"),
        "target": request.get("target"),
        "inputs": len(inputs),
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
        "progress": job.get("progress"),
        "error": job.get("error"),
        "credits": job.get("credits"),
        "parent_job_id": job.get("parent_job_id"),
        "visibility": job.get("visibility"),
    }


format_option = click.option(
    "--format",
    "output_format",
    type=click.Choice(["json", "text"]),
    default="json",
    help="Output format",
)


@click.group()
def pathways():
    """Asta Pathways - build causal pathway graphs from the literature.

    Jobs run for up to a few hours on a shared queue and spend credits (see
    `credits`). Finished graphs open in the Causal UI (see `open`), where you
    can generate hypotheses over them (read them back with `hypotheses`).
    """


@pathways.command()
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["json", "text"]),
    default="text",
    help="Output format",
)
def credits(output_format):
    """Show your Asta Pathways credits."""
    try:
        data = _client().get_credits()
    except Exception as e:
        raise _error(e)
    if output_format == "json":
        _echo_json(data)
        return
    if not data.get("enabled"):
        click.echo("Credits are off on this server; jobs run without them.")
    elif data.get("exempt"):
        click.echo("This account is exempt; its jobs run without credits.")
    elif not data.get("enrolled"):
        click.echo(NO_GRANT_MESSAGE)
    else:
        click.echo(f"Balance:   {data.get('balance', '?')}")
        click.echo(f"Available: {data.get('available', '?')}")


@pathways.command()
@click.argument("builder")
def schema(builder):
    """Show a builder's config_override defaults and JSON schema."""
    try:
        _echo_json(_client().get_schema(builder))
    except Exception as e:
        raise _error(e)


@pathways.command()
@click.argument("request_file", type=click.Path(exists=True, dir_okay=False))
def validate(request_file):
    """Check a request file before submitting it.

    Checks the required fields locally, then validates config_override with the
    builder's own rules. Unrecognized config keys come back as warnings.
    """
    request = _load_request(request_file)
    problems = _local_problems(request)
    if problems:
        _echo_json({"ok": False, "errors": problems})
        sys.exit(1)
    try:
        result = _client().validate_config(
            request["builder"], request.get("config_override") or {}
        )
    except Exception as e:
        raise _error(e)
    _echo_json(result)
    if not (isinstance(result, dict) and result.get("ok")):
        sys.exit(1)


@pathways.command()
@click.argument(
    "files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False)
)
def upload(files):
    """Upload PDFs to use as seed papers.

    Prints the upload ids. Reference them in config_override as
    "seed_papers": [{"upload_id": "..."}].

    The files go in one request of at most 32 MB in total, so upload large
    PDFs one at a time. A PDF needs a text layer: a scan without one can't be
    read.
    """
    try:
        result = _client().upload(list(files))
    except Exception as e:
        raise _error(e)
    _echo_json(result)
    if result["errors"] and not result["uploads"]:
        sys.exit(1)


@pathways.command()
@click.argument("request_file", type=click.Path(exists=True, dir_okay=False))
def submit(request_file):
    """Submit a request file. Prints the job id and its Causal UI link.

    Shows your available credits first. Set config_override.cost_budget_usd to
    cap what the job may spend, in credits; without it the job may spend all
    of them. A config_override field the builder doesn't recognize stops the
    submit, since the job would run without it. If the server refuses the job,
    its message and numbers are printed and nothing is submitted.
    """
    request = _load_request(request_file)
    problems = _local_problems(request)
    if problems:
        raise click.ClickException("; ".join(problems))
    client = _client()
    try:
        check = client.validate_config(
            request["builder"], request.get("config_override") or {}
        )
        if not check.get("ok"):
            _echo_json(check)
            raise click.ClickException(
                "The request failed validation; nothing submitted"
            )
        if check.get("warnings"):
            _echo_json(check)
            raise click.ClickException(
                "config_override has fields the builder would ignore; "
                "fix or remove them. Nothing submitted"
            )
        _show_balance(client)
        if not _has_budget(request):
            _note(NO_BUDGET_WARNING)
        job = client.submit(request)
    except click.ClickException:
        raise
    except Exception as e:
        raise _error(e)
    _echo_json(_submitted(client, job))


@pathways.command()
@click.argument("job_id")
@click.option(
    "--wait", is_flag=True, help="Poll until the job ends or --max-wait passes"
)
@click.option(
    "--max-wait",
    type=click.IntRange(min=0),
    default=480,
    show_default=True,
    help="Seconds to poll with --wait before returning the current status",
)
@format_option
def status(job_id, wait, max_wait, output_format):
    """Show a job's status, progress by phase, and credits.

    With --wait, returns when the job ends or after --max-wait seconds, whichever
    comes first; check "status" in the output and wait again if it is still
    queued or running.
    """
    client = _client()
    try:
        if wait:
            job = client.wait(
                job_id,
                max_wait,
                on_poll=lambda j: click.echo(_progress_line(j), err=True),
            )
        else:
            job = client.get_job(job_id)
    except Exception as e:
        raise _error(e)
    if output_format == "text":
        click.echo(_progress_line(job))
    else:
        _echo_json(_brief(job))


@pathways.command()
@click.argument("job_id")
@click.option(
    "--output",
    "-o",
    type=click.Path(dir_okay=False),
    help="Where to write the graph JSON (default: <job-id>.json)",
)
def result(job_id, output):
    """Download a finished job's graph and summarize it.

    The summary lists inputs that never connected to the graph. A failed job may
    still have a salvaged partial graph; the summary says so with "partial".
    """
    client = _client()
    output = output or f"{job_id}.json"
    try:
        job = client.get_job(job_id)
        if job.get("status") not in ("completed", "failed"):
            raise click.ClickException(
                f"Job {job_id} is {job.get('status')}; no graph yet"
            )
        graph = client.download_result(job_id, output)
    except click.ClickException:
        raise
    except Exception as e:
        raise _error(e)
    requested = list(((job.get("request") or {}).get("inputs") or {}).keys())
    summary = summarize_result(graph, requested)
    summary.update({"id": job_id, "status": job.get("status"), "file": output})
    if client.viewer_url:
        summary["viewer_url"] = client.viewer_link(job_id)
    _echo_json(summary)


@pathways.command()
@click.argument("job_id")
def cost(job_id):
    """Show a finished job's measured spend (one credit is one dollar of it).

    For a job that is still running, `status` shows the credits used so far.
    """
    try:
        _echo_json(_client().get_cost(job_id))
    except Exception as e:
        raise _error(e)


@pathways.command(name="list")
@click.option(
    "--status",
    "status_filter",
    type=click.Choice(["queued", "running", "completed", "failed", "cancelled"]),
    help="Only jobs in this state",
)
@click.option("--page", type=click.IntRange(min=1), default=1, show_default=True)
@click.option("--page-size", type=click.IntRange(1, 100), default=20, show_default=True)
@format_option
def list_jobs(status_filter, page, page_size, output_format):
    """List jobs you can read: your own, plus public ones."""
    try:
        data = _client().list_jobs(page, page_size, status_filter)
    except Exception as e:
        raise _error(e)
    jobs = [_brief(j) for j in data.get("jobs", [])]
    if output_format == "json":
        _echo_json({**data, "jobs": jobs})
        return
    click.echo(f"{data.get('total', len(jobs))} jobs (page {page})")
    for j in jobs:
        click.echo(
            f"  {j['id']}  {j['status']}  {j['builder']}  "
            f"{j['title'] or j['target'] or ''}"
        )


@pathways.command(name="open")
@click.argument("job_id")
@click.option("--launch", is_flag=True, help="Also open the link in a browser")
def open_job(job_id, launch):
    """Print the Causal UI link for a job."""
    try:
        link = _client().viewer_link(job_id)
    except Exception as e:
        raise _error(e)
    click.echo(link)
    if launch:
        click.launch(link)


@pathways.command()
@click.argument("job_id")
def cancel(job_id):
    """Cancel a queued or running job (owner only)."""
    client = _client()
    try:
        job = client.get_job(job_id)
        if job.get("status") in TERMINAL_STATUSES:
            raise click.ClickException(f"Job {job_id} already {job.get('status')}")
        _echo_json(client.cancel(job_id))
    except click.ClickException:
        raise
    except Exception as e:
        raise _error(e)


@pathways.command()
@click.argument("job_id")
@click.argument("instruction")
@click.option(
    "--budget",
    type=click.FloatRange(min=0, min_open=True),
    help="The most the edit may spend, in credits",
)
def edit(job_id, instruction, budget):
    """Edit a job's graph with a free-text instruction.

    Starts a new job that loads JOB_ID's graph and applies INSTRUCTION. The
    result is a new graph derived from the original; the original is unchanged.

    Shows your available credits first. Without --budget the edit may spend
    all of them.
    """
    client = _client()
    try:
        _show_balance(client)
        if budget is None:
            _note(NO_BUDGET_WARNING)
        job = client.edit(job_id, instruction, budget)
    except click.ClickException:
        raise
    except Exception as e:
        raise _error(e)
    _echo_json(_submitted(client, job))


NO_HYPOTHESES_NOTE = (
    "You have no hypotheses for this job's graph. Generate them in the Causal "
    "UI, then run this again. An edited graph is a new job with its own "
    "hypotheses: use that job's id."
)
HYPOTHESES_RUNNING_NOTE = (
    "Hypothesis generation is still running for this graph; the records may change."
)


def _hypothesis_brief(item: dict[str, Any]) -> dict[str, Any]:
    """The fields that say what a hypothesis is and where it stands."""
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "claim": item.get("claim"),
        "kind": item.get("kind"),
        "status": item.get("status_word"),
        "scores": item.get("score_levels") or {},
        "derived_from": item.get("derived_from") or [],
        "updated_at": item.get("updated_at"),
    }


@pathways.command()
@click.argument("job_id")
@click.option(
    "--output",
    "-o",
    type=click.Path(dir_okay=False),
    help="Also write the hypotheses' full text to this markdown file",
)
@click.option(
    "--record",
    "records",
    multiple=True,
    help="With --output, write only this hypothesis id (repeat for more)",
)
@format_option
def hypotheses(job_id, output, records, output_format):
    """List the hypotheses you generated for a job's graph.

    Hypotheses are generated in the Causal UI, over the part of the graph you
    have on the canvas. This reads your own: each person's hypotheses for a
    graph are separate, and someone else's are never returned, even for a
    public job.

    With --output, also writes the full records (the idea, its evidence and
    citations) to one markdown file, to read or to hand to another tool.
    """
    if records and not output:
        raise click.UsageError("--record needs --output")
    client = _client()
    try:
        found = client.get_hypotheses(job_id)
        text = client.export_hypotheses(job_id, list(records)) if output else None
    except Exception as e:
        raise _error(e)
    summary: dict[str, Any] = {"id": job_id, "status": None, "hypotheses": []}
    if found is None or (output and text is None):
        _note(NO_HYPOTHESES_NOTE)
    else:
        summary.update(
            status=found["status"],
            updated_at=found["updated_at"],
            question=found["question"],
            hypotheses=[_hypothesis_brief(h) for h in found["hypotheses"]],
        )
        if found["status"] in ("queued", "running"):
            _note(HYPOTHESES_RUNNING_NOTE)
        if output:
            with open(output, "w", encoding="utf-8") as f:
                f.write(text)
            summary["file"] = output
            if records:
                summary["records_in_file"] = list(records)
    if client.viewer_url:
        summary["viewer_url"] = client.viewer_link(job_id)
    if output_format == "json":
        _echo_json(summary)
        return
    click.echo(f"{len(summary['hypotheses'])} hypotheses for {job_id}")
    for h in summary["hypotheses"]:
        click.echo(f"  {h['id']}  {h['status'] or '?'}  {h['claim'] or ''}")
    if summary.get("file"):
        click.echo(f"Full text: {summary['file']}")

"""Biopathways CLI commands."""

import json
import sys
from typing import Any

import click

from asta.biopathways.client import (
    BUILDERS,
    TERMINAL_STATUSES,
    BiopathwaysClient,
    summarize_result,
    with_default_builder,
)

REQUIRED_FIELDS = ("inputs", "target", "disease_context")


def _client() -> BiopathwaysClient:
    try:
        return BiopathwaysClient()
    except Exception as e:
        raise click.ClickException(str(e))


def _echo_json(data: Any) -> None:
    click.echo(json.dumps(data, indent=2))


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
def biopathways():
    """Biopathways - build causal pathway graphs from the literature.

    Jobs run for up to a few hours on a shared queue. Finished graphs open in
    the Causal UI (see `open`).
    """


@biopathways.command()
@format_option
def builders(output_format):
    """List the builders you can submit to."""
    if output_format == "json":
        _echo_json([{"name": k, "description": v} for k, v in BUILDERS.items()])
        return
    for name, desc in BUILDERS.items():
        click.echo(f"{name}\n  {desc}")


@biopathways.command()
@click.argument("builder")
def schema(builder):
    """Show a builder's config_override defaults and JSON schema."""
    try:
        _echo_json(_client().get_schema(builder))
    except Exception as e:
        raise click.ClickException(str(e))


@biopathways.command()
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
        raise click.ClickException(str(e))
    _echo_json(result)
    if not (isinstance(result, dict) and result.get("ok")):
        sys.exit(1)


@biopathways.command()
@click.argument(
    "files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False)
)
def upload(files):
    """Upload PDFs to use as seed papers.

    Prints the upload ids. Reference them in config_override as
    "seed_papers": [{"upload_id": "..."}].
    """
    try:
        result = _client().upload(list(files))
    except Exception as e:
        raise click.ClickException(str(e))
    _echo_json(result)
    if result["errors"] and not result["uploads"]:
        sys.exit(1)


@biopathways.command()
@click.argument("request_file", type=click.Path(exists=True, dir_okay=False))
def submit(request_file):
    """Submit a request file. Prints the job id and its Causal UI link."""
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
        job = client.submit(request)
    except click.ClickException:
        raise
    except Exception as e:
        raise click.ClickException(str(e))
    job["viewer_url"] = client.viewer_link(job["id"]) if client.viewer_url else None
    _echo_json(job)


@biopathways.command()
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
    """Show a job's status and progress by phase.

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
        raise click.ClickException(str(e))
    if output_format == "text":
        click.echo(_progress_line(job))
    else:
        _echo_json(_brief(job))


@biopathways.command()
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
        raise click.ClickException(str(e))
    requested = list(((job.get("request") or {}).get("inputs") or {}).keys())
    summary = summarize_result(graph, requested)
    summary.update({"id": job_id, "status": job.get("status"), "file": output})
    if client.viewer_url:
        summary["viewer_url"] = client.viewer_link(job_id)
    _echo_json(summary)


@biopathways.command()
@click.argument("job_id")
def cost(job_id):
    """Show a job's LLM spend so far."""
    try:
        _echo_json(_client().get_cost(job_id))
    except Exception as e:
        raise click.ClickException(str(e))


@biopathways.command(name="list")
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
        raise click.ClickException(str(e))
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


@biopathways.command(name="open")
@click.argument("job_id")
@click.option("--launch", is_flag=True, help="Also open the link in a browser")
def open_job(job_id, launch):
    """Print the Causal UI link for a job."""
    try:
        link = _client().viewer_link(job_id)
    except Exception as e:
        raise click.ClickException(str(e))
    click.echo(link)
    if launch:
        click.launch(link)


@biopathways.command()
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
        raise click.ClickException(str(e))


@biopathways.command()
@click.argument("job_id")
@click.argument("instruction")
def edit(job_id, instruction):
    """Edit a job's graph with a free-text instruction.

    Starts a new job that loads JOB_ID's graph and applies INSTRUCTION. The
    result is a new graph derived from the original; the original is unchanged.
    """
    client = _client()
    try:
        job = client.edit(job_id, instruction)
    except Exception as e:
        raise click.ClickException(str(e))
    job["viewer_url"] = client.viewer_link(job["id"]) if client.viewer_url else None
    _echo_json(job)

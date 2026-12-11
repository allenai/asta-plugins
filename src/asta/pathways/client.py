"""Asta Pathways builder API client (stdlib only).

The client sends a bearer token and never reads anything out of it: the builder
derives the job's owner server-side, and none of its routes take a user id.
"""

import json
import mimetypes
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from asta.utils.config import get_api_config, get_config_path
from asta.utils.headers import identity_headers

DEFAULT_BUILDER = "pathway_agent"

# The config_override key that caps what a job may spend, in credits.
BUDGET_KEY = "cost_budget_usd"

TERMINAL_STATUSES = {"completed", "failed", "cancelled"}

_JSON_TIMEOUT = 60
# The server reads each PDF's text before it answers an upload.
_UPLOAD_TIMEOUT = 300
_STREAM_CHUNK = 1 << 20


def with_default_builder(request: dict[str, Any]) -> dict[str, Any]:
    """`request` with DEFAULT_BUILDER filled in when it names no builder."""
    if request.get("builder"):
        return request
    return {**request, "builder": DEFAULT_BUILDER}


class PathwaysError(Exception):
    """An HTTP error from the builder, with its status and decoded body.

    ``detail`` is the server's message. ``credits`` holds the numbers behind a
    credits refusal (such as ``available`` and ``required``), when the body
    carries them.
    """

    def __init__(self, status: int, body: Any):
        self.status = status
        self.body = body
        self.detail = body.get("detail", body) if isinstance(body, dict) else body
        credits = body.get("credits") if isinstance(body, dict) else None
        self.credits: dict[str, Any] = credits if isinstance(credits, dict) else {}
        super().__init__(f"API error {status}: {self.detail}")


def _decode(raw: bytes) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode(errors="replace")


def _resolve_token(access_token: str | None) -> str:
    if access_token:
        return access_token
    from asta.utils.auth_helper import get_access_token

    return get_access_token()


class PathwaysClient:
    """Client for the Asta Pathways builder's job and hypothesis API."""

    def __init__(
        self,
        base_url: str | None = None,
        access_token: str | None = None,
        viewer_url: str | None = None,
    ):
        config: dict[str, Any] = {}
        if base_url is None or viewer_url is None:
            try:
                config = get_api_config("pathways")
            except (KeyError, FileNotFoundError):
                config = {}
        base_url = base_url or config.get("base_url")
        if not base_url:
            raise ValueError(
                f"No value for apis.pathways.base_url in {get_config_path()}"
            )
        self.base_url = base_url.rstrip("/")
        self.viewer_url = (viewer_url or config.get("viewer_url") or "").rstrip("/")
        self.headers = {
            **identity_headers(),
            "Authorization": f"Bearer {_resolve_token(access_token)}",
            "Accept": "application/json",
        }

    # -- HTTP ------------------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        data: bytes | None = None,
        content_type: str | None = None,
        ok_statuses: tuple[int, ...] = (),
        timeout: float = _JSON_TIMEOUT,
    ) -> tuple[int, Any]:
        """Send a request; return (status, decoded body).

        Raises PathwaysError on an HTTP error unless its status is in
        ``ok_statuses`` (some routes answer a useful body with 207 or 422).
        """
        headers = dict(self.headers)
        if body is not None:
            data = json.dumps(body).encode()
            content_type = "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, _decode(resp.read())
        except urllib.error.HTTPError as e:
            decoded = _decode(e.read() if e.fp else b"")
            if e.code in ok_statuses:
                return e.code, decoded
            raise PathwaysError(e.code, decoded) from None

    def _get(self, path: str) -> Any:
        return self._request("GET", path)[1]

    def _post(self, path: str, body: Any) -> Any:
        return self._request("POST", path, body)[1]

    # -- Credits -----------------------------------------------------------------

    def get_credits(self) -> dict[str, Any]:
        """The caller's credits, as the server reports them.

        ``enabled`` says whether jobs run on credits and ``exempt`` whether
        this caller runs without them. Otherwise ``enrolled`` says whether they
        hold a grant, ``balance`` what they hold, and ``available`` what they
        can start work with.
        """
        return self._get("/api/credits")

    # -- Builders ----------------------------------------------------------------

    def get_schema(self, builder: str) -> dict[str, Any]:
        """The builder's config_override defaults and JSON schema."""
        return self._get(f"/api/builders/{_q(builder)}/config_schema")

    def validate_config(self, builder: str, config: dict[str, Any]) -> dict[str, Any]:
        """Validate a config_override with the worker's own rules.

        Returns ``{"ok": true[, "warnings": [...]]}`` or
        ``{"ok": false, "errors": [...]}``. On top of the server's check, a
        field the builder's form marks required (``ui.required`` in the schema,
        such as pathway_agent's ``instruction``) must be non-empty: the server
        accepts it missing, and the job then fails only after it leaves the
        queue.
        """
        missing = required_fields(self.get_schema(builder), config)
        _, body = self._request(
            "POST",
            f"/api/builders/{_q(builder)}/validate_config",
            config,
            ok_statuses=(422,),
        )
        if missing:
            errors = list(body.get("errors") or []) if isinstance(body, dict) else []
            errors += [
                {
                    "loc": [name],
                    "msg": "required by this builder; set it in config_override",
                }
                for name in missing
            ]
            body = {
                **(body if isinstance(body, dict) else {}),
                "ok": False,
                "errors": errors,
            }
        return body

    # -- Jobs ------------------------------------------------------------------

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        """Submit a PathwayRequest. Returns {id, status, url}.

        A request without a builder gets DEFAULT_BUILDER, never the server's
        own default.
        """
        return self._post("/api/jobs", with_default_builder(request))

    def edit(
        self, job_id: str, instruction: str, budget: float | None = None
    ) -> dict[str, Any]:
        """Submit an editor_agent job that edits an existing job's graph.

        The body matches the Causal UI's "Edit base graph" form: the base graph
        is authoritative server-side, so inputs, target and disease context
        are placeholders. The result is a new graph derived from the base.
        ``budget`` caps what the edit may spend, in credits.
        """
        if not job_id:
            raise ValueError("A base job id is required")
        instruction = instruction.strip()
        if not instruction:
            raise ValueError("An instruction is required")
        config: dict[str, Any] = {"base_graph_id": job_id, "instruction": instruction}
        if budget is not None:
            config[BUDGET_KEY] = budget
        return self.submit(
            {
                "builder": "editor_agent",
                "inputs": {},
                "target": "(edit)",
                "disease_context": "",
                "config_override": config,
            }
        )

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self._get(f"/api/jobs/{_q(job_id)}")

    def wait(
        self,
        job_id: str,
        max_wait: float,
        *,
        on_poll: Callable[[dict[str, Any]], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> dict[str, Any]:
        """Poll until the job ends or ``max_wait`` seconds pass.

        Returns the last status either way; the caller checks ``status``.
        Polls start at 10 s and back off to 60 s.
        """
        deadline = clock() + max_wait
        interval = 10.0
        while True:
            job = self.get_job(job_id)
            if on_poll:
                on_poll(job)
            remaining = deadline - clock()
            if job.get("status") in TERMINAL_STATUSES or remaining <= 0:
                return job
            sleep(min(interval, remaining))
            interval = min(interval * 1.5, 60.0)

    def cancel(self, job_id: str) -> Any:
        return self._post(f"/api/jobs/{_q(job_id)}/cancel", {})

    def get_cost(self, job_id: str) -> dict[str, Any]:
        return self._get(f"/api/jobs/{_q(job_id)}/cost")

    def list_jobs(
        self, page: int = 1, page_size: int = 20, status: str | None = None
    ) -> dict[str, Any]:
        """Jobs the caller can read: their own, plus public ones."""
        params: dict[str, Any] = {"page": page, "page_size": page_size}
        if status:
            params["status"] = status
        return self._get(f"/api/jobs?{urllib.parse.urlencode(params)}")

    def download_result(self, job_id: str, output: str) -> dict[str, Any]:
        """Stream a job's graph (a WorkflowOutput, often several MB) to a file.

        Returns the parsed graph, for summarizing. ``output`` is replaced only
        once the whole graph has arrived and parsed.
        """
        req = urllib.request.Request(
            f"{self.base_url}/api/jobs/{_q(job_id)}/result", headers=self.headers
        )
        tmp = f"{output}.tmp"
        try:
            with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as f:
                while chunk := resp.read(_STREAM_CHUNK):
                    f.write(chunk)
            with open(tmp) as f:
                graph = json.load(f)
        except urllib.error.HTTPError as e:
            _remove(tmp)
            raise PathwaysError(e.code, _decode(e.read() if e.fp else b"")) from None
        except ValueError:
            _remove(tmp)
            raise ValueError(
                f"The server's result for job {job_id} is not JSON; "
                f"{output} was not written"
            ) from None
        except BaseException:
            _remove(tmp)
            raise
        os.replace(tmp, output)
        return graph

    # -- Hypotheses ----------------------------------------------------------------
    #
    # Hypotheses live in a workspace, and these methods reach a workspace only
    # by asking the server for the caller's own one for a job's graph. They
    # take no workspace id, so they can't be pointed at a workspace someone
    # else made, even a public one.

    def _own_workspace(self, job_id: str) -> str | None:
        """The id of the caller's hypothesis workspace for this job's graph.

        None when the caller has generated no hypotheses for it. The server
        keeps one workspace per graph and user, and only its owner can attach
        one, so the id it returns is always a workspace the caller owns.
        """
        if not job_id:
            raise ValueError("A job id is required")
        body = self._get(f"/api/hypogen/graphs/{_q(job_id)}/workspace")
        return body.get("workspace_id") if isinstance(body, dict) else None

    def get_hypotheses(self, job_id: str) -> dict[str, Any] | None:
        """The caller's hypotheses for a job's graph, or None if they have none.

        Returns ``{"status", "updated_at", "question", "hypotheses"}``.
        ``status`` is the workspace's: ``running`` or ``queued`` means the
        records may still change.
        """
        ws_id = self._own_workspace(job_id)
        if ws_id is None:
            return None
        workspace = self._get(f"/api/workspaces/{_q(ws_id)}")
        return {
            "status": workspace.get("status"),
            "updated_at": workspace.get("updated_at"),
            "question": (workspace.get("request") or {}).get("question"),
            "hypotheses": self._get(f"/api/workspaces/{_q(ws_id)}/hypotheses"),
        }

    def export_hypotheses(
        self, job_id: str, records: list[str] | None = None
    ) -> str | None:
        """The full text of the caller's hypotheses for a job's graph, as one
        markdown document, or None if they have none.

        ``records`` limits it to those hypothesis ids; the server answers 404
        when one of them does not exist.
        """
        ws_id = self._own_workspace(job_id)
        if ws_id is None:
            return None
        path = f"/api/workspaces/{_q(ws_id)}/export/hypotheses.md"
        if records:
            path += "?" + urllib.parse.urlencode({"records": ",".join(records)})
        req = urllib.request.Request(f"{self.base_url}{path}", headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=_JSON_TIMEOUT) as resp:
                return resp.read().decode()
        except urllib.error.HTTPError as e:
            raise PathwaysError(e.code, _decode(e.read() if e.fp else b"")) from None

    # -- Uploads -----------------------------------------------------------------

    def upload(self, paths: list[str]) -> dict[str, Any]:
        """Upload PDFs to use as a build's seed papers.

        All the files go in one request, which can be at most 32 MB.

        Returns ``{"uploads": [...], "errors": [...]}``. The server answers 207
        when some files landed and some didn't, and 413/422 when every file
        failed; each error names its file, status and reason.
        """
        boundary = f"asta-{secrets.token_hex(16)}"
        parts: list[bytes] = []
        for path in paths:
            name = os.path.basename(path)
            ctype = mimetypes.guess_type(name)[0] or "application/pdf"
            with open(path, "rb") as f:
                content = f.read()
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="files"; '
                    f'filename="{_header_safe(name)}"\r\n'
                    f"Content-Type: {ctype}\r\n\r\n"
                ).encode()
                + content
                + b"\r\n"
            )
        data = b"".join(parts) + f"--{boundary}--\r\n".encode()
        status, body = self._request(
            "POST",
            "/api/uploads",
            data=data,
            content_type=f"multipart/form-data; boundary={boundary}",
            ok_statuses=(207, 413, 422),
            timeout=_UPLOAD_TIMEOUT,
        )
        if isinstance(body, dict) and "uploads" in body:
            body.setdefault("errors", [])
            return body
        # A uniform failure answers with a plain error body, not the list.
        detail = body.get("detail", body) if isinstance(body, dict) else body
        return {
            "uploads": [],
            "errors": [
                {"filename": os.path.basename(p), "status": status, "detail": detail}
                for p in paths
            ],
        }

    # -- Links -------------------------------------------------------------------

    def viewer_link(self, job_id: str) -> str:
        """The Causal UI link that opens this job's graph."""
        if not self.viewer_url:
            raise ValueError(
                f"No value for apis.pathways.viewer_url in {get_config_path()}"
            )
        return f"{self.viewer_url}/?job={urllib.parse.quote(job_id, safe='')}"


def required_fields(schema_body: dict[str, Any], config: dict[str, Any]) -> list[str]:
    """Fields the builder's schema marks ``ui.required`` that ``config`` leaves empty."""
    properties = (schema_body.get("schema") or {}).get("properties") or {}
    return [
        name
        for name, prop in properties.items()
        if isinstance(prop, dict)
        and (prop.get("ui") or {}).get("required")
        and config.get(name) in (None, "", [], {})
    ]


def _q(segment: str) -> str:
    return urllib.parse.quote(segment, safe="")


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _header_safe(name: str) -> str:
    return name.replace('"', "_").replace("\r", "_").replace("\n", "_")


# -- Result summary ----------------------------------------------------------------


def summarize_result(
    output: dict[str, Any], requested_inputs: list[str] | None = None
) -> dict[str, Any]:
    """Summarize a job's graph: size, and which inputs never connected.

    Input nodes are recorded at ``extra.pathway.input_node_ids`` and as the keys
    of ``extra.pathway.inputs``; older graphs mark them with category
    ``"input"``. An input with no incident edge, or a requested input with no
    node at all, is reported as unconnected. A failed job's salvaged graph
    carries ``extra.partial_snapshot``.
    """
    graph = output.get("graph") or {}
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    extra = output.get("extra") or {}
    pathway = extra.get("pathway") or {}

    labels = {n.get("node_id"): n.get("label") or n.get("node_id") for n in nodes}
    if "input_node_ids" in pathway:
        input_ids = set(pathway.get("input_node_ids") or [])
    else:
        input_ids = {n.get("node_id") for n in nodes if n.get("category") == "input"}
    input_ids |= set((pathway.get("inputs") or {}).keys())

    touched: set[str] = set()
    for e in edges:
        touched.add(e.get("source_node_id"))
        touched.add(e.get("target_node_id"))

    unconnected = sorted(
        labels.get(nid) or nid for nid in input_ids if nid not in touched
    )
    present = {str(labels.get(nid) or nid).strip().lower() for nid in input_ids} | {
        str(nid).strip().lower() for nid in input_ids
    }
    missing = sorted(
        name for name in (requested_inputs or []) if name.strip().lower() not in present
    )

    summary: dict[str, Any] = {
        "nodes": len(nodes),
        "edges": len(edges),
        "inputs": len(input_ids),
        "unconnected_inputs": unconnected,
        "inputs_not_in_graph": missing,
        "partial": "partial_snapshot" in extra,
    }
    if title := pathway.get("title") or (output.get("metadata") or {}).get("query"):
        summary["title"] = title
    return summary

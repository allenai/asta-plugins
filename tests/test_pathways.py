"""Tests for the pathways client and CLI, mocked at the urllib level."""

import io
import json
import urllib.error

import pytest
from click.testing import CliRunner

from asta.pathways import client as client_mod
from asta.pathways.client import (
    PathwaysClient,
    PathwaysError,
    summarize_result,
)
from asta.pathways.commands import pathways

GATEWAY = "https://gateway.example"
BASE = f"{GATEWAY}/api/pathways"
VIEWER = "https://viewer.example"


class _Resp:
    def __init__(self, body: bytes = b"{}", status: int = 200):
        self._buf = io.BytesIO(body)
        self.status = status

    def read(self, n: int = -1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(url: str, code: int, body: dict) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url, code, "err", {}, io.BytesIO(json.dumps(body).encode())
    )


@pytest.fixture
def server(monkeypatch):
    """Route requests by (method, path) to canned responses; record each request."""

    class Server:
        routes: dict = {}
        requests: list = []
        timeouts: list = []

    def fake_urlopen(req, timeout=None):
        Server.requests.append(req)
        Server.timeouts.append(timeout)
        path = req.full_url[len(BASE) :]
        key = (req.get_method(), path.split("?")[0])
        if key not in Server.routes:
            raise AssertionError(f"unexpected request {key}")
        answer = Server.routes[key]
        if callable(answer):
            answer = answer(req)
        code, body = answer
        if code >= 400:
            raise _http_error(req.full_url, code, body)
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return _Resp(raw, code)

    monkeypatch.setattr(client_mod.urllib.request, "urlopen", fake_urlopen)
    return Server


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("ASTA_GATEWAY_URL", GATEWAY)
    monkeypatch.setenv("ASTA_PATHWAYS_VIEWER_URL", VIEWER)
    monkeypatch.setenv("ASTA_TOKEN", "gateway-token")


PA_SCHEMA = {
    "default": {"instruction": None},
    "schema": {
        "properties": {
            "instruction": {"default": None, "ui": {"required": True}},
            "evidence_guidance": {"default": ""},
        }
    },
}


def _schema_routes(server, builder="pathway_agent", schema=PA_SCHEMA):
    server.routes[("GET", f"/api/builders/{builder}/config_schema")] = (200, schema)


def _client() -> PathwaysClient:
    return PathwaysClient(base_url=BASE, viewer_url=VIEWER)


def _job(status="running", **kw):
    return {
        "id": "job-1",
        "status": status,
        "created_at": "2026-11-06T00:00:00Z",
        "updated_at": "2026-11-06T00:01:00Z",
        "request": {
            "builder": "bfs",
            "inputs": {"APP": {"slope": 1.0, "intercept": 0.0}, "TREM2": {}},
            "target": "neuroinflammation",
            "disease_context": "AD",
        },
        "progress": {"phase": "bfs", "step": 2, "total_steps": 5, "message": "depth 1"},
        **kw,
    }


class TestAuth:
    def test_sends_the_asta_token(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job())
        _client().get_job("job-1")
        assert server.requests[0].get_header("Authorization") == "Bearer gateway-token"

    def test_token_need_not_be_a_jwt(self, server):
        # The client never decodes the token: an opaque string works.
        server.routes[("GET", "/api/jobs")] = (200, {"jobs": [], "total": 0})
        PathwaysClient(base_url=BASE, access_token="opaque").list_jobs()
        assert server.requests[0].get_header("Authorization") == "Bearer opaque"

    def test_sends_client_identification_headers(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job())
        _client().get_job("job-1")
        assert server.requests[0].get_header("X-asta-client") == "cli"

    def test_endpoint_is_the_gateway_route(self, monkeypatch):
        # No setting but the gateway's own moves these commands elsewhere.
        monkeypatch.setenv("ASTA_PATHWAYS_URL", "https://elsewhere.example")
        monkeypatch.setenv("ASTA_PATHWAYS_TOKEN", "other-token")
        c = PathwaysClient()
        assert c.base_url == BASE
        assert c.headers["Authorization"] == "Bearer gateway-token"
        assert c.viewer_link("job 1") == f"{VIEWER}/?job=job%201"


class TestSubmit:
    def test_defaults_to_pathway_agent(self, server):
        # Never the server's own default builder.
        server.routes[("POST", "/api/jobs")] = (
            201,
            {"id": "job-1", "status": "queued", "url": ""},
        )
        _client().submit({"inputs": ["APP"], "target": "x", "disease_context": ""})
        assert json.loads(server.requests[0].data)["builder"] == "pathway_agent"

    def test_posts_request(self, server):
        server.routes[("POST", "/api/jobs")] = (
            201,
            {"id": "job-1", "status": "queued", "url": "/api/jobs/job-1"},
        )
        req = {
            "builder": "bfs",
            "inputs": ["APP"],
            "target": "x",
            "disease_context": "",
        }
        assert _client().submit(req)["id"] == "job-1"
        assert json.loads(server.requests[0].data) == req

    def test_edit_sends_the_editor_agent_body(self, server):
        server.routes[("POST", "/api/jobs")] = (
            201,
            {"id": "job-2", "status": "queued", "url": ""},
        )
        _client().edit("job-1", "  merge the two APP nodes  ")
        assert json.loads(server.requests[0].data) == {
            "builder": "editor_agent",
            "inputs": {},
            "target": "(edit)",
            "disease_context": "",
            "config_override": {
                "base_graph_id": "job-1",
                "instruction": "merge the two APP nodes",
            },
        }

    def test_edit_sends_a_budget_when_given(self, server):
        server.routes[("POST", "/api/jobs")] = (
            201,
            {"id": "job-2", "status": "queued", "url": ""},
        )
        _client().edit("job-1", "merge the two APP nodes", budget=20)
        sent = json.loads(server.requests[0].data)["config_override"]
        assert sent["cost_budget_usd"] == 20

    def test_edit_rejects_empty_instruction(self, server):
        with pytest.raises(ValueError):
            _client().edit("job-1", "   ")


class TestValidate:
    def test_422_returns_the_error_body(self, server):
        _schema_routes(server)
        body = {"ok": False, "errors": [{"loc": ["model"], "msg": "bad"}]}
        server.routes[("POST", "/api/builders/pathway_agent/validate_config")] = (
            422,
            body,
        )
        assert _client().validate_config("pathway_agent", {"instruction": "x"}) == body

    def test_ui_required_field_missing_fails_even_when_server_accepts(self, server):
        _schema_routes(server)
        server.routes[("POST", "/api/builders/pathway_agent/validate_config")] = (
            200,
            {"ok": True},
        )
        result = _client().validate_config("pathway_agent", {"instruction": ""})
        assert result["ok"] is False
        assert [e["loc"] for e in result["errors"]] == [["instruction"]]

    def test_ui_required_field_present_passes(self, server):
        _schema_routes(server)
        server.routes[("POST", "/api/builders/pathway_agent/validate_config")] = (
            200,
            {"ok": True},
        )
        assert _client().validate_config("pathway_agent", {"instruction": "build"}) == {
            "ok": True
        }

    def test_other_errors_raise(self, server):
        server.routes[("GET", "/api/builders/nope/config_schema")] = (
            404,
            {"detail": "unknown builder"},
        )
        with pytest.raises(PathwaysError, match="unknown builder"):
            _client().validate_config("nope", {})


class TestWait:
    def test_returns_when_terminal(self, server):
        states = iter(["queued", "running", "completed"])
        server.routes[("GET", "/api/jobs/job-1")] = lambda req: (
            200,
            _job(next(states)),
        )
        slept = []
        job = _client().wait("job-1", 480, sleep=slept.append, clock=lambda: 0.0)
        assert job["status"] == "completed"
        assert slept == [10.0, 15.0]

    def test_returns_current_status_at_max_wait(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job("running"))
        now = [0.0]

        def sleep(s):
            now[0] += s

        job = _client().wait("job-1", 30, sleep=sleep, clock=lambda: now[0])
        assert job["status"] == "running"
        assert now[0] == 30


class TestUpload:
    @pytest.fixture
    def pdfs(self, tmp_path):
        paths = []
        for name in ("a.pdf", "b.pdf"):
            p = tmp_path / name
            p.write_bytes(b"%PDF-1.4 " + name.encode())
            paths.append(str(p))
        return paths

    def test_multipart_field_is_files(self, server, pdfs):
        server.routes[("POST", "/api/uploads")] = (
            201,
            {"uploads": [{"upload_id": "u1"}, {"upload_id": "u2"}], "errors": []},
        )
        result = _client().upload(pdfs)
        req = server.requests[0]
        ctype = req.get_header("Content-type")
        assert ctype.startswith("multipart/form-data; boundary=")
        assert req.data.count(b'name="files"; filename=') == 2
        assert b'filename="a.pdf"' in req.data and b"%PDF-1.4 b.pdf" in req.data
        assert [u["upload_id"] for u in result["uploads"]] == ["u1", "u2"]

    def test_upload_waits_longer_than_other_calls(self, server, pdfs):
        server.routes[("POST", "/api/uploads")] = (201, {"uploads": [], "errors": []})
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job())
        _client().upload(pdfs)
        _client().get_job("job-1")
        assert server.timeouts == [300, 60]

    def test_207_is_partial_success(self, server, pdfs):
        body = {
            "uploads": [{"upload_id": "u1"}],
            "errors": [{"filename": "b.pdf", "status": 413, "detail": "too big"}],
        }
        server.routes[("POST", "/api/uploads")] = (207, body)
        assert _client().upload(pdfs) == body

    def test_uniform_failure_names_every_file(self, server, pdfs):
        server.routes[("POST", "/api/uploads")] = (422, {"detail": "not a PDF"})
        result = _client().upload(pdfs)
        assert result["uploads"] == []
        assert [e["filename"] for e in result["errors"]] == ["a.pdf", "b.pdf"]
        assert {e["status"] for e in result["errors"]} == {422}


def _graph(**extra):
    return {
        "graph": {
            "nodes": [
                {"node_id": "n_app", "label": "APP"},
                {"node_id": "n_trem2", "label": "TREM2"},
                {"node_id": "n_t", "label": "neuroinflammation"},
            ],
            "edges": [{"source_node_id": "n_app", "target_node_id": "n_t"}],
        },
        "extra": {
            "pathway": {
                "input_node_ids": ["n_app", "n_trem2"],
                "inputs": {"n_app": {}, "n_trem2": {}},
                "title": "AD inflammation",
            },
            **extra,
        },
    }


class TestSummarize:
    def test_reports_unconnected_and_missing_inputs(self):
        s = summarize_result(_graph(), ["APP", "TREM2", "CD33"])
        assert s["nodes"] == 3 and s["edges"] == 1 and s["inputs"] == 2
        assert s["unconnected_inputs"] == ["TREM2"]
        assert s["inputs_not_in_graph"] == ["CD33"]
        assert s["partial"] is False
        assert s["title"] == "AD inflammation"

    def test_flags_a_partial_snapshot(self):
        assert (
            summarize_result(_graph(partial_snapshot={"reason": "x"}))["partial"]
            is True
        )

    def test_legacy_input_category(self):
        out = {
            "graph": {
                "nodes": [{"node_id": "a", "label": "A", "category": "input"}],
                "edges": [],
            }
        }
        assert summarize_result(out)["unconnected_inputs"] == ["A"]


class TestCli:
    def _run(self, *args):
        return CliRunner().invoke(pathways, list(args), catch_exceptions=False)

    def _write(self, tmp_path, request):
        p = tmp_path / "request.json"
        p.write_text(json.dumps(request))
        return str(p)

    def test_validate_reports_local_problems_without_calling(self, server, tmp_path):
        r = self._run("validate", self._write(tmp_path, {"inputs": ["APP"]}))
        assert r.exit_code == 1
        assert "target" in r.output and server.requests == []

    def test_validate_defaults_to_pathway_agent(self, server, tmp_path):
        _schema_routes(server)
        server.routes[("POST", "/api/builders/pathway_agent/validate_config")] = (
            200,
            {"ok": True},
        )
        req = {
            "inputs": ["APP"],
            "target": "x",
            "disease_context": "",
            "config_override": {"instruction": "build"},
        }
        r = self._run("validate", self._write(tmp_path, req))
        assert r.exit_code == 0

    def test_validate_flags_missing_instruction(self, server, tmp_path):
        _schema_routes(server)
        server.routes[("POST", "/api/builders/pathway_agent/validate_config")] = (
            200,
            {"ok": True},
        )
        req = {
            "builder": "pathway_agent",
            "inputs": ["APP"],
            "target": "x",
            "disease_context": "",
        }
        r = self._run("validate", self._write(tmp_path, req))
        assert r.exit_code == 1 and "instruction" in r.output
        assert json.loads(server.requests[1].data) == {}

    def test_submit_refuses_invalid_request(self, server, tmp_path):
        _schema_routes(server)
        server.routes[("POST", "/api/builders/pathway_agent/validate_config")] = (
            200,
            {"ok": True},
        )
        req = {
            "builder": "pathway_agent",
            "inputs": ["APP"],
            "target": "x",
            "disease_context": "",
        }
        r = CliRunner().invoke(pathways, ["submit", self._write(tmp_path, req)])
        assert r.exit_code != 0 and "nothing submitted" in r.output
        assert all(
            q.full_url.endswith(("config_schema", "validate_config"))
            for q in server.requests
        )

    def test_submit_refuses_ignored_config_fields(self, server, tmp_path):
        _schema_routes(server)
        server.routes[("POST", "/api/builders/pathway_agent/validate_config")] = (
            200,
            {
                "ok": True,
                "warnings": [{"loc": ["evidence_guidence"], "msg": "unknown"}],
            },
        )
        req = {
            "inputs": ["APP"],
            "target": "x",
            "disease_context": "",
            "config_override": {"instruction": "build", "evidence_guidence": "human"},
        }
        r = CliRunner().invoke(pathways, ["submit", self._write(tmp_path, req)])
        assert r.exit_code != 0 and "evidence_guidence" in r.output
        assert "Nothing submitted" in r.output
        assert all(
            q.full_url.endswith(("config_schema", "validate_config"))
            for q in server.requests
        )

    def test_result_keeps_the_old_file_when_the_answer_is_not_json(
        self, server, tmp_path
    ):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job("completed"))
        server.routes[("GET", "/api/jobs/job-1/result")] = (200, b"<html>oops</html>")
        target = tmp_path / "g.json"
        target.write_text('{"kept": true}')
        r = CliRunner().invoke(pathways, ["result", "job-1", "-o", str(target)])
        assert r.exit_code == 1 and "not JSON" in r.output
        assert target.read_text() == '{"kept": true}'
        assert not (tmp_path / "g.json.tmp").exists()

    def test_submit_prints_viewer_link(self, server, tmp_path):
        _schema_routes(server, "bfs", {"schema": {"properties": {}}})
        server.routes[("POST", "/api/builders/bfs/validate_config")] = (
            200,
            {"ok": True},
        )
        server.routes[("POST", "/api/jobs")] = (
            201,
            {"id": "job-1", "status": "queued", "url": ""},
        )
        req = {
            "builder": "bfs",
            "inputs": ["APP"],
            "target": "x",
            "disease_context": "",
        }
        r = self._run("submit", self._write(tmp_path, req))
        assert r.exit_code == 0
        assert json.loads(r.stdout)["viewer_url"] == f"{VIEWER}/?job=job-1"

    def test_status_brief(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job())
        out = json.loads(self._run("status", "job-1").output)
        assert out["status"] == "running" and out["inputs"] == 2
        assert out["progress"]["phase"] == "bfs"

    def test_result_refuses_unfinished_job(self, server, tmp_path):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job("queued"))
        r = CliRunner().invoke(
            pathways, ["result", "job-1", "-o", str(tmp_path / "g.json")]
        )
        assert r.exit_code != 0 and "queued" in r.output

    def test_result_writes_file_and_summary(self, server, tmp_path):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job("completed"))
        server.routes[("GET", "/api/jobs/job-1/result")] = (200, _graph())
        out_file = tmp_path / "g.json"
        r = self._run("result", "job-1", "-o", str(out_file))
        summary = json.loads(r.output)
        assert json.loads(out_file.read_text())["graph"]["edges"]
        assert summary["unconnected_inputs"] == ["TREM2"]
        assert summary["viewer_url"] == f"{VIEWER}/?job=job-1"
        assert not (tmp_path / "g.json.tmp").exists()

    def test_cancel_skips_finished_job(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job("completed"))
        r = CliRunner().invoke(pathways, ["cancel", "job-1"])
        assert r.exit_code != 0 and "already completed" in r.output
        assert len(server.requests) == 1

    def test_open_prints_link(self):
        assert self._run("open", "job-1").output.strip() == f"{VIEWER}/?job=job-1"


ENROLLED = {
    "enabled": True,
    "exempt": False,
    "enrolled": True,
    "balance": 1000,
    "available": 840,
}
NOT_ENROLLED = {**ENROLLED, "enrolled": False, "balance": 0, "available": 0}
REQUEST = {
    "builder": "pathway_agent",
    "inputs": ["APP"],
    "target": "x",
    "disease_context": "",
    "config_override": {"instruction": "build", "cost_budget_usd": 250},
}


class TestCredits:
    """The credits command, and what submit and edit do with credits."""

    def _run(self, *args):
        return CliRunner().invoke(pathways, list(args))

    def _submit_routes(self, server, credits=ENROLLED, answer=None):
        _schema_routes(server)
        server.routes[("POST", "/api/builders/pathway_agent/validate_config")] = (
            200,
            {"ok": True},
        )
        server.routes[("GET", "/api/credits")] = (200, credits)
        server.routes[("POST", "/api/jobs")] = answer or (
            201,
            {
                "id": "job-1",
                "status": "queued",
                "url": "http://upstream.example/api/jobs/job-1",
            },
        )

    def _request_file(self, tmp_path, request=REQUEST):
        p = tmp_path / "request.json"
        p.write_text(json.dumps(request))
        return str(p)

    def _posted(self, server):
        return [q for q in server.requests if q.full_url.endswith("/api/jobs")]

    def test_error_keeps_the_credits_part(self, server):
        body = {
            "detail": "Not enough credits: 10 available, 150 needed to start.",
            "credits": {"available": 10, "required": 150},
        }
        server.routes[("POST", "/api/jobs")] = (402, body)
        with pytest.raises(PathwaysError) as exc:
            _client().submit(REQUEST)
        assert exc.value.status == 402
        assert exc.value.detail == body["detail"]
        assert exc.value.credits == {"available": 10, "required": 150}

    def test_error_without_a_credits_part(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (404, {"detail": "Not found"})
        with pytest.raises(PathwaysError) as exc:
            _client().get_job("job-1")
        assert exc.value.credits == {}

    def test_credits_text(self, server):
        server.routes[("GET", "/api/credits")] = (200, ENROLLED)
        r = self._run("credits")
        assert r.exit_code == 0
        assert "Balance:   1000" in r.output and "Available: 840" in r.output

    def test_credits_json_is_the_server_body(self, server):
        server.routes[("GET", "/api/credits")] = (200, ENROLLED)
        r = self._run("credits", "--format", "json")
        assert json.loads(r.output) == ENROLLED

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ({"enabled": False, "exempt": False}, "Credits are off"),
            ({"enabled": True, "exempt": True}, "exempt"),
            (NOT_ENROLLED, "in preview"),
        ],
    )
    def test_credits_text_without_a_balance(self, server, body, expected):
        server.routes[("GET", "/api/credits")] = (200, body)
        r = self._run("credits")
        assert r.exit_code == 0 and expected in r.output
        assert "Balance" not in r.output

    def test_submit_shows_the_balance_then_submits(self, server, tmp_path):
        self._submit_routes(server)
        r = self._run("submit", self._request_file(tmp_path))
        assert r.exit_code == 0
        assert "Available credits: 840" in r.stderr
        assert "Warning" not in r.stderr
        assert json.loads(r.stdout) == {
            "id": "job-1",
            "status": "queued",
            "viewer_url": f"{VIEWER}/?job=job-1",
        }
        sent = json.loads(self._posted(server)[0].data)
        assert sent["config_override"]["cost_budget_usd"] == 250

    def test_submit_warns_without_a_budget(self, server, tmp_path):
        self._submit_routes(server)
        request = {**REQUEST, "config_override": {"instruction": "build"}}
        r = self._run("submit", self._request_file(tmp_path, request))
        assert r.exit_code == 0
        assert "no cost_budget_usd" in r.stderr
        assert json.loads(r.stdout)["id"] == "job-1"

    def test_submit_stops_without_a_grant(self, server, tmp_path):
        self._submit_routes(server, credits=NOT_ENROLLED)
        r = self._run("submit", self._request_file(tmp_path))
        assert r.exit_code != 0
        assert "in preview" in r.output and "Nothing submitted" in r.output
        assert self._posted(server) == []

    def test_submit_never_compares_the_balance_with_a_minimum(self, server, tmp_path):
        # One credit available: whether that covers the job is the server's call.
        self._submit_routes(server, credits={**ENROLLED, "available": 1})
        r = self._run("submit", self._request_file(tmp_path))
        assert r.exit_code == 0 and len(self._posted(server)) == 1

    @pytest.mark.parametrize(
        "credits",
        [
            {"enabled": False, "exempt": False, "enrolled": None},
            {"enabled": True, "exempt": True, "enrolled": None},
        ],
    )
    def test_submit_says_nothing_when_credits_do_not_apply(
        self, server, tmp_path, credits
    ):
        self._submit_routes(server, credits=credits)
        r = self._run("submit", self._request_file(tmp_path))
        assert r.exit_code == 0 and "Available" not in r.stderr

    def test_submit_goes_ahead_when_credits_cannot_be_read(self, server, tmp_path):
        self._submit_routes(server)
        server.routes[("GET", "/api/credits")] = (503, {"detail": "down"})
        r = self._run("submit", self._request_file(tmp_path))
        assert r.exit_code == 0 and len(self._posted(server)) == 1

    @pytest.mark.parametrize(
        ("status", "body", "expected"),
        [
            (
                401,
                {"detail": "Invalid or expired token"},
                ["Invalid or expired token", "asta auth login"],
            ),
            (
                402,
                {
                    "detail": "Not enough credits: 10 available, 150 needed to start.",
                    "credits": {"available": 10, "required": 150},
                },
                ["150 needed to start", "available: 10, required: 150"],
            ),
            (
                402,
                {
                    "detail": "cost_budget_usd must be at least 150 for this job.",
                    "credits": {"required": 150, "limit": 20},
                },
                ["must be at least 150", "limit: 20, required: 150"],
            ),
            (
                403,
                {"detail": "Biopathways access is required to submit work."},
                ["access is required"],
            ),
            (
                503,
                {
                    "detail": "The credits service is unavailable; try again shortly.",
                    "credits": {},
                },
                ["credits service is unavailable"],
            ),
        ],
    )
    def test_a_refusal_prints_the_server_message_once(
        self, server, tmp_path, status, body, expected
    ):
        self._submit_routes(server, answer=(status, body))
        r = self._run("submit", self._request_file(tmp_path))
        assert r.exit_code != 0
        assert f"API error {status}" in r.output
        for text in expected:
            assert text in r.output
        if status != 401:
            assert "asta auth login" not in r.output
        # A refusal is never retried.
        assert len(self._posted(server)) == 1

    def test_any_command_explains_a_401(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (401, {"detail": "Invalid token"})
        r = self._run("status", "job-1")
        assert r.exit_code != 0 and "asta auth login" in r.output

    def test_edit_shows_the_balance_and_sends_the_budget(self, server):
        self._submit_routes(server)
        r = self._run("edit", "job-1", "merge the APP nodes", "--budget", "20")
        assert r.exit_code == 0
        assert "Available credits: 840" in r.stderr and "Warning" not in r.stderr
        assert "url" not in json.loads(r.stdout)
        sent = json.loads(self._posted(server)[0].data)
        assert sent["config_override"]["cost_budget_usd"] == 20

    def test_edit_warns_without_a_budget(self, server):
        self._submit_routes(server)
        r = self._run("edit", "job-1", "merge the APP nodes")
        assert r.exit_code == 0 and "no cost_budget_usd" in r.stderr
        sent = json.loads(self._posted(server)[0].data)
        assert "cost_budget_usd" not in sent["config_override"]

    def test_edit_stops_without_a_grant(self, server):
        self._submit_routes(server, credits=NOT_ENROLLED)
        r = self._run("edit", "job-1", "merge the APP nodes", "--budget", "20")
        assert r.exit_code != 0 and self._posted(server) == []

    def test_status_carries_the_credits_block(self, server):
        credits = {
            "budget": 250,
            "used": 250,
            "state": "settled",
            "stop_reason": "credits_exhausted",
            "stop_message": "Stopped: out of credits",
        }
        server.routes[("GET", "/api/jobs/job-1")] = (
            200,
            _job("completed", credits=credits),
        )
        assert json.loads(self._run("status", "job-1").stdout)["credits"] == credits
        text = self._run("status", "job-1", "--format", "text").output
        assert "credits 250/250 (Stopped: out of credits)" in text

    def test_status_without_credits(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job())
        assert json.loads(self._run("status", "job-1").stdout)["credits"] is None
        text = self._run("status", "job-1", "--format", "text").output
        assert "credits" not in text


def _hypothesis(hyp_id="h1", **kw):
    return {
        "id": hyp_id,
        "path": f"hypotheses/{hyp_id}.md",
        "name": "Microglial priming",
        "claim": "TREM2 loss primes microglia",
        "kind": "mechanism",
        "status": "candidate — not yet tested",
        "status_word": "candidate",
        "scores": {"novelty": "high — few reports"},
        "score_levels": {"novelty": "high"},
        "stance": "new",
        "missing": [],
        "derived_from": [],
        "children": [],
        "updated_at": "2026-12-08T00:00:00Z",
        **kw,
    }


class TestHypotheses:
    ALIAS = ("GET", "/api/hypogen/graphs/job-1/workspace")

    def _run(self, *args):
        return CliRunner().invoke(pathways, list(args), catch_exceptions=False)

    def _workspace(self, server, status="idle", items=None):
        server.routes[self.ALIAS] = (200, {"graph_id": "g1", "workspace_id": "ws-1"})
        server.routes[("GET", "/api/workspaces/ws-1")] = (
            200,
            {
                "id": "ws-1",
                "status": status,
                "updated_at": "2026-12-08T00:00:00Z",
                "request": {"source": "job-1", "question": "Why?"},
            },
        )
        server.routes[("GET", "/api/workspaces/ws-1/hypotheses")] = (
            200,
            [_hypothesis()] if items is None else items,
        )

    def test_lists_the_callers_own_workspace(self, server):
        self._workspace(server)
        r = self._run("hypotheses", "job-1")
        out = json.loads(r.stdout)
        assert (
            r.exit_code == 0 and out["status"] == "idle" and out["question"] == "Why?"
        )
        assert out["hypotheses"] == [
            {
                "id": "h1",
                "name": "Microglial priming",
                "claim": "TREM2 loss primes microglia",
                "kind": "mechanism",
                "status": "candidate",
                "scores": {"novelty": "high"},
                "derived_from": [],
                "updated_at": "2026-12-08T00:00:00Z",
            }
        ]
        assert out["viewer_url"] == f"{VIEWER}/?job=job-1"

    def test_no_workspace_reads_nothing_else(self, server):
        server.routes[self.ALIAS] = (200, {"graph_id": "g1", "workspace_id": None})
        r = self._run("hypotheses", "job-1", "-o", "unused.md")
        assert r.exit_code == 0 and json.loads(r.stdout)["hypotheses"] == []
        assert "no hypotheses" in r.stderr
        # every request was the lookup by job; no workspace route was called
        assert {q.full_url for q in server.requests} == {
            f"{BASE}/api/hypogen/graphs/job-1/workspace"
        }

    def test_unreadable_job_is_an_error(self, server):
        server.routes[self.ALIAS] = (404, {"detail": "Base 'job-1' not found"})
        r = self._run("hypotheses", "job-1")
        assert r.exit_code == 1 and "not found" in r.output

    def test_running_workspace_is_flagged(self, server):
        self._workspace(server, status="running")
        r = self._run("hypotheses", "job-1")
        assert json.loads(r.stdout)["status"] == "running"
        assert "still running" in r.stderr

    def test_output_writes_the_markdown(self, server, tmp_path):
        self._workspace(server)
        server.routes[("GET", "/api/workspaces/ws-1/export/hypotheses.md")] = (
            200,
            "# Title — hypothesis records\n\nbody é\n".encode(),
        )
        target = tmp_path / "h.md"
        r = self._run("hypotheses", "job-1", "-o", str(target), "--record", "h1")
        out = json.loads(r.stdout)
        assert r.exit_code == 0 and out["file"] == str(target)
        assert out["records_in_file"] == ["h1"]
        assert target.read_text(encoding="utf-8").endswith("body é\n")
        assert server.requests[-1].full_url.endswith("hypotheses.md?records=h1")

    def test_unknown_record_writes_no_file(self, server, tmp_path):
        self._workspace(server)
        server.routes[("GET", "/api/workspaces/ws-1/export/hypotheses.md")] = (
            404,
            {"detail": "No hypothesis record(s) ['nope'] in workspace 'ws-1'"},
        )
        target = tmp_path / "h.md"
        r = self._run("hypotheses", "job-1", "-o", str(target), "--record", "nope")
        assert r.exit_code == 1 and "nope" in r.output and not target.exists()

    def test_record_needs_output(self, server):
        r = self._run("hypotheses", "job-1", "--record", "h1")
        assert r.exit_code == 2 and server.requests == []

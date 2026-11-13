"""Tests for the biopathways client and CLI, mocked at the urllib level."""

import io
import json
import urllib.error

import pytest
from click.testing import CliRunner

from asta.biopathways import client as client_mod
from asta.biopathways.client import (
    BiopathwaysClient,
    BiopathwaysError,
    summarize_result,
)
from asta.biopathways.commands import biopathways

BASE = "https://gateway.example/api/biopathways"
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

    def fake_urlopen(req, timeout=None):
        Server.requests.append(req)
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
    monkeypatch.setenv("ASTA_BIOPATHWAYS_URL", BASE)
    monkeypatch.setenv("ASTA_BIOPATHWAYS_VIEWER_URL", VIEWER)
    monkeypatch.setenv("ASTA_BIOPATHWAYS_TOKEN", "bp-token")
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


def _client() -> BiopathwaysClient:
    return BiopathwaysClient(base_url=BASE, viewer_url=VIEWER)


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
    def test_biopathways_token_wins_over_asta_token(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job())
        _client().get_job("job-1")
        assert server.requests[0].get_header("Authorization") == "Bearer bp-token"

    def test_falls_back_to_asta_token(self, server, monkeypatch):
        monkeypatch.delenv("ASTA_BIOPATHWAYS_TOKEN")
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job())
        _client().get_job("job-1")
        assert server.requests[0].get_header("Authorization") == "Bearer gateway-token"

    def test_token_need_not_be_a_jwt(self, server):
        # The client never decodes the token: an opaque string works.
        server.routes[("GET", "/api/jobs")] = (200, {"jobs": [], "total": 0})
        BiopathwaysClient(base_url=BASE, access_token="opaque").list_jobs()
        assert server.requests[0].get_header("Authorization") == "Bearer opaque"

    def test_sends_client_identification_headers(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job())
        _client().get_job("job-1")
        assert server.requests[0].get_header("X-asta-client") == "cli"

    def test_urls_come_from_config_overrides(self):
        c = BiopathwaysClient()
        assert c.base_url == BASE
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
        with pytest.raises(BiopathwaysError, match="unknown builder"):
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
        return CliRunner().invoke(biopathways, list(args), catch_exceptions=False)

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
        r = CliRunner().invoke(biopathways, ["submit", self._write(tmp_path, req)])
        assert r.exit_code != 0 and "nothing submitted" in r.output
        assert all(
            q.full_url.endswith(("config_schema", "validate_config"))
            for q in server.requests
        )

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
        assert json.loads(r.output)["viewer_url"] == f"{VIEWER}/?job=job-1"

    def test_status_brief(self, server):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job())
        out = json.loads(self._run("status", "job-1").output)
        assert out["status"] == "running" and out["inputs"] == 2
        assert out["progress"]["phase"] == "bfs"

    def test_result_refuses_unfinished_job(self, server, tmp_path):
        server.routes[("GET", "/api/jobs/job-1")] = (200, _job("queued"))
        r = CliRunner().invoke(
            biopathways, ["result", "job-1", "-o", str(tmp_path / "g.json")]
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
        r = CliRunner().invoke(biopathways, ["cancel", "job-1"])
        assert r.exit_code != 0 and "already completed" in r.output
        assert len(server.requests) == 1

    def test_open_prints_link(self):
        assert self._run("open", "job-1").output.strip() == f"{VIEWER}/?job=job-1"

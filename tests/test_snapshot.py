import hashlib
import json

import httpx
import pytest
from typer.testing import CliRunner

from youtrack_parser.cli import app
from youtrack_parser.client import PROJECT_FIELDS, YouTrackApiError, YouTrackClient
from youtrack_parser.config import ExportConfig

HOST = "https://tracker.example.com"
TOKEN = "synthetic-test-value"


@pytest.fixture
def api(monkeypatch):
    pages = {
        "/api/admin/projects": [{"id": "0-1", "shortName": "PRJ"}],
        "/api/issues": [{"id": "2-1", "commentsCount": 2}, {"id": "2-2"}],
        "/api/issues/2-1/comments": [{"id": "3-1"}, {"id": "3-2"}],
        "/api/issues/2-2/comments": [],
        "/api/issues/2-1/attachments": [{"id": "5-1", "url": "https://files.example.org"}],
        "/api/issues/2-2/attachments": [],
        "/api/articles": [{"id": "4-1", "comments": [{"id": "6-1"}]}],
        "/api/articles/4-1/attachments": [{"id": "5-2"}],
    }

    def reply(_transport, request):
        assert request.url.host == "tracker.example.com"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        params = request.url.params
        if request.url.path == "/api/admin/projects" and params["fields"] == PROJECT_FIELDS:
            return httpx.Response(400, text=TOKEN)
        rows = pages[request.url.path]
        if isinstance(rows, httpx.Response):
            return rows
        start = int(params["$skip"])
        # Server caps page size at one regardless of the requested $top.
        return httpx.Response(200, json=rows[start : start + 1])

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reply)
    return pages


def run_export(directory, *options):
    return CliRunner().invoke(
        app,
        ["export", "--output-dir", str(directory), "--no-download-attachments", *options],
        env={"YOUTRACK_BASE_URL": HOST, "YOUTRACK_TOKEN": TOKEN},
    )


def test_fresh_snapshot(api, tmp_path):
    result = run_export(tmp_path, "--fail-fast")
    assert result.exit_code == 0, (result.output, result.exception)
    assert "Field fallbacks: projects" in result.output
    assert TOKEN not in result.output
    manifest = json.loads((tmp_path / "export_manifest.json").read_bytes())
    assert manifest["schema"] == "youtrack-export/1" and manifest["complete"] is True
    assert manifest["issues_with_comments_count"] == 1
    assert manifest["counts"] == {
        "projects": 1,
        "issues": 2,
        "comments": 2,
        "articles": 1,
        "attachments": 2,
    }
    assert manifest["field_fallbacks"] == ["projects"]
    expected = {"projects.jsonl": 1, "issues.jsonl": 2, "knowledge_base_articles.jsonl": 1}
    assert set(manifest["files"]) == set(expected)
    for filename, rows in expected.items():
        data = (tmp_path / filename).read_bytes()
        assert len(data.splitlines()) == rows
        assert manifest["files"][filename] == {
            "rows": rows,
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    assert not (tmp_path / "attachments").exists()
    assert run_export(tmp_path, "--fail-fast").exit_code != 0


@pytest.mark.parametrize(
    ("endpoint", "rows"),
    [
        ("admin/projects", [{"shortName": "PRJ"}]),
        ("issues", [{"id": "2-1"}, {"id": "2-1"}]),
        ("issues/2-1/comments", [{"id": "3-1"}]),
        ("issues/2-1/comments", [{"id": "3-1"}, {"id": "3-1"}]),
        ("issues/2-1/attachments", [{"name": "no ID"}]),
        ("articles", httpx.Response(200, json={})),
        ("articles", httpx.Response(200, content=b"not JSON")),
        ("articles", httpx.Response(401, text=TOKEN)),
        ("articles", httpx.Response(302, headers={"Location": "https://other.example.com"})),
    ],
)
def test_failed_snapshots_have_no_manifest(tmp_path, api, endpoint, rows):
    api["/api/" + endpoint] = rows
    result = run_export(tmp_path, "--fail-fast")
    assert result.exit_code == 1
    assert "YouTrack export failed" in result.output
    assert TOKEN not in result.output
    assert not (tmp_path / "export_manifest.json").exists()


def test_reject_nonempty_directory_before_network(tmp_path):
    marker = tmp_path / "existing"
    marker.write_text("unchanged")
    result = run_export(tmp_path, "--fail-fast")
    assert result.exit_code == 1 and "empty directory" in result.output
    assert marker.read_text() == "unchanged"


@pytest.mark.parametrize(
    "url",
    [
        "https://other.example.com/data",
        "//other.example.com/data",
        "https://tracker.example.com:8443/data",
        "http://tracker.example.com/data",
    ],
)
def test_no_cross_origin_download(tmp_path, monkeypatch, url):
    def no_transport(*args, **kwargs):
        pytest.fail("Unsafe destination reached transport")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_transport)
    config = ExportConfig(HOST, TOKEN, tmp_path)
    assert TOKEN not in repr(config)
    with YouTrackClient(config) as client, pytest.raises(YouTrackApiError, match="origin"):
        client.download_to_path(url, tmp_path / "file")


@pytest.mark.parametrize("url", ["http://tracker.example.com", "https://name@tracker.example.com"])
def test_reject_untrusted_base_url(tmp_path, url):
    with pytest.raises(YouTrackApiError):
        YouTrackClient(ExportConfig(url, TOKEN, tmp_path))


def test_no_token_in_incremental_debug_logs(api, tmp_path):
    api["/api/admin/projects"] = httpx.Response(403, text=TOKEN, headers={"X-Test": TOKEN})
    result = run_export(tmp_path, "--log-level", "DEBUG")
    assert result.exit_code == 1 and "403" in result.output
    assert TOKEN not in result.output
    logs = list((tmp_path / "logs").iterdir())
    assert logs and all(TOKEN not in log.read_text() for log in logs)

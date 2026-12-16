import json
from pathlib import Path

import httpx
import pytest

from youtrack_parser.client import YouTrackApiError
from youtrack_parser.exporter import YouTrackExporter
from youtrack_parser.snapshot import ProjectSnapshot, configure


def settings(tmp_path: Path, one: bool):
    cfg = tmp_path / "secrets" / ".env"
    cfg.parent.mkdir()
    cfg.touch(mode=0o600)
    cfg.write_text(
        "YOUTRACK_BASE_URL=https://tracker.example.invalid\nYOUTRACK_TOKEN=perm-synthetic\n"
        + ("YOUTRACK_PROJECT=DEV\n" if one else "")
    )
    return configure(cfg, tmp_path / "raw", one)


@pytest.mark.parametrize("one", [True, False])
@pytest.mark.parametrize("failure", [None, "foreign", "missing", "duplicate"])
def test_scoped_snapshot(tmp_path, monkeypatch, one, failure):
    config, code = settings(tmp_path, one)
    project = {"id": "0-1", "shortName": "DEV", "name": "Example"}
    other = {"id": "0-2", "shortName": "OPS", "name": "Other"}
    comments = [
        {"id": "4-1", "deleted": False},
        {"id": "4-2", "deleted": True, "text": "deleted-text"},
    ]
    if failure == "duplicate":
        comments.append(comments[0])
    issue = {
        "id": "2-1",
        "project": project,
        "idReadable": "DEV-1",
        "commentsCount": 3 if failure == "missing" else 1,
        "comments": comments,
        "attachments": [{"id": "6-1"}],
    }
    article = {
        "id": "3-1",
        "project": other if failure == "foreign" else project,
        "attachments": [],
    }
    paths = {
        "/api/admin/projects/0-1/issues": [issue],
        "/api/admin/projects/0-1/articles": [article],
    }
    if not one:
        paths.update(
            {
                "/api/admin/projects": [project, other],
                "/api/admin/projects/0-2/issues": [],
                "/api/admin/projects/0-2/articles": [],
            }
        )

    def respond(self, request):
        path = request.url.path
        assert request.method == "GET"
        if one and path == "/api/admin/projects/DEV":
            return httpx.Response(200, json=project)
        assert path in paths
        params = request.url.params
        if path.endswith("/issues"):
            assert "comments(" in params["fields"] and "attachments(" in params["fields"]
        return httpx.Response(200, json=paths[path][int(params["$skip"]) :])

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    with ProjectSnapshot(config, code) as client:
        exporter = YouTrackExporter(client, config)
        marker = config.output_dir / "export_manifest.json"
        if failure:
            with pytest.raises(YouTrackApiError):
                exporter.export()
            assert not marker.exists()
            return
        stats = exporter.export()
    assert stats["projects"] == (1 if one else 2)
    assert stats["comments"] == stats["articles"] == stats["attachments"] == 1
    assert json.loads(marker.read_text())["deleted_comments_excluded"] == 1
    assert "deleted-text" not in (config.output_dir / "issues.jsonl").read_text()


@pytest.mark.parametrize("one", [True, False])
@pytest.mark.parametrize("mode", [0o600, 0o604, 0o640, 0o644])
def test_editor_permissions_are_tightened_before_config_use(tmp_path, one, mode):
    expected, code = settings(tmp_path, one)
    env = tmp_path / "secrets" / ".env"
    original = env.read_bytes()
    env.chmod(mode)
    config, actual = configure(env, tmp_path / "raw", one)
    assert (config.token, actual) == (expected.token, code)
    assert env.stat().st_mode & 0o777 == 0o600
    assert env.read_bytes() == original


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "other_file", "writable"])
def test_unsafe_config_is_not_modified(tmp_path, kind):
    folder = tmp_path / "secrets"
    folder.mkdir(mode=0o700)
    target = folder / ("other" if kind != "writable" else ".env")
    target.write_text("example")
    target.chmod(0o666 if kind == "writable" else 0o644)
    cfg = folder / ".env"
    if kind == "symlink":
        cfg.symlink_to(target)
    elif kind == "hardlink":
        cfg.hardlink_to(target)
    else:
        cfg = target
    before = target.stat().st_mode
    with pytest.raises(YouTrackApiError, match="Private config required"):
        configure(cfg, tmp_path / "raw", True)
    assert target.stat().st_mode == before


def test_reject_cross_mode_config(tmp_path):
    settings(tmp_path, True)
    with pytest.raises(YouTrackApiError):
        configure(tmp_path / "secrets" / ".env", tmp_path / "raw", False)

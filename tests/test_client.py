from pathlib import Path

import pytest

from youtrack_parser.client import (
    ARTICLE_FIELDS_CANDIDATES,
    COMMENT_FIELDS,
    COMMENT_FIELDS_CANDIDATES,
    ISSUE_FIELDS,
    ISSUE_FIELDS_CANDIDATES,
    PROJECT_FIELDS,
    PROJECT_FIELDS_CANDIDATES,
    UnsupportedFields,
    YouTrackClient,
)
from youtrack_parser.config import ExportConfig


def _make_config(tmp_path: Path) -> ExportConfig:
    return ExportConfig(
        base_url="https://tracker.example.com",
        token="perm:test",
        output_dir=tmp_path,
    )


def test_project_projections_omit_incompatible_counter() -> None:
    # Some YouTrack versions return HTTP 500 even for id,shortName,startingNumber.
    for fields in PROJECT_FIELDS_CANDIDATES:
        assert "startingNumber" not in fields
        assert {"id", "shortName"} <= set(fields.split(","))
    assert "numberInProject" in ISSUE_FIELDS


def test_iter_projects_requests_expanded_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = YouTrackClient(_make_config(tmp_path))
    calls: list[tuple[str, str, dict[str, object] | None]] = []

    def fake_request_json(
        method: str,
        path: str,
        *,
        params: dict[str, object] | None = None,
        retry: bool = True,
    ) -> list[dict[str, object]]:
        calls.append((method, path, params))
        return []

    monkeypatch.setattr(client, "_request_json", fake_request_json)

    with client:
        assert list(client.iter_projects()) == []

    assert calls == [
        (
            "GET",
            "/admin/projects",
            {"fields": PROJECT_FIELDS_CANDIDATES[0], "$top": 1, "$skip": 0},
        ),
        (
            "GET",
            "/admin/projects",
            {"fields": PROJECT_FIELDS_CANDIDATES[0], "$top": 100, "$skip": 0},
        ),
    ]
    assert PROJECT_FIELDS == PROJECT_FIELDS_CANDIDATES[0]
    assert "createdBy(" in PROJECT_FIELDS
    assert "leader(" in PROJECT_FIELDS
    assert "team(" in PROJECT_FIELDS
    assert "customFields(" in PROJECT_FIELDS


def test_iter_issues_requests_expanded_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = YouTrackClient(_make_config(tmp_path))
    calls: list[tuple[str, str, dict[str, object] | None]] = []

    def fake_request_json(
        method: str,
        path: str,
        *,
        params: dict[str, object] | None = None,
        retry: bool = True,
    ) -> list[dict[str, object]]:
        calls.append((method, path, params))
        return []

    monkeypatch.setattr(client, "_request_json", fake_request_json)

    with client:
        assert list(client.iter_issues("PRJ")) == []

    assert calls == [
        (
            "GET",
            "/issues",
            {
                "fields": ISSUE_FIELDS_CANDIDATES[0],
                "$top": 1,
                "$skip": 0,
                "query": "project: {PRJ}",
            },
        ),
        (
            "GET",
            "/issues",
            {
                "fields": ISSUE_FIELDS_CANDIDATES[0],
                "$top": 100,
                "$skip": 0,
                "query": "project: {PRJ}",
            },
        ),
    ]
    assert ISSUE_FIELDS == ISSUE_FIELDS_CANDIDATES[0]
    assert "reporter(" in ISSUE_FIELDS
    assert "updater(" in ISSUE_FIELDS
    assert "customFields(" in ISSUE_FIELDS
    assert "links(" in ISSUE_FIELDS
    assert "watchers(" in ISSUE_FIELDS
    assert "voters(" in ISSUE_FIELDS


def test_iter_issue_comments_requests_expanded_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = YouTrackClient(_make_config(tmp_path))
    calls: list[tuple[str, str, dict[str, object] | None]] = []

    def fake_request_json(
        method: str,
        path: str,
        *,
        params: dict[str, object] | None = None,
        retry: bool = True,
    ) -> list[dict[str, object]]:
        calls.append((method, path, params))
        return []

    monkeypatch.setattr(client, "_request_json", fake_request_json)

    with client:
        assert list(client.iter_issue_comments("2-1")) == []

    assert calls == [
        (
            "GET",
            "/issues/2-1/comments",
            {"fields": COMMENT_FIELDS_CANDIDATES[0], "$top": 1, "$skip": 0},
        ),
        (
            "GET",
            "/issues/2-1/comments",
            {"fields": COMMENT_FIELDS_CANDIDATES[0], "$top": 100, "$skip": 0},
        ),
    ]
    assert COMMENT_FIELDS == COMMENT_FIELDS_CANDIDATES[0]
    assert "attachments(" in COMMENT_FIELDS
    assert "visibility(" in COMMENT_FIELDS
    assert "reactions(" in COMMENT_FIELDS
    assert "author(" in COMMENT_FIELDS


def test_iter_articles_falls_back_to_legacy_description_fields(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = YouTrackClient(_make_config(tmp_path))
    calls: list[tuple[str, str, dict[str, object] | None]] = []

    def fake_request_json(
        method: str,
        path: str,
        *,
        params: dict[str, object] | None = None,
        retry: bool = True,
    ) -> list[dict[str, object]]:
        calls.append((method, path, params))
        if params and params.get("fields") == ARTICLE_FIELDS_CANDIDATES[0]:
            raise UnsupportedFields("rich article fields are not supported")
        return []

    monkeypatch.setattr(client, "_request_json", fake_request_json)

    with client:
        assert list(client.iter_articles()) == []

    assert calls == [
        (
            "GET",
            "/articles",
            {"fields": ARTICLE_FIELDS_CANDIDATES[0], "$top": 1, "$skip": 0},
        ),
        (
            "GET",
            "/articles",
            {"fields": ARTICLE_FIELDS_CANDIDATES[1], "$top": 1, "$skip": 0},
        ),
        (
            "GET",
            "/articles",
            {"fields": ARTICLE_FIELDS_CANDIDATES[1], "$top": 100, "$skip": 0},
        ),
    ]
    assert "reporter(" in ARTICLE_FIELDS_CANDIDATES[0]
    assert "updatedBy(" in ARTICLE_FIELDS_CANDIDATES[0]
    assert "comments(" in ARTICLE_FIELDS_CANDIDATES[0]
    assert "tags(" in ARTICLE_FIELDS_CANDIDATES[0]

from pathlib import Path

from youtrack_parser.config import ExportConfig
from youtrack_parser.exporter import YouTrackExporter


class FakeClient:
    def __init__(self) -> None:
        self.issue_comment_calls = 0
        self.issue_attachment_calls = 0
        self.article_attachment_calls = 0

    def iter_projects(self):
        yield {
            "id": "0-1",
            "shortName": "PRJ",
            "name": "Project",
            "description": "Description",
            "archived": False,
        }

    def iter_issues(self, project_short_name: str):
        assert project_short_name == "PRJ"
        yield {
            "id": "2-1",
            "idReadable": "PRJ-1",
            "summary": "Issue title",
            "description": "Issue body",
        }

    def iter_issue_comments(self, issue_id: str):
        self.issue_comment_calls += 1
        assert issue_id == "2-1"
        yield {"id": "3-1", "text": "Comment"}

    def iter_issue_attachments(self, issue_id: str):
        self.issue_attachment_calls += 1
        assert issue_id == "2-1"
        yield from ()

    def iter_articles(self):
        yield {
            "id": "4-1",
            "idReadable": "KB-1",
            "summary": "Knowledge article",
            "content": "Content",
        }

    def iter_article_attachments(self, article_id: str):
        self.article_attachment_calls += 1
        assert article_id == "4-1"
        yield from ()

    def download_to_path(self, download_url: str, destination: Path):
        raise AssertionError("download_to_path should not be called in this test")


def _line_count(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("r", encoding="utf-8") as handle:
        return sum(1 for _ in handle)


def test_exporter_skips_existing_projects_issues_and_articles(tmp_path: Path) -> None:
    config = ExportConfig(
        base_url="https://tracker.example.com",
        token="perm:test",
        output_dir=tmp_path,
        download_attachments=False,
    )

    first_client = FakeClient()
    first_exporter = YouTrackExporter(first_client, config)
    first_stats = first_exporter.export()

    assert first_stats["projects"] == 1
    assert first_stats["projects_skipped"] == 0
    assert first_stats["issues"] == 1
    assert first_stats["issues_skipped"] == 0
    assert first_stats["articles"] == 1
    assert first_stats["articles_skipped"] == 0
    assert first_client.issue_comment_calls == 1
    assert first_client.issue_attachment_calls == 1
    assert first_client.article_attachment_calls == 1

    second_client = FakeClient()
    second_exporter = YouTrackExporter(second_client, config)
    second_stats = second_exporter.export()

    assert second_stats["projects"] == 0
    assert second_stats["projects_skipped"] == 1
    assert second_stats["issues"] == 0
    assert second_stats["issues_skipped"] == 1
    assert second_stats["articles"] == 0
    assert second_stats["articles_skipped"] == 1
    assert second_client.issue_comment_calls == 0
    assert second_client.issue_attachment_calls == 0
    assert second_client.article_attachment_calls == 0

    assert _line_count(tmp_path / "projects.jsonl") == 1
    assert _line_count(tmp_path / "issues.jsonl") == 1
    assert _line_count(tmp_path / "knowledge_base_articles.jsonl") == 1

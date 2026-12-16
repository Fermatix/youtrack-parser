import csv
import json
from datetime import UTC, datetime
from pathlib import Path

from youtrack_parser.metadata_builder import MetadataPeriod, ProjectMetadataBuilder


def _write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False))
            handle.write("\n")


def _utc_ms(value: str) -> int:
    return int(datetime.fromisoformat(value).astimezone(UTC).timestamp() * 1000)


def test_build_metadata_with_deduplication(tmp_path: Path) -> None:
    projects_path = tmp_path / "projects.jsonl"
    issues_path = tmp_path / "issues.jsonl"
    articles_path = tmp_path / "knowledge_base_articles.jsonl"
    output_path = tmp_path / "project_metadata.jsonl"
    output_csv_path = tmp_path / "project_metadata.csv"

    _write_jsonl(
        projects_path,
        [
            {
                "entity": "project",
                "exported_at": "2026-02-17T00:00:00+00:00",
                "payload": {
                    "id": "0-1",
                    "shortName": "PRJ",
                    "name": "Project",
                    "description": "Project description",
                    "archived": False,
                },
            }
        ],
    )

    _write_jsonl(
        issues_path,
        [
            {
                "entity": "issue",
                "exported_at": "2026-02-17T00:00:00+00:00",
                "payload": {
                    "issue": {
                        "id": "2-1",
                        "idReadable": "PRJ-1",
                        "summary": "Issue 1",
                        "description": "Body",
                        "created": 1700000000000,
                        "updated": 1700100000000,
                        "resolved": 1700200000000,
                        "project": {"id": "0-1", "shortName": "PRJ", "name": "Project"},
                    },
                    "comments": [
                        {"id": "c-1", "author": {"login": "u1"}},
                        {"id": "c-2", "author": {"login": "u2"}},
                    ],
                    "attachments": [
                        {"id": "a-1", "size": 100, "author": {"login": "u3"}},
                        {"id": "a-2", "size": 50, "author": {"login": "u1"}},
                    ],
                },
            },
            {
                "entity": "issue",
                "exported_at": "2026-02-17T00:01:00+00:00",
                "payload": {
                    "issue": {
                        "id": "2-1",
                        "idReadable": "PRJ-1",
                        "summary": "Issue 1 duplicate",
                        "description": "Body",
                        "created": 1700000000000,
                        "updated": 1700100000000,
                        "resolved": 1700200000000,
                        "project": {"id": "0-1", "shortName": "PRJ", "name": "Project"},
                    },
                    "comments": [],
                    "attachments": [],
                },
            },
            {
                "entity": "issue",
                "exported_at": "2026-02-17T00:02:00+00:00",
                "payload": {
                    "issue": {
                        "id": "2-2",
                        "idReadable": "PRJ-2",
                        "summary": "Issue 2",
                        "description": "",
                        "created": 1700300000000,
                        "updated": 1700400000000,
                        "resolved": None,
                        "project": {"id": "0-1", "shortName": "PRJ", "name": "Project"},
                    },
                    "comments": [],
                    "attachments": [],
                },
            },
        ],
    )

    _write_jsonl(
        articles_path,
        [
            {
                "entity": "article",
                "exported_at": "2026-02-17T00:00:00+00:00",
                "payload": {
                    "article": {
                        "id": "4-1",
                        "idReadable": "KB-1",
                        "summary": "KB",
                        "content": "hello",
                        "created": 1700500000000,
                        "updated": 1700600000000,
                        "project": {"id": "0-1", "shortName": "PRJ", "name": "Project"},
                    },
                    "attachments": [{"id": "k-1", "size": 30, "author": {"login": "u4"}}],
                },
            },
            {
                "entity": "article",
                "exported_at": "2026-02-17T00:01:00+00:00",
                "payload": {
                    "article": {
                        "id": "4-1",
                        "idReadable": "KB-1",
                        "summary": "KB duplicate",
                        "content": "hello",
                        "created": 1700500000000,
                        "updated": 1700600000000,
                        "project": {"id": "0-1", "shortName": "PRJ", "name": "Project"},
                    },
                    "attachments": [],
                },
            },
        ],
    )

    builder = ProjectMetadataBuilder(input_dir=tmp_path, now_ms=1700700000000)
    stats = builder.build(output_file=output_path, output_csv_file=output_csv_path)

    assert stats["projects_metadata_total"] == 1
    assert stats["issues_processed"] == 2
    assert stats["issues_skipped_duplicate"] == 1
    assert stats["articles_processed"] == 1
    assert stats["articles_skipped_duplicate"] == 1
    assert stats["output_records"] == 1
    assert stats["output_csv_records"] == 1

    with output_path.open("r", encoding="utf-8") as handle:
        records = [json.loads(line) for line in handle if line.strip()]

    assert len(records) == 1
    payload = records[0]["payload"]
    issues = payload["issues"]
    kb = payload["knowledge_base"]

    assert payload["project_id"] == "0-1"
    assert payload["project_short_name"] == "PRJ"
    assert payload["period_type"] == "all"
    assert payload["period_key"] == "all"
    assert payload["period_start"] == "2023-11-14T22:13:20+00:00"
    assert payload["period_end"] == "2023-11-21T20:53:20+00:00"
    assert payload["project_users_total"] == 4
    assert issues["total"] == 2
    assert issues["open"] == 1
    assert issues["resolved"] == 1
    assert issues["without_description"] == 1
    assert issues["without_comments"] == 1
    assert issues["with_attachments"] == 1
    assert issues["attachments_total"] == 2
    assert issues["attachments_total_size_bytes"] == 150
    assert issues["comments_total"] == 2
    assert issues["comments_avg_per_issue"] == 1.0
    assert issues["users_total_unique"] == 3
    assert issues["users_avg_per_issue"] == 1.5
    assert issues["resolution_rate"] == 0.5
    assert issues["created_per_month"] == {"2023-11": 2}
    assert issues["resolved_per_month"] == {"2023-11": 1}

    assert kb["articles_total"] == 1
    assert kb["articles_with_attachments"] == 1
    assert kb["articles_without_attachments"] == 0
    assert kb["attachments_total"] == 1
    assert kb["attachments_total_size_bytes"] == 30
    assert kb["article_content_length_avg"] == 5.0
    assert kb["article_content_length_p50"] == 5.0

    with output_csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 1
    row = rows[0]
    assert row["project_id"] == "0-1"
    assert row["project_short_name"] == "PRJ"
    assert row["period_type"] == "all"
    assert row["period_key"] == "all"
    assert row["project_users_total"] == "4"
    assert row["issues_total"] == "2"
    assert row["issues_open"] == "1"
    assert row["issues_resolved"] == "1"
    assert row["issues_users_total_unique"] == "3"
    assert row["issues_users_avg_per_issue"] == "1.5"
    assert row["kb_articles_total"] == "1"
    assert json.loads(row["issues_created_per_month"]) == {"2023-11": 2}


def test_build_metadata_for_multiple_periods(tmp_path: Path) -> None:
    projects_path = tmp_path / "projects.jsonl"
    issues_path = tmp_path / "issues.jsonl"
    articles_path = tmp_path / "knowledge_base_articles.jsonl"
    output_path = tmp_path / "project_metadata.jsonl"
    output_csv_path = tmp_path / "project_metadata.csv"

    _write_jsonl(
        projects_path,
        [
            {
                "entity": "project",
                "exported_at": "2026-02-17T00:00:00+00:00",
                "payload": {
                    "id": "0-1",
                    "shortName": "PRJ",
                    "name": "Project",
                    "description": "Project description",
                    "archived": False,
                },
            }
        ],
    )

    _write_jsonl(
        issues_path,
        [
            {
                "entity": "issue",
                "exported_at": "2026-02-17T00:00:00+00:00",
                "payload": {
                    "issue": {
                        "id": "2-1",
                        "idReadable": "PRJ-1",
                        "summary": "Issue January",
                        "description": "Body",
                        "created": _utc_ms("2025-01-31T10:00:00+00:00"),
                        "updated": _utc_ms("2025-02-01T12:00:00+00:00"),
                        "resolved": _utc_ms("2025-02-02T14:00:00+00:00"),
                        "project": {"id": "0-1", "shortName": "PRJ", "name": "Project"},
                    },
                    "comments": [],
                    "attachments": [],
                },
            },
            {
                "entity": "issue",
                "exported_at": "2026-02-17T00:01:00+00:00",
                "payload": {
                    "issue": {
                        "id": "2-2",
                        "idReadable": "PRJ-2",
                        "summary": "Issue February",
                        "description": "Body",
                        "created": _utc_ms("2025-02-05T08:00:00+00:00"),
                        "updated": _utc_ms("2025-02-05T16:00:00+00:00"),
                        "resolved": None,
                        "project": {"id": "0-1", "shortName": "PRJ", "name": "Project"},
                    },
                    "comments": [],
                    "attachments": [],
                },
            },
        ],
    )

    _write_jsonl(
        articles_path,
        [
            {
                "entity": "article",
                "exported_at": "2026-02-17T00:02:00+00:00",
                "payload": {
                    "article": {
                        "id": "4-1",
                        "idReadable": "KB-1",
                        "summary": "Article February",
                        "content": "knowledge",
                        "created": _utc_ms("2025-02-06T09:00:00+00:00"),
                        "updated": _utc_ms("2025-02-06T11:00:00+00:00"),
                        "project": {"id": "0-1", "shortName": "PRJ", "name": "Project"},
                    },
                    "attachments": [],
                },
            }
        ],
    )

    builder = ProjectMetadataBuilder(
        input_dir=tmp_path,
        periods=[
            MetadataPeriod.ALL,
            MetadataPeriod.MONTH,
            MetadataPeriod.WEEK,
            MetadataPeriod.DAY,
        ],
        now_ms=_utc_ms("2025-02-10T00:00:00+00:00"),
    )
    stats = builder.build(output_file=output_path, output_csv_file=output_csv_path)

    assert stats["projects_metadata_total"] == 1
    assert stats["issues_processed"] == 2
    assert stats["issues_skipped_duplicate"] == 0
    assert stats["articles_processed"] == 1
    assert stats["articles_skipped_duplicate"] == 0
    assert stats["output_records"] == 8
    assert stats["output_csv_records"] == 8

    with output_path.open("r", encoding="utf-8") as handle:
        records = [json.loads(line) for line in handle if line.strip()]

    payloads = {
        (item["payload"]["period_type"], item["payload"]["period_key"]): item["payload"]
        for item in records
    }

    assert ("all", "all") in payloads
    assert ("month", "2025-01") in payloads
    assert ("month", "2025-02") in payloads
    assert ("week", "2025-W05") in payloads
    assert ("week", "2025-W06") in payloads
    assert ("day", "2025-01-31") in payloads
    assert ("day", "2025-02-05") in payloads
    assert ("day", "2025-02-06") in payloads

    assert payloads[("all", "all")]["issues"]["total"] == 2
    assert payloads[("all", "all")]["knowledge_base"]["articles_total"] == 1

    january = payloads[("month", "2025-01")]
    assert january["period_start"] == "2025-01-01T00:00:00+00:00"
    assert january["period_end"] == "2025-01-31T23:59:59.999000+00:00"
    assert january["issues"]["total"] == 1
    assert january["knowledge_base"]["articles_total"] == 0

    february = payloads[("month", "2025-02")]
    assert february["issues"]["total"] == 1
    assert february["knowledge_base"]["articles_total"] == 1

    week_five = payloads[("week", "2025-W05")]
    assert week_five["period_start"] == "2025-01-27T00:00:00+00:00"
    assert week_five["period_end"] == "2025-02-02T23:59:59.999000+00:00"
    assert week_five["issues"]["total"] == 1
    assert week_five["knowledge_base"]["articles_total"] == 0

    week_six = payloads[("week", "2025-W06")]
    assert week_six["issues"]["total"] == 1
    assert week_six["knowledge_base"]["articles_total"] == 1

    day_article = payloads[("day", "2025-02-06")]
    assert day_article["issues"]["total"] == 0
    assert day_article["knowledge_base"]["articles_total"] == 1

    with output_csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 8
    row_keys = {(row["period_type"], row["period_key"]) for row in rows}
    assert row_keys == {
        ("all", "all"),
        ("month", "2025-01"),
        ("month", "2025-02"),
        ("week", "2025-W05"),
        ("week", "2025-W06"),
        ("day", "2025-01-31"),
        ("day", "2025-02-05"),
        ("day", "2025-02-06"),
    }

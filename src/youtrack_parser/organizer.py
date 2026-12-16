"""Groups exported JSONL data into year/month/week folder hierarchy."""

import json
import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)


def _ms_to_datetime(timestamp_ms: int) -> datetime:
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC)


def _get_timestamp_ms(record: dict[str, Any], entity_type: str) -> int | None:
    payload = record.get("payload", {})
    entity = payload.get(entity_type, {})
    for field in ("created", "updated", "resolved"):
        value = entity.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    return None


def _week_folder(dt: datetime) -> tuple[str, str, str]:
    """Return (year_str, month_str, week_str) for the given datetime."""
    year = dt.strftime("%Y")
    month = dt.strftime("%Y-%m")
    iso_year, iso_week, _ = dt.isocalendar()
    week = f"{iso_year}-W{iso_week:02d}"
    return year, month, week


def _iter_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if not path.exists():
        return records
    with path.open("r", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            raw = line.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                LOGGER.warning("Skipping invalid JSON line %s in %s", line_no, path)
                continue
            if isinstance(obj, dict):
                records.append(obj)
    return records


def _copy_attachments(
    attachments: list[dict[str, Any]],
    src_root: Path,
    dst_root: Path,
) -> None:
    """Copy attachment files referenced in attachment dicts from src_root to dst_root."""
    for att in attachments:
        download = att.get("download")
        if not isinstance(download, dict):
            continue
        rel_path = download.get("relative_path")
        if not rel_path:
            continue
        src = src_root / rel_path
        dst = dst_root / rel_path
        if not (
            src.resolve().is_relative_to(src_root.resolve() / "attachments")
            and dst.resolve().is_relative_to(dst_root.resolve() / "attachments")
        ):
            raise ValueError("Invalid attachment path")
        if not src.exists():
            LOGGER.warning("Attachment file not found, skipping: %s", src)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def organize(
    input_dir: Path,
    output_dir: Path,
) -> dict[str, int]:
    """
    Read issues.jsonl and knowledge_base_articles.jsonl from input_dir,
    group records by ISO year / YYYY-MM month / YYYY-WNN week,
    write per-week issues.jsonl and articles.jsonl under output_dir,
    and copy referenced attachment files into each week folder.

    Returns stats dict with counts.
    """
    stats = {
        "issues_written": 0,
        "issues_skipped": 0,
        "articles_written": 0,
        "articles_skipped": 0,
        "weeks_created": 0,
        "attachments_copied": 0,
    }

    issues_path = input_dir / "issues.jsonl"
    articles_path = input_dir / "knowledge_base_articles.jsonl"

    # bucket: (year, month, week) -> {"issues": [...], "articles": [...]}
    buckets: dict[tuple[str, str, str], dict[str, list[dict[str, Any]]]] = {}

    for record in _iter_jsonl(issues_path):
        ts = _get_timestamp_ms(record, "issue")
        if ts is None:
            LOGGER.warning(
                "Issue without timestamp skipped: %s",
                record.get("payload", {}).get("issue", {}).get("id"),
            )
            stats["issues_skipped"] += 1
            continue
        key = _week_folder(_ms_to_datetime(ts))
        buckets.setdefault(key, {"issues": [], "articles": []})["issues"].append(record)
        stats["issues_written"] += 1

    for record in _iter_jsonl(articles_path):
        ts = _get_timestamp_ms(record, "article")
        if ts is None:
            LOGGER.warning(
                "Article without timestamp skipped: %s",
                record.get("payload", {}).get("article", {}).get("id"),
            )
            stats["articles_skipped"] += 1
            continue
        key = _week_folder(_ms_to_datetime(ts))
        buckets.setdefault(key, {"issues": [], "articles": []})["articles"].append(record)
        stats["articles_written"] += 1

    for (year, month, week), data in sorted(buckets.items()):
        week_dir = output_dir / year / month / week
        week_dir.mkdir(parents=True, exist_ok=True)
        stats["weeks_created"] += 1

        if data["issues"]:
            week_issues_path = week_dir / "issues.jsonl"
            with week_issues_path.open("w", encoding="utf-8") as fh:
                for rec in data["issues"]:
                    fh.write(json.dumps(rec, ensure_ascii=False))
                    fh.write("\n")

            for rec in data["issues"]:
                attachments = rec.get("payload", {}).get("attachments", [])
                _copy_attachments(attachments, input_dir, week_dir)
                stats["attachments_copied"] += sum(
                    1
                    for a in attachments
                    if isinstance(a.get("download"), dict) and a["download"].get("relative_path")
                )

        if data["articles"]:
            week_articles_path = week_dir / "articles.jsonl"
            with week_articles_path.open("w", encoding="utf-8") as fh:
                for rec in data["articles"]:
                    fh.write(json.dumps(rec, ensure_ascii=False))
                    fh.write("\n")

            for rec in data["articles"]:
                attachments = rec.get("payload", {}).get("attachments", [])
                _copy_attachments(attachments, input_dir, week_dir)
                stats["attachments_copied"] += sum(
                    1
                    for a in attachments
                    if isinstance(a.get("download"), dict) and a["download"].get("relative_path")
                )

    return stats

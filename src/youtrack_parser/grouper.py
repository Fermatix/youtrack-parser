"""Groups exported JSONL data into per-project folder hierarchy."""

import json
import logging
import shutil
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)


def _get_project_id(record: dict[str, Any], entity_type: str) -> str | None:
    """Return project shortName (e.g. 'DEMO') or id for a record."""
    payload = record.get("payload", {})
    entity = payload.get(entity_type, {})
    project = entity.get("project")
    if not isinstance(project, dict):
        return None
    return project.get("shortName") or project.get("id") or None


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
) -> int:
    copied = 0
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
        copied += 1
    return copied


def group_by_project(
    input_dir: Path,
    output_dir: Path,
) -> dict[str, int]:
    """
    Read issues.jsonl and knowledge_base_articles.jsonl from input_dir,
    group records by project id (shortName),
    write per-project issues.jsonl and articles.jsonl under output_dir/<project_id>/,
    and copy referenced attachment files into each project folder.

    Returns stats dict with counts.
    """
    stats = {
        "projects_created": 0,
        "issues_written": 0,
        "issues_skipped": 0,
        "articles_written": 0,
        "articles_skipped": 0,
        "attachments_copied": 0,
    }

    issues_path = input_dir / "issues.jsonl"
    articles_path = input_dir / "knowledge_base_articles.jsonl"

    # bucket: project_id -> {"issues": [...], "articles": [...]}
    buckets: dict[str, dict[str, list[dict[str, Any]]]] = {}

    for record in _iter_jsonl(issues_path):
        project_id = _get_project_id(record, "issue")
        if project_id is None:
            LOGGER.warning(
                "Issue without project id skipped: %s",
                record.get("payload", {}).get("issue", {}).get("id"),
            )
            stats["issues_skipped"] += 1
            continue
        buckets.setdefault(project_id, {"issues": [], "articles": []})["issues"].append(record)
        stats["issues_written"] += 1

    for record in _iter_jsonl(articles_path):
        project_id = _get_project_id(record, "article")
        if project_id is None:
            LOGGER.warning(
                "Article without project id skipped: %s",
                record.get("payload", {}).get("article", {}).get("id"),
            )
            stats["articles_skipped"] += 1
            continue
        buckets.setdefault(project_id, {"issues": [], "articles": []})["articles"].append(record)
        stats["articles_written"] += 1

    for project_id, data in sorted(buckets.items()):
        if Path(project_id).name != project_id or project_id == "..":
            raise ValueError("Invalid project folder name")
        project_dir = output_dir / project_id
        if project_dir.is_symlink():
            raise ValueError("Refusing a symlinked project folder")
        project_dir.mkdir(parents=True, exist_ok=True)
        stats["projects_created"] += 1

        if data["issues"]:
            with (project_dir / "issues.jsonl").open("w", encoding="utf-8") as fh:
                for rec in data["issues"]:
                    fh.write(json.dumps(rec, ensure_ascii=False))
                    fh.write("\n")
            for rec in data["issues"]:
                attachments = rec.get("payload", {}).get("attachments", [])
                stats["attachments_copied"] += _copy_attachments(
                    attachments, input_dir, project_dir
                )

        if data["articles"]:
            with (project_dir / "knowledge_base_articles.jsonl").open("w", encoding="utf-8") as fh:
                for rec in data["articles"]:
                    fh.write(json.dumps(rec, ensure_ascii=False))
                    fh.write("\n")
            for rec in data["articles"]:
                attachments = rec.get("payload", {}).get("attachments", [])
                stats["attachments_copied"] += _copy_attachments(
                    attachments, input_dir, project_dir
                )

    return stats

"""Completion marker for a fresh, metadata-only export."""

import hashlib
import json
from pathlib import Path

from youtrack_parser.client import YouTrackApiError

MANIFEST_NAME = "export_manifest.json"
RAW_FILES = {
    "projects": "projects.jsonl",
    "issues": "issues.jsonl",
    "articles": "knowledge_base_articles.jsonl",
}


def write_manifest(directory: Path, stats: dict[str, int], field_fallbacks: set[str]) -> None:
    files = {}
    for kind, filename in RAW_FILES.items():
        digest = hashlib.sha256()
        rows = 0
        with (directory / filename).open("rb") as source:
            for line in source:
                rows += 1
                digest.update(line)
        if rows != stats[kind] or stats[f"{kind}_skipped"]:
            raise YouTrackApiError(f"Snapshot row count mismatch: {kind}")
        files[filename] = {"rows": rows, "sha256": digest.hexdigest()}

    data = {
        "schema": "youtrack-export/1",
        "complete": True,
        "counts": {key: stats[key] for key in (*RAW_FILES, "comments", "attachments")},
        "files": files,
        "field_fallbacks": sorted(field_fallbacks),
        "deleted_comments_excluded": stats.get("deleted_comments_excluded", 0),
        "issues_with_comments_count": stats["issues_with_comments_count"],
    }
    # Readers must never see a partially written completion marker.
    temporary = directory / f".{MANIFEST_NAME}.partial"
    with temporary.open("x", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")
    temporary.rename(directory / MANIFEST_NAME)

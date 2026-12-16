import json
import logging
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from youtrack_parser.client import YouTrackApiError, YouTrackClient
from youtrack_parser.config import ExportConfig
from youtrack_parser.jsonl import JsonlWriter
from youtrack_parser.manifest import MANIFEST_NAME, RAW_FILES, write_manifest
from youtrack_parser.utils import safe_filename, utc_now_iso

LOGGER = logging.getLogger(__name__)


class YouTrackExporter:
    def __init__(
        self,
        client: YouTrackClient,
        config: ExportConfig,
        progress_callback: Callable[[str, dict[str, int]], None] | None = None,
    ) -> None:
        self._client = client
        self._config = config
        self._progress_callback = progress_callback

    def export(self) -> dict[str, int]:
        directory = self._config.output_dir
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self._config.snapshot and (directory.is_symlink() or any(directory.iterdir())):
            raise YouTrackApiError("A strict snapshot requires a new or empty directory")
        if (directory / MANIFEST_NAME).exists():
            raise YouTrackApiError("Cannot append to a completed snapshot")
        stats = {
            "comments": 0,
            "issues_with_comments_count": 0,
            "attachments": 0,
            "projects": 0,
            "projects_total": 0,
            "projects_skipped": 0,
            "issues": 0,
            "issues_skipped": 0,
            "articles": 0,
            "articles_skipped": 0,
            "attachments_downloaded": 0,
        }

        self._report_progress("Starting export", stats)

        projects_path = directory / RAW_FILES["projects"]
        issues_path = directory / RAW_FILES["issues"]
        articles_path = directory / RAW_FILES["articles"]
        attachments_manifest_path = self._config.output_dir / "attachments_manifest.jsonl"
        existing_project_ids = self._load_existing_ids(projects_path, self._extract_project_id)
        existing_issue_ids = self._load_existing_ids(issues_path, self._extract_issue_id)
        existing_article_ids = self._load_existing_ids(articles_path, self._extract_article_id)
        LOGGER.info(
            "Loaded checkpoints: projects=%s, issues=%s, articles=%s",
            len(existing_project_ids),
            len(existing_issue_ids),
            len(existing_article_ids),
        )
        self._report_progress("Loaded existing data", stats)

        mode = "x" if self._config.snapshot else "a"
        with (
            JsonlWriter(projects_path, mode=mode) as projects_writer,
            JsonlWriter(issues_path, mode=mode) as issues_writer,
            JsonlWriter(articles_path, mode=mode) as articles_writer,
            (
                JsonlWriter(attachments_manifest_path, mode="a")
                if self._config.download_attachments
                else nullcontext()
            ) as attachments_writer,
        ):
            projects = list(self._client.iter_projects())
            stats["projects_total"] = len(projects)
            LOGGER.info("Loaded %s projects", len(projects))
            self._report_progress("Projects loaded", stats)

            for project_index, project in enumerate(projects, start=1):
                project_short_name = project.get("shortName")
                project_id = str(project.get("id") or "")
                if not self._config.continue_on_error and (
                    not project_id or not project_short_name
                ):
                    raise YouTrackApiError("Missing project id or shortName")
                project_short_name = project_short_name or project_id
                if not project_short_name:
                    LOGGER.warning("Project without shortName/id was skipped")
                    continue
                if project_id and project_id in existing_project_ids:
                    if self._config.snapshot:
                        raise YouTrackApiError("Duplicate project id")
                    stats["projects_skipped"] += 1
                else:
                    self._write_record(
                        writer=projects_writer,
                        entity="project",
                        payload=project,
                    )
                    stats["projects"] += 1
                    if project_id:
                        existing_project_ids.add(project_id)

                self._report_progress(f"Project {project_index}/{len(projects)}", stats)

                for issue in self._safe_iter(
                    "issues", self._client.iter_issues(project_short_name)
                ):
                    issue_id = str(issue.get("id") or "")
                    if not issue_id:
                        if not self._config.continue_on_error:
                            raise YouTrackApiError("Missing issue id")
                        LOGGER.warning("Issue without id was skipped")
                        continue
                    if issue_id in existing_issue_ids:
                        if self._config.snapshot:
                            raise YouTrackApiError("Duplicate issue id")
                        stats["issues_skipped"] += 1
                        self._report_progress("Issue skipped", stats)
                        continue
                    comments = list(
                        self._safe_iter("comments", self._client.iter_issue_comments(issue_id))
                    )
                    if self._config.snapshot:
                        self._check_comments(issue, comments, stats)
                    stats["comments"] += len(comments)
                    attachments = list(
                        self._safe_iter(
                            "issue attachments", self._client.iter_issue_attachments(issue_id)
                        )
                    )
                    enriched_attachments = self._process_attachments(
                        source="issue",
                        parent_id=str(issue.get("idReadable") or issue_id),
                        attachments=attachments,
                        attachments_writer=attachments_writer,
                        stats=stats,
                    )

                    self._write_record(
                        writer=issues_writer,
                        entity="issue",
                        payload={
                            "issue": issue,
                            "comments": comments,
                            "attachments": enriched_attachments,
                        },
                    )
                    stats["issues"] += 1
                    existing_issue_ids.add(issue_id)
                    self._report_progress("Issue", stats)

            self._report_progress("Parsing knowledge base", stats)
            for article in self._safe_iter("knowledge base articles", self._client.iter_articles()):
                article_id = str(article.get("id") or "")
                if not article_id:
                    if not self._config.continue_on_error:
                        raise YouTrackApiError("Missing article id")
                    LOGGER.warning("Article without id was skipped")
                    continue
                if article_id in existing_article_ids:
                    if self._config.snapshot:
                        raise YouTrackApiError("Duplicate article id")
                    stats["articles_skipped"] += 1
                    self._report_progress("Article skipped", stats)
                    continue

                attachments = list(
                    self._safe_iter(
                        "article attachments", self._client.iter_article_attachments(article_id)
                    )
                )
                enriched_attachments = self._process_attachments(
                    source="article",
                    parent_id=str(article.get("idReadable") or article_id),
                    attachments=attachments,
                    attachments_writer=attachments_writer,
                    stats=stats,
                )

                self._write_record(
                    writer=articles_writer,
                    entity="article",
                    payload={
                        "article": article,
                        "attachments": enriched_attachments,
                    },
                )
                stats["articles"] += 1
                existing_article_ids.add(article_id)
                self._report_progress("Article", stats)

        if self._config.snapshot:
            if not stats["projects"] and not stats["articles"]:
                raise YouTrackApiError("No projects or articles returned; check token scope")
            write_manifest(directory, stats, self._client.field_fallbacks)
        return stats

    @staticmethod
    def _check_comments(issue: dict, comments: list[dict], stats: dict[str, int]) -> None:
        for comment in comments:
            ref = comment.get("issue")
            if isinstance(ref, dict) and ref.get("id") not in (None, issue["id"]):
                raise YouTrackApiError("Comment belongs to another issue")
        # commentsCount counts visible comments. Never trim by position or guess.
        visible = [item for item in comments if item.get("deleted") is not True]
        count = issue.get("commentsCount")
        if count is not None:
            if type(count) is not int or count != len(visible):
                raise YouTrackApiError("commentsCount does not match the issue comments returned")
            stats["issues_with_comments_count"] += 1
        if len(visible) != len(comments):
            stats["deleted_comments_excluded"] = (
                stats.get("deleted_comments_excluded", 0) + len(comments) - len(visible)
            )
            comments[:] = visible

    def _safe_iter(self, source_label: str, iterator: Any) -> Any:
        try:
            yield from iterator
        except YouTrackApiError as exc:
            if self._config.continue_on_error:
                LOGGER.error("Failed to export %s: %s", source_label, exc)
                return
            raise

    def _write_record(self, writer: JsonlWriter, entity: str, payload: dict[str, Any]) -> None:
        writer.write(
            {
                "entity": entity,
                "exported_at": utc_now_iso(),
                "payload": payload,
            }
        )

    def _process_attachments(
        self,
        *,
        source: str,
        parent_id: str,
        attachments: list[dict[str, Any]],
        attachments_writer: JsonlWriter | None,
        stats: dict[str, int],
    ) -> list[dict[str, Any]]:
        stats["attachments"] += len(attachments)
        enriched: list[dict[str, Any]] = []
        for attachment in attachments:
            current = dict(attachment)
            if attachments_writer is not None:
                current = self._download_attachment(
                    source=source,
                    parent_id=parent_id,
                    attachment=current,
                    attachments_writer=attachments_writer,
                    stats=stats,
                )
            enriched.append(current)
        return enriched

    def _download_attachment(
        self,
        *,
        source: str,
        parent_id: str,
        attachment: dict[str, Any],
        attachments_writer: JsonlWriter,
        stats: dict[str, int],
    ) -> dict[str, Any]:
        download_url = attachment.get("url")
        if not download_url:
            return attachment

        attachment_id = str(attachment.get("id") or "unknown")
        attachment_name = str(attachment.get("name") or "attachment")
        relative_path = (
            Path("attachments")
            / source
            / safe_filename(parent_id, fallback="item")
            / f"{safe_filename(attachment_id)}_{safe_filename(attachment_name)}"
        )
        full_path = self._config.output_dir / relative_path

        try:
            size_bytes, sha256 = self._client.download_to_path(download_url, full_path)
        except YouTrackApiError as exc:
            if self._config.continue_on_error:
                LOGGER.error("Failed to download attachment (%s): %s", source, exc)
                attachment["download_error"] = str(exc)
                return attachment
            raise

        attachment["download"] = {
            "relative_path": str(relative_path),
            "size_bytes": size_bytes,
            "sha256": sha256,
        }
        stats["attachments_downloaded"] += 1
        self._report_progress(f"Attachment {attachment_id}", stats)

        attachments_writer.write(
            {
                "entity": "attachment_file",
                "exported_at": utc_now_iso(),
                "payload": {
                    "source": source,
                    "parent_id": parent_id,
                    "attachment_id": attachment_id,
                    "attachment_name": attachment_name,
                    "download_url": download_url,
                    "relative_path": str(relative_path),
                    "size_bytes": size_bytes,
                    "sha256": sha256,
                },
            }
        )

        return attachment

    def _report_progress(self, message: str, stats: dict[str, int]) -> None:
        if self._progress_callback:
            self._progress_callback(message, stats)

    def _load_existing_ids(
        self,
        path: Path,
        id_extractor: Callable[[dict[str, Any]], str | None],
    ) -> set[str]:
        if not path.exists():
            return set()

        ids: set[str] = set()
        for record in self._iter_jsonl_records(path):
            current_id = id_extractor(record)
            if current_id:
                ids.add(current_id)
        return ids

    def _iter_jsonl_records(self, path: Path) -> Iterator[dict[str, Any]]:
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                raw_line = line.strip()
                if not raw_line:
                    continue
                try:
                    payload = json.loads(raw_line)
                except json.JSONDecodeError:
                    LOGGER.warning("Skipping invalid JSON line %s in %s", line_number, path)
                    continue
                if isinstance(payload, dict):
                    yield payload

    @staticmethod
    def _extract_project_id(record: dict[str, Any]) -> str | None:
        payload = record.get("payload")
        if isinstance(payload, dict):
            project_id = payload.get("id")
            if project_id is not None:
                return str(project_id)
        return None

    @staticmethod
    def _extract_issue_id(record: dict[str, Any]) -> str | None:
        payload = record.get("payload")
        if isinstance(payload, dict):
            issue = payload.get("issue")
            if isinstance(issue, dict):
                issue_id = issue.get("id")
                if issue_id is not None:
                    return str(issue_id)
        return None

    @staticmethod
    def _extract_article_id(record: dict[str, Any]) -> str | None:
        payload = record.get("payload")
        if isinstance(payload, dict):
            article = payload.get("article")
            if isinstance(article, dict):
                article_id = article.get("id")
                if article_id is not None:
                    return str(article_id)
        return None

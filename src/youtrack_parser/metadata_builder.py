import csv
import json
import logging
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from math import ceil, floor
from pathlib import Path
from typing import Any

from youtrack_parser.jsonl import JsonlWriter
from youtrack_parser.utils import utc_now_iso

LOGGER = logging.getLogger(__name__)

MILLISECONDS_IN_DAY = 24 * 60 * 60 * 1000
MILLISECONDS_IN_HOUR = 60 * 60 * 1000


class MetadataPeriod(StrEnum):
    ALL = "all"
    MONTH = "month"
    WEEK = "week"
    DAY = "day"


PERIOD_SORT_ORDER = {
    MetadataPeriod.ALL: 0,
    MetadataPeriod.MONTH: 1,
    MetadataPeriod.WEEK: 2,
    MetadataPeriod.DAY: 3,
}


@dataclass(frozen=True, slots=True)
class PeriodBucket:
    period_type: MetadataPeriod
    period_key: str
    period_start_ms: int | None
    period_end_ms: int | None


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _to_month_bucket(timestamp_ms: int | None) -> str | None:
    if timestamp_ms is None:
        return None
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC).strftime("%Y-%m")


def _to_iso(timestamp_ms: int | None) -> str | None:
    if timestamp_ms is None:
        return None
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC).isoformat()


def _datetime_to_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


def _first_not_none(*values: int | None) -> int | None:
    for value in values:
        if value is not None:
            return value
    return None


def _normalize_periods(
    periods: list[MetadataPeriod | str] | tuple[MetadataPeriod | str, ...] | None,
) -> tuple[MetadataPeriod, ...]:
    if not periods:
        return (MetadataPeriod.ALL,)

    normalized: list[MetadataPeriod] = []
    seen: set[MetadataPeriod] = set()
    for period in periods:
        resolved = period if isinstance(period, MetadataPeriod) else MetadataPeriod(period)
        if resolved in seen:
            continue
        seen.add(resolved)
        normalized.append(resolved)
    return tuple(normalized)


def _period_bucket(timestamp_ms: int | None, period: MetadataPeriod) -> PeriodBucket | None:
    if period is MetadataPeriod.ALL:
        return PeriodBucket(
            period_type=MetadataPeriod.ALL,
            period_key=MetadataPeriod.ALL.value,
            period_start_ms=None,
            period_end_ms=None,
        )
    if timestamp_ms is None:
        return None

    dt = datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC)
    day_start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if period is MetadataPeriod.DAY:
        start = day_start
        next_start = start + timedelta(days=1)
        key = start.strftime("%Y-%m-%d")
    elif period is MetadataPeriod.WEEK:
        start = day_start - timedelta(days=day_start.weekday())
        next_start = start + timedelta(days=7)
        iso_year, iso_week, _ = start.isocalendar()
        key = f"{iso_year}-W{iso_week:02d}"
    else:
        start = day_start.replace(day=1)
        if start.month == 12:
            next_start = start.replace(year=start.year + 1, month=1)
        else:
            next_start = start.replace(month=start.month + 1)
        key = start.strftime("%Y-%m")

    return PeriodBucket(
        period_type=period,
        period_key=key,
        period_start_ms=_datetime_to_ms(start),
        period_end_ms=_datetime_to_ms(next_start) - 1,
    )


def _issue_period_bucket(issue: dict[str, Any], period: MetadataPeriod) -> PeriodBucket | None:
    return _period_bucket(
        _first_not_none(
            _to_int(issue.get("created")),
            _to_int(issue.get("updated")),
            _to_int(issue.get("resolved")),
        ),
        period,
    )


def _article_period_bucket(article: dict[str, Any], period: MetadataPeriod) -> PeriodBucket | None:
    return _period_bucket(
        _first_not_none(
            _to_int(article.get("created")),
            _to_int(article.get("updated")),
        ),
        period,
    )


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]

    position = (len(ordered) - 1) * percentile
    low = floor(position)
    high = ceil(position)
    if low == high:
        return ordered[low]

    lower_value = ordered[low]
    upper_value = ordered[high]
    weight = position - low
    return lower_value * (1 - weight) + upper_value * weight


def _normalize_csv_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _flatten_project_metadata_payload(payload: dict[str, Any]) -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in payload.items():
        if key == "issues" and isinstance(value, dict):
            for nested_key, nested_value in value.items():
                flat[f"issues_{nested_key}"] = _normalize_csv_value(nested_value)
            continue
        if key == "knowledge_base" and isinstance(value, dict):
            for nested_key, nested_value in value.items():
                flat[f"kb_{nested_key}"] = _normalize_csv_value(nested_value)
            continue
        flat[key] = _normalize_csv_value(value)
    return flat


@dataclass(slots=True)
class ProjectMetadataAccumulator:
    project_id: str
    project_short_name: str | None = None
    project_name: str | None = None
    project_archived: bool | None = None
    project_description_length: int | None = None
    period_type: MetadataPeriod = MetadataPeriod.ALL
    period_key: str = MetadataPeriod.ALL.value
    period_start_ms: int | None = None
    period_end_ms: int | None = None

    issues_total: int = 0
    issues_open: int = 0
    issues_resolved: int = 0
    issues_without_description: int = 0
    issues_without_comments: int = 0
    issues_with_attachments: int = 0
    attachments_total_on_issues: int = 0
    attachments_total_size_bytes_on_issues: int = 0
    comments_total_on_issues: int = 0
    issue_stale_count_30d: int = 0
    issue_last_updated_ms: int | None = None
    issues_created_per_month: Counter[str] = field(default_factory=Counter)
    issues_resolved_per_month: Counter[str] = field(default_factory=Counter)
    issue_resolution_hours_values: list[float] = field(default_factory=list)
    seen_issue_ids: set[str] = field(default_factory=set)
    project_user_logins: set[str] = field(default_factory=set)
    issue_user_logins: set[str] = field(default_factory=set)
    issue_users_per_issue: list[int] = field(default_factory=list)

    kb_articles_total: int = 0
    kb_articles_with_attachments: int = 0
    kb_articles_without_attachments: int = 0
    attachments_total_on_articles: int = 0
    attachments_total_size_bytes_on_articles: int = 0
    kb_article_content_lengths: list[int] = field(default_factory=list)
    kb_article_stale_count_90d: int = 0
    kb_articles_without_recent_update_180d: int = 0
    kb_article_last_updated_ms: int | None = None
    kb_articles_created_per_month: Counter[str] = field(default_factory=Counter)
    kb_articles_updated_per_month: Counter[str] = field(default_factory=Counter)
    seen_article_ids: set[str] = field(default_factory=set)

    data_window_start_ms: int | None = None
    data_window_end_ms: int | None = None

    def copy_project_identity_from(self, other: "ProjectMetadataAccumulator") -> None:
        if other.project_id and (
            not self.project_id
            or self.project_id == "unknown"
            or self.project_id.startswith("short:")
        ):
            self.project_id = other.project_id
        if other.project_short_name and not self.project_short_name:
            self.project_short_name = other.project_short_name
        if other.project_name and not self.project_name:
            self.project_name = other.project_name
        if other.project_archived is not None and self.project_archived is None:
            self.project_archived = other.project_archived
        if other.project_description_length is not None and self.project_description_length is None:
            self.project_description_length = other.project_description_length

    def merge_project_info(self, project: dict[str, Any] | None) -> None:
        if not project:
            return
        short_name = project.get("shortName")
        name = project.get("name")
        archived = project.get("archived")
        description = project.get("description")

        if short_name and not self.project_short_name:
            self.project_short_name = str(short_name)
        if name and not self.project_name:
            self.project_name = str(name)
        if isinstance(archived, bool) and self.project_archived is None:
            self.project_archived = archived
        if description is not None and self.project_description_length is None:
            self.project_description_length = len(str(description))
        elif description is None and self.project_description_length is None:
            self.project_description_length = 0

    def register_issue(
        self,
        issue: dict[str, Any],
        comments: list[dict[str, Any]],
        attachments: list[dict[str, Any]],
        now_ms: int,
        stale_issue_days: int,
    ) -> bool:
        issue_id_raw = issue.get("id")
        if issue_id_raw is None:
            return False
        issue_id = str(issue_id_raw)
        if issue_id in self.seen_issue_ids:
            return False
        self.seen_issue_ids.add(issue_id)

        self.issues_total += 1

        description = issue.get("description")
        if not description or not str(description).strip():
            self.issues_without_description += 1

        comments_count = len(comments)
        attachments_count = len(attachments)

        if comments_count == 0:
            self.issues_without_comments += 1
        if attachments_count > 0:
            self.issues_with_attachments += 1

        self.comments_total_on_issues += comments_count
        self.attachments_total_on_issues += attachments_count
        self.attachments_total_size_bytes_on_issues += _sum_attachment_sizes(attachments)
        issue_participants = _extract_issue_user_logins(
            issue=issue,
            comments=comments,
            attachments=attachments,
        )
        self.project_user_logins.update(issue_participants)
        self.issue_user_logins.update(issue_participants)
        self.issue_users_per_issue.append(len(issue_participants))

        created_ms = _to_int(issue.get("created"))
        updated_ms = _to_int(issue.get("updated"))
        resolved_ms = _to_int(issue.get("resolved"))

        created_bucket = _to_month_bucket(created_ms)
        if created_bucket:
            self.issues_created_per_month[created_bucket] += 1

        resolved_bucket = _to_month_bucket(resolved_ms)
        if resolved_bucket:
            self.issues_resolved_per_month[resolved_bucket] += 1

        if resolved_ms and resolved_ms > 0:
            self.issues_resolved += 1
            if created_ms and resolved_ms >= created_ms:
                resolution_hours = (resolved_ms - created_ms) / MILLISECONDS_IN_HOUR
                self.issue_resolution_hours_values.append(resolution_hours)
        else:
            self.issues_open += 1

        stale_threshold_ms = now_ms - stale_issue_days * MILLISECONDS_IN_DAY
        if updated_ms and updated_ms < stale_threshold_ms:
            self.issue_stale_count_30d += 1

        if updated_ms and (
            self.issue_last_updated_ms is None or updated_ms > self.issue_last_updated_ms
        ):
            self.issue_last_updated_ms = updated_ms

        self._update_data_window(created_ms, updated_ms, resolved_ms)
        return True

    def register_article(
        self,
        article: dict[str, Any],
        attachments: list[dict[str, Any]],
        now_ms: int,
        stale_article_days: int,
        stale_article_long_days: int,
    ) -> bool:
        article_id_raw = article.get("id")
        if article_id_raw is None:
            return False
        article_id = str(article_id_raw)
        if article_id in self.seen_article_ids:
            return False
        self.seen_article_ids.add(article_id)

        self.kb_articles_total += 1

        attachments_count = len(attachments)
        if attachments_count > 0:
            self.kb_articles_with_attachments += 1
        else:
            self.kb_articles_without_attachments += 1

        self.attachments_total_on_articles += attachments_count
        self.attachments_total_size_bytes_on_articles += _sum_attachment_sizes(attachments)

        content = article.get("content")
        if content is None:
            content = article.get("description")
        self.kb_article_content_lengths.append(len(str(content or "")))
        article_participants = _extract_article_user_logins(
            article=article,
            attachments=attachments,
        )
        self.project_user_logins.update(article_participants)

        created_ms = _to_int(article.get("created"))
        updated_ms = _to_int(article.get("updated"))
        reference_updated_ms = updated_ms or created_ms

        created_bucket = _to_month_bucket(created_ms)
        if created_bucket:
            self.kb_articles_created_per_month[created_bucket] += 1

        updated_bucket = _to_month_bucket(reference_updated_ms)
        if updated_bucket:
            self.kb_articles_updated_per_month[updated_bucket] += 1

        stale_90_threshold_ms = now_ms - stale_article_days * MILLISECONDS_IN_DAY
        stale_180_threshold_ms = now_ms - stale_article_long_days * MILLISECONDS_IN_DAY

        if reference_updated_ms and reference_updated_ms < stale_90_threshold_ms:
            self.kb_article_stale_count_90d += 1
        if reference_updated_ms and reference_updated_ms < stale_180_threshold_ms:
            self.kb_articles_without_recent_update_180d += 1

        if reference_updated_ms and (
            self.kb_article_last_updated_ms is None
            or reference_updated_ms > self.kb_article_last_updated_ms
        ):
            self.kb_article_last_updated_ms = reference_updated_ms

        self._update_data_window(created_ms, reference_updated_ms)
        return True

    def to_output_payload(self) -> dict[str, Any]:
        comments_avg = (
            self.comments_total_on_issues / self.issues_total if self.issues_total else 0.0
        )
        issue_resolution_avg = (
            sum(self.issue_resolution_hours_values) / len(self.issue_resolution_hours_values)
            if self.issue_resolution_hours_values
            else None
        )
        kb_content_avg = (
            sum(self.kb_article_content_lengths) / len(self.kb_article_content_lengths)
            if self.kb_article_content_lengths
            else None
        )
        issue_users_avg = (
            sum(self.issue_users_per_issue) / len(self.issue_users_per_issue)
            if self.issue_users_per_issue
            else 0.0
        )
        period_start_ms = self.period_start_ms
        period_end_ms = self.period_end_ms
        if self.period_type is MetadataPeriod.ALL:
            period_start_ms = self.data_window_start_ms
            period_end_ms = self.data_window_end_ms

        return {
            "project_id": self.project_id,
            "project_short_name": self.project_short_name,
            "project_name": self.project_name,
            "project_archived": self.project_archived,
            "project_description_length": self.project_description_length,
            "project_users_total": len(self.project_user_logins),
            "period_type": self.period_type.value,
            "period_key": self.period_key,
            "period_start_ms": period_start_ms,
            "period_start": _to_iso(period_start_ms),
            "period_end_ms": period_end_ms,
            "period_end": _to_iso(period_end_ms),
            "data_window_start_ms": self.data_window_start_ms,
            "data_window_start": _to_iso(self.data_window_start_ms),
            "data_window_end_ms": self.data_window_end_ms,
            "data_window_end": _to_iso(self.data_window_end_ms),
            "issues": {
                "total": self.issues_total,
                "open": self.issues_open,
                "resolved": self.issues_resolved,
                "resolution_rate": (
                    self.issues_resolved / self.issues_total if self.issues_total else 0.0
                ),
                "created_per_month": dict(sorted(self.issues_created_per_month.items())),
                "resolved_per_month": dict(sorted(self.issues_resolved_per_month.items())),
                "without_description": self.issues_without_description,
                "without_comments": self.issues_without_comments,
                "with_attachments": self.issues_with_attachments,
                "attachments_total": self.attachments_total_on_issues,
                "attachments_total_size_bytes": self.attachments_total_size_bytes_on_issues,
                "comments_total": self.comments_total_on_issues,
                "comments_avg_per_issue": comments_avg,
                "users_total_unique": len(self.issue_user_logins),
                "users_avg_per_issue": issue_users_avg,
                "time_to_resolution_avg_hours": issue_resolution_avg,
                "time_to_resolution_p50_hours": _percentile(
                    self.issue_resolution_hours_values, 0.5
                ),
                "time_to_resolution_p90_hours": _percentile(
                    self.issue_resolution_hours_values, 0.9
                ),
                "last_updated_ms_max": self.issue_last_updated_ms,
                "last_updated_max": _to_iso(self.issue_last_updated_ms),
                "stale_count_30d": self.issue_stale_count_30d,
            },
            "knowledge_base": {
                "articles_total": self.kb_articles_total,
                "articles_created_per_month": dict(
                    sorted(self.kb_articles_created_per_month.items())
                ),
                "articles_updated_per_month": dict(
                    sorted(self.kb_articles_updated_per_month.items())
                ),
                "articles_with_attachments": self.kb_articles_with_attachments,
                "articles_without_attachments": self.kb_articles_without_attachments,
                "attachments_total": self.attachments_total_on_articles,
                "attachments_total_size_bytes": self.attachments_total_size_bytes_on_articles,
                "article_content_length_avg": kb_content_avg,
                "article_content_length_p50": _percentile(
                    [float(v) for v in self.kb_article_content_lengths], 0.5
                ),
                "stale_count_90d": self.kb_article_stale_count_90d,
                "without_recent_update_180d": self.kb_articles_without_recent_update_180d,
                "last_updated_ms_max": self.kb_article_last_updated_ms,
                "last_updated_max": _to_iso(self.kb_article_last_updated_ms),
            },
        }

    def _update_data_window(self, *timestamps_ms: int | None) -> None:
        for timestamp_ms in timestamps_ms:
            if timestamp_ms is None:
                continue
            if self.data_window_start_ms is None or timestamp_ms < self.data_window_start_ms:
                self.data_window_start_ms = timestamp_ms
            if self.data_window_end_ms is None or timestamp_ms > self.data_window_end_ms:
                self.data_window_end_ms = timestamp_ms


def _sum_attachment_sizes(attachments: list[dict[str, Any]]) -> int:
    total = 0
    for attachment in attachments:
        size_bytes = _to_int(attachment.get("size"))
        if size_bytes is None:
            download = attachment.get("download")
            if isinstance(download, dict):
                size_bytes = _to_int(download.get("size_bytes"))
        if size_bytes is not None and size_bytes >= 0:
            total += size_bytes
    return total


def _extract_user_identity(raw_user: Any) -> str | None:
    if isinstance(raw_user, dict):
        login = raw_user.get("login")
        if isinstance(login, str) and login.strip():
            return login.strip()
        name = raw_user.get("name")
        if isinstance(name, str) and name.strip():
            return f"name:{name.strip()}"
        return None

    if isinstance(raw_user, str) and raw_user.strip():
        return raw_user.strip()

    return None


def _extract_entity_users(entity: dict[str, Any], keys: tuple[str, ...]) -> set[str]:
    users: set[str] = set()
    for key in keys:
        candidate = _extract_user_identity(entity.get(key))
        if candidate:
            users.add(candidate)
    return users


def _extract_list_entity_users(items: list[dict[str, Any]], key: str) -> set[str]:
    users: set[str] = set()
    for item in items:
        candidate = _extract_user_identity(item.get(key))
        if candidate:
            users.add(candidate)
    return users


def _extract_issue_user_logins(
    issue: dict[str, Any],
    comments: list[dict[str, Any]],
    attachments: list[dict[str, Any]],
) -> set[str]:
    users = _extract_entity_users(
        issue,
        ("reporter", "updater", "resolvedBy", "creator", "author"),
    )
    users.update(_extract_list_entity_users(comments, "author"))
    users.update(_extract_list_entity_users(attachments, "author"))
    return users


def _extract_article_user_logins(
    article: dict[str, Any],
    attachments: list[dict[str, Any]],
) -> set[str]:
    users = _extract_entity_users(
        article,
        ("author", "reporter", "updater", "updatedBy", "creator"),
    )
    users.update(_extract_list_entity_users(attachments, "author"))
    return users


class ProjectMetadataBuilder:
    def __init__(
        self,
        input_dir: Path,
        *,
        periods: list[MetadataPeriod | str] | tuple[MetadataPeriod | str, ...] | None = None,
        stale_issue_days: int = 30,
        stale_article_days: int = 90,
        stale_article_long_days: int = 180,
        now_ms: int | None = None,
    ) -> None:
        self._input_dir = input_dir
        self._periods = _normalize_periods(periods)
        self._stale_issue_days = stale_issue_days
        self._stale_article_days = stale_article_days
        self._stale_article_long_days = stale_article_long_days
        self._now_ms = now_ms or int(datetime.now(UTC).timestamp() * 1000)

        self._project_templates: dict[str, ProjectMetadataAccumulator] = {}
        self._project_id_to_key: dict[str, str] = {}
        self._project_short_name_to_key: dict[str, str] = {}
        self._period_projects: dict[tuple[str, str, str], ProjectMetadataAccumulator] = {}
        self._seen_issue_keys: set[tuple[str, str]] = set()
        self._seen_article_keys: set[tuple[str, str]] = set()

    def build(
        self,
        output_file: Path | None = None,
        output_csv_file: Path | None = None,
    ) -> dict[str, int]:
        output_path = output_file or (self._input_dir / "project_metadata.jsonl")
        output_csv_path = output_csv_file or (self._input_dir / "project_metadata.csv")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_csv_path.parent.mkdir(parents=True, exist_ok=True)

        stats = {
            "projects_metadata_total": 0,
            "issues_processed": 0,
            "issues_skipped_duplicate": 0,
            "issues_skipped_without_period": 0,
            "articles_processed": 0,
            "articles_skipped_duplicate": 0,
            "articles_skipped_without_period": 0,
            "output_records": 0,
            "output_csv_records": 0,
        }

        self._load_projects()
        self._load_issues(stats)
        self._load_articles(stats)
        self._ensure_all_period_records()

        project_payloads = [project.to_output_payload() for project in self._iter_sorted_projects()]

        with JsonlWriter(output_path, mode="w") as writer:
            for payload in project_payloads:
                writer.write(
                    {
                        "entity": "project_metadata",
                        "exported_at": utc_now_iso(),
                        "payload": payload,
                    }
                )
                stats["output_records"] += 1

        stats["output_csv_records"] = self._write_csv(
            path=output_csv_path,
            payloads=project_payloads,
        )
        stats["projects_metadata_total"] = len(self._project_templates)
        return stats

    def _load_projects(self) -> None:
        projects_path = self._input_dir / "projects.jsonl"
        for record in self._iter_jsonl_records(projects_path):
            payload = record.get("payload")
            if not isinstance(payload, dict):
                continue
            self._resolve_project_key(payload, fallback_short_name=None)

    def _load_issues(self, stats: dict[str, int]) -> None:
        issues_path = self._input_dir / "issues.jsonl"
        for record in self._iter_jsonl_records(issues_path):
            payload = record.get("payload")
            if not isinstance(payload, dict):
                continue
            issue = payload.get("issue")
            if not isinstance(issue, dict):
                continue
            comments = payload.get("comments")
            attachments = payload.get("attachments")
            comments_list = comments if isinstance(comments, list) else []
            attachments_list = attachments if isinstance(attachments, list) else []

            fallback_short_name = _issue_short_name_from_id_readable(issue.get("idReadable"))
            project = issue.get("project")
            project_obj = project if isinstance(project, dict) else None
            project_key = self._resolve_project_key(
                project_obj,
                fallback_short_name=fallback_short_name,
            )
            issue_id_raw = issue.get("id")
            if issue_id_raw is None:
                continue
            issue_key = (project_key, str(issue_id_raw))
            if issue_key in self._seen_issue_keys:
                stats["issues_skipped_duplicate"] += 1
                continue
            self._seen_issue_keys.add(issue_key)

            added_any_period = False
            for period in self._periods:
                bucket = _issue_period_bucket(issue, period)
                if bucket is None:
                    continue
                accumulator = self._get_or_create_accumulator(project_key, bucket)
                accumulator.merge_project_info(project_obj)
                was_added = accumulator.register_issue(
                    issue=issue,
                    comments=_cast_dict_list(comments_list),
                    attachments=_cast_dict_list(attachments_list),
                    now_ms=self._now_ms,
                    stale_issue_days=self._stale_issue_days,
                )
                added_any_period = added_any_period or was_added

            if added_any_period:
                stats["issues_processed"] += 1
            else:
                stats["issues_skipped_without_period"] += 1

    def _load_articles(self, stats: dict[str, int]) -> None:
        articles_path = self._input_dir / "knowledge_base_articles.jsonl"
        for record in self._iter_jsonl_records(articles_path):
            payload = record.get("payload")
            if not isinstance(payload, dict):
                continue
            article = payload.get("article")
            if not isinstance(article, dict):
                continue
            attachments = payload.get("attachments")
            attachments_list = attachments if isinstance(attachments, list) else []

            project = article.get("project")
            project_obj = project if isinstance(project, dict) else None
            project_key = self._resolve_project_key(project_obj, fallback_short_name=None)
            article_id_raw = article.get("id")
            if article_id_raw is None:
                continue
            article_key = (project_key, str(article_id_raw))
            if article_key in self._seen_article_keys:
                stats["articles_skipped_duplicate"] += 1
                continue
            self._seen_article_keys.add(article_key)

            added_any_period = False
            for period in self._periods:
                bucket = _article_period_bucket(article, period)
                if bucket is None:
                    continue
                accumulator = self._get_or_create_accumulator(project_key, bucket)
                accumulator.merge_project_info(project_obj)
                was_added = accumulator.register_article(
                    article=article,
                    attachments=_cast_dict_list(attachments_list),
                    now_ms=self._now_ms,
                    stale_article_days=self._stale_article_days,
                    stale_article_long_days=self._stale_article_long_days,
                )
                added_any_period = added_any_period or was_added

            if added_any_period:
                stats["articles_processed"] += 1
            else:
                stats["articles_skipped_without_period"] += 1

    def _resolve_project_key(
        self,
        project: dict[str, Any] | None,
        fallback_short_name: str | None,
    ) -> str:
        project_id = None
        project_short_name = fallback_short_name
        if project:
            raw_id = project.get("id")
            if raw_id is not None:
                project_id = str(raw_id)
            raw_short_name = project.get("shortName")
            if raw_short_name:
                project_short_name = str(raw_short_name)

        if project_id and project_id in self._project_id_to_key:
            key = self._project_id_to_key[project_id]
        elif project_short_name and project_short_name in self._project_short_name_to_key:
            key = self._project_short_name_to_key[project_short_name]
        elif project_id:
            key = project_id
        elif project_short_name:
            key = f"short:{project_short_name}"
        else:
            key = "unknown"

        if key not in self._project_templates:
            self._project_templates[key] = ProjectMetadataAccumulator(
                project_id=project_id or key,
                project_short_name=project_short_name,
            )
        template = self._project_templates[key]
        if project_id and (
            template.project_id == key
            or template.project_id == "unknown"
            or template.project_id.startswith("short:")
        ):
            template.project_id = project_id
        if project_short_name and not template.project_short_name:
            template.project_short_name = project_short_name
        template.merge_project_info(project)

        if project_id:
            self._project_id_to_key[project_id] = key
        if template.project_short_name:
            self._project_short_name_to_key[template.project_short_name] = key

        return key

    def _get_or_create_accumulator(
        self,
        project_key: str,
        bucket: PeriodBucket,
    ) -> ProjectMetadataAccumulator:
        accumulator_key = (bucket.period_type.value, project_key, bucket.period_key)
        if accumulator_key not in self._period_projects:
            template = self._project_templates[project_key]
            self._period_projects[accumulator_key] = ProjectMetadataAccumulator(
                project_id=template.project_id,
                project_short_name=template.project_short_name,
                project_name=template.project_name,
                project_archived=template.project_archived,
                project_description_length=template.project_description_length,
                period_type=bucket.period_type,
                period_key=bucket.period_key,
                period_start_ms=bucket.period_start_ms,
                period_end_ms=bucket.period_end_ms,
            )
        accumulator = self._period_projects[accumulator_key]
        accumulator.copy_project_identity_from(self._project_templates[project_key])
        return accumulator

    def _ensure_all_period_records(self) -> None:
        if MetadataPeriod.ALL not in self._periods:
            return
        for project_key in self._project_templates:
            self._get_or_create_accumulator(
                project_key,
                PeriodBucket(
                    period_type=MetadataPeriod.ALL,
                    period_key=MetadataPeriod.ALL.value,
                    period_start_ms=None,
                    period_end_ms=None,
                ),
            )

    def _iter_sorted_projects(self) -> list[ProjectMetadataAccumulator]:
        return sorted(
            self._period_projects.values(),
            key=lambda item: (
                item.project_short_name or "",
                item.project_name or "",
                item.project_id,
                PERIOD_SORT_ORDER[item.period_type],
                item.period_start_ms if item.period_start_ms is not None else -1,
                item.period_key,
            ),
        )

    def _iter_jsonl_records(self, path: Path) -> Iterator[dict[str, Any]]:
        if not path.exists():
            LOGGER.warning("Input file %s does not exist, skipping", path)
            return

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

    def _write_csv(self, path: Path, payloads: list[dict[str, Any]]) -> int:
        rows: list[dict[str, Any]] = []
        for payload in payloads:
            row = _flatten_project_metadata_payload(payload)
            rows.append(row)

        fieldnames = self._resolve_csv_fieldnames(rows)
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
        return len(rows)

    def _resolve_csv_fieldnames(self, rows: list[dict[str, Any]]) -> list[str]:
        if not rows:
            return ["project_id", "project_short_name", "project_name"]

        seen: set[str] = set()
        fieldnames: list[str] = []
        for row in rows:
            for key in row:
                if key not in seen:
                    seen.add(key)
                    fieldnames.append(key)
        return fieldnames


def _issue_short_name_from_id_readable(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    if "-" not in value:
        return None
    prefix, _ = value.split("-", 1)
    return prefix or None


def _cast_dict_list(values: list[Any]) -> list[dict[str, Any]]:
    return [item for item in values if isinstance(item, dict)]

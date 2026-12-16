import hashlib
import logging
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

from youtrack_parser.config import ExportConfig
from youtrack_parser.utils import resolve_download_url

LOGGER = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def _join_fields(*fields: str) -> str:
    return ",".join(field for field in fields if field)


def _nested(name: str, fields: str) -> str:
    return f"{name}({fields})"


USER_FIELDS = _join_fields(
    "$type",
    "id",
    "login",
    "fullName",
    "email",
    "ringId",
    "guest",
    "online",
    "banned",
    "avatarUrl",
)
GROUP_FIELDS = _join_fields(
    "$type",
    "id",
    "name",
    "ringId",
    "usersCount",
    "icon",
    "allUsersGroup",
)
FIELD_STYLE_FIELDS = _join_fields("$type", "id", "background", "foreground")
FIELD_TYPE_FIELDS = _join_fields("$type", "id")
PROJECT_REF_FIELDS = _join_fields(
    "$type",
    "id",
    "shortName",
    "name",
    "archived",
    "template",
    "iconUrl",
)
ISSUE_REF_FIELDS = _join_fields(
    "$type",
    "id",
    "idReadable",
    "summary",
    "numberInProject",
    "created",
    "updated",
    "resolved",
    _nested("project", PROJECT_REF_FIELDS),
)
ARTICLE_REF_FIELDS = _join_fields(
    "$type",
    "id",
    "idReadable",
    "summary",
    "hasChildren",
    "ordinal",
    _nested("project", PROJECT_REF_FIELDS),
)
# `Visibility` is polymorphic. Requesting only the base attributes keeps the query
# compatible with both LimitedVisibility and UnlimitedVisibility implementations.
VISIBILITY_FIELDS = _join_fields("$type", "id")
TAG_FIELDS = _join_fields(
    "$type",
    "id",
    "name",
    "untagOnResolve",
    _nested("owner", USER_FIELDS),
    _nested("color", FIELD_STYLE_FIELDS),
)
CUSTOM_FIELD_FIELDS = _join_fields(
    "$type",
    "id",
    "name",
    "localizedName",
    "aliases",
    "isAutoAttached",
    "isDisplayedInIssueList",
    "ordinal",
    "hasRunningJob",
    "isUpdateable",
    _nested("fieldType", FIELD_TYPE_FIELDS),
)
PROJECT_CUSTOM_FIELD_FIELDS = _join_fields(
    "$type",
    "id",
    "canBeEmpty",
    "emptyFieldText",
    "ordinal",
    "isPublic",
    "hasRunningJob",
    _nested("field", CUSTOM_FIELD_FIELDS),
)
ISSUE_CUSTOM_FIELD_VALUE_FIELDS = _join_fields(
    "$type",
    "id",
    "name",
    "localizedName",
    "fullName",
    "login",
    "email",
    "ringId",
    "guest",
    "online",
    "banned",
    "avatarUrl",
    "presentation",
    "text",
    "minutes",
    "buildLink",
    "isResolved",
    _nested("color", FIELD_STYLE_FIELDS),
)
ISSUE_CUSTOM_FIELD_FIELDS = _join_fields(
    "$type",
    "id",
    "name",
    _nested("projectCustomField", PROJECT_CUSTOM_FIELD_FIELDS),
    _nested("value", ISSUE_CUSTOM_FIELD_VALUE_FIELDS),
)
REACTION_FIELDS = _join_fields(
    "$type",
    "id",
    "reaction",
    _nested("author", USER_FIELDS),
)
ISSUE_COMMENT_REF_FIELDS = _join_fields(
    "$type",
    "id",
    "text",
    "textPreview",
    "created",
    "updated",
    "deleted",
    "pinned",
    _nested("author", USER_FIELDS),
)
ARTICLE_COMMENT_REF_FIELDS = _join_fields(
    "$type",
    "id",
    "text",
    "created",
    "updated",
    "pinned",
    _nested("author", USER_FIELDS),
)

# Attachments are already downloaded separately, so we intentionally avoid
# requesting `base64Content` to keep JSONL files from embedding full binaries.
ISSUE_ATTACHMENT_EMBED_FIELDS = _join_fields(
    "$type",
    "id",
    "name",
    "size",
    "mimeType",
    "extension",
    "charset",
    "metaData",
    "draft",
    "removed",
    "url",
    "thumbnailURL",
    "created",
    "updated",
    _nested("author", USER_FIELDS),
)
ISSUE_ATTACHMENT_FIELDS = _join_fields(
    ISSUE_ATTACHMENT_EMBED_FIELDS,
)
ARTICLE_ATTACHMENT_EMBED_FIELDS = _join_fields(
    "$type",
    "id",
    "name",
    "size",
    "mimeType",
    "extension",
    "charset",
    "metaData",
    "draft",
    "removed",
    "url",
    "created",
    "updated",
    _nested("author", USER_FIELDS),
)
ARTICLE_ATTACHMENT_FIELDS = _join_fields(
    ARTICLE_ATTACHMENT_EMBED_FIELDS,
)
COMMENT_FIELDS_CANDIDATES = [
    _join_fields(
        "$type",
        "id",
        "text",
        "textPreview",
        "created",
        "updated",
        "deleted",
        "pinned",
        _nested("author", USER_FIELDS),
        _nested("issue", ISSUE_REF_FIELDS),
        _nested("attachments", ISSUE_ATTACHMENT_EMBED_FIELDS),
        _nested("visibility", VISIBILITY_FIELDS),
        _nested("reactions", REACTION_FIELDS),
    ),
    _join_fields(
        "$type",
        "id",
        "text",
        "textPreview",
        "created",
        "updated",
        "deleted",
        "pinned",
        _nested("author", USER_FIELDS),
    ),
]
COMMENT_FIELDS = COMMENT_FIELDS_CANDIDATES[0]
ARTICLE_COMMENT_FIELDS = _join_fields(
    "$type",
    "id",
    "text",
    "created",
    "updated",
    "pinned",
    _nested("author", USER_FIELDS),
    _nested("attachments", ARTICLE_ATTACHMENT_EMBED_FIELDS),
    _nested("visibility", VISIBILITY_FIELDS),
    _nested("reactions", REACTION_FIELDS),
)
PROJECT_TEAM_FIELDS = _join_fields(
    "$type",
    "id",
    "name",
    "ringId",
    "usersCount",
    "icon",
    "allUsersGroup",
)
EXTERNAL_ISSUE_FIELDS = _join_fields("$type", "id", "name", "url", "key")
EXTERNAL_ARTICLE_FIELDS = _join_fields("$type", "id", "name", "url", "key")
ISSUE_WATCHER_FIELDS = _join_fields(
    "$type",
    "id",
    "isStarred",
    _nested("user", USER_FIELDS),
)
ISSUE_WATCHERS_FIELDS = _join_fields(
    "$type",
    "id",
    "hasStar",
    _nested("issueWatchers", ISSUE_WATCHER_FIELDS),
    _nested("duplicateWatchers", ISSUE_WATCHER_FIELDS),
)
DUPLICATE_VOTE_FIELDS = _join_fields(
    "$type",
    "id",
    _nested("user", USER_FIELDS),
    _nested("issue", ISSUE_REF_FIELDS),
)
ISSUE_VOTERS_FIELDS = _join_fields(
    "$type",
    "id",
    "hasVote",
    _nested("original", USER_FIELDS),
    _nested("duplicate", DUPLICATE_VOTE_FIELDS),
)
ISSUE_LINK_TYPE_FIELDS = _join_fields(
    "$type",
    "id",
    "name",
    "localizedName",
    "sourceToTarget",
    "localizedSourceToTarget",
    "targetToSource",
    "localizedTargetToSource",
    "directed",
    "aggregation",
    "readOnly",
)
ISSUE_LINK_FIELDS = _join_fields(
    "$type",
    "id",
    "direction",
    _nested("linkType", ISSUE_LINK_TYPE_FIELDS),
    _nested("issues", ISSUE_REF_FIELDS),
    _nested("trimmedIssues", ISSUE_REF_FIELDS),
)

PROJECT_FIELDS_CANDIDATES = [
    _join_fields(
        "$type",
        "id",
        "shortName",
        "name",
        "description",
        "archived",
        "fromEmail",
        "replyToEmail",
        "startingNumber",
        "iconUrl",
        "template",
        _nested("createdBy", USER_FIELDS),
        _nested("leader", USER_FIELDS),
        _nested("team", PROJECT_TEAM_FIELDS),
        _nested("customFields", PROJECT_CUSTOM_FIELD_FIELDS),
    ),
    _join_fields(
        "$type",
        "id",
        "shortName",
        "name",
        "description",
        "archived",
        "fromEmail",
        "replyToEmail",
        "startingNumber",
        "iconUrl",
        "template",
        _nested("createdBy", USER_FIELDS),
        _nested("leader", USER_FIELDS),
    ),
    _join_fields("id", "shortName", "name", "description", "archived"),
]
PROJECT_FIELDS = PROJECT_FIELDS_CANDIDATES[0]
ISSUE_FIELDS_CANDIDATES = [
    _join_fields(
        "$type",
        "id",
        "idReadable",
        "summary",
        "description",
        "wikifiedDescription",
        "created",
        "updated",
        "resolved",
        "commentsCount",
        "numberInProject",
        "isDraft",
        "votes",
        _nested("project", PROJECT_REF_FIELDS),
        _nested("reporter", USER_FIELDS),
        _nested("updater", USER_FIELDS),
        _nested("draftOwner", USER_FIELDS),
        _nested("externalIssue", EXTERNAL_ISSUE_FIELDS),
        _nested("customFields", ISSUE_CUSTOM_FIELD_FIELDS),
        _nested("links", ISSUE_LINK_FIELDS),
        _nested("parent", ISSUE_LINK_FIELDS),
        _nested("subtasks", ISSUE_LINK_FIELDS),
        _nested("tags", TAG_FIELDS),
        _nested("visibility", VISIBILITY_FIELDS),
        _nested("watchers", ISSUE_WATCHERS_FIELDS),
        _nested("voters", ISSUE_VOTERS_FIELDS),
    ),
    _join_fields(
        "$type",
        "id",
        "idReadable",
        "summary",
        "description",
        "wikifiedDescription",
        "created",
        "updated",
        "resolved",
        "commentsCount",
        "numberInProject",
        "isDraft",
        "votes",
        _nested("project", PROJECT_REF_FIELDS),
        _nested("reporter", USER_FIELDS),
        _nested("updater", USER_FIELDS),
        _nested("draftOwner", USER_FIELDS),
        _nested("externalIssue", EXTERNAL_ISSUE_FIELDS),
        _nested("tags", TAG_FIELDS),
        _nested("visibility", VISIBILITY_FIELDS),
    ),
    _join_fields(
        "id",
        "idReadable",
        "summary",
        "description",
        "created",
        "updated",
        "resolved",
        "numberInProject",
        _nested("project", _join_fields("id", "shortName", "name")),
        _nested("reporter", _join_fields("login", "fullName")),
        _nested("updater", _join_fields("login", "fullName")),
    ),
]
ISSUE_FIELDS = ISSUE_FIELDS_CANDIDATES[0]
ARTICLE_FIELDS_CANDIDATES = [
    _join_fields(
        "$type",
        "id",
        "idReadable",
        "summary",
        "content",
        "created",
        "updated",
        "ordinal",
        "hasChildren",
        "hasStar",
        _nested("project", PROJECT_REF_FIELDS),
        _nested("reporter", USER_FIELDS),
        _nested("updatedBy", USER_FIELDS),
        _nested("externalArticle", EXTERNAL_ARTICLE_FIELDS),
        _nested("parentArticle", ARTICLE_REF_FIELDS),
        _nested("childArticles", ARTICLE_REF_FIELDS),
        _nested("comments", ARTICLE_COMMENT_FIELDS),
        _nested("pinnedComments", ARTICLE_COMMENT_FIELDS),
        _nested("tags", TAG_FIELDS),
        _nested("visibility", VISIBILITY_FIELDS),
    ),
    _join_fields(
        "$type",
        "id",
        "idReadable",
        "summary",
        "content",
        "created",
        "updated",
        "ordinal",
        "hasChildren",
        "hasStar",
        _nested("project", PROJECT_REF_FIELDS),
        _nested("reporter", USER_FIELDS),
        _nested("updatedBy", USER_FIELDS),
        _nested("externalArticle", EXTERNAL_ARTICLE_FIELDS),
        _nested("parentArticle", ARTICLE_REF_FIELDS),
        _nested("childArticles", ARTICLE_REF_FIELDS),
        _nested("tags", TAG_FIELDS),
        _nested("visibility", VISIBILITY_FIELDS),
    ),
    _join_fields(
        "id",
        "idReadable",
        "summary",
        "content",
        "created",
        "updated",
        _nested("project", _join_fields("id", "shortName", "name")),
        _nested("reporter", _join_fields("login", "fullName")),
        _nested("updatedBy", _join_fields("login", "fullName")),
    ),
]


class YouTrackApiError(RuntimeError):
    """Raised when a YouTrack API request fails."""


class UnsupportedFields(YouTrackApiError):
    """A field probe was rejected; only this error allows a narrower field set."""


class YouTrackClient:
    def __init__(self, config: ExportConfig) -> None:
        self._config = config
        # Low-level debug logs can contain signed URLs and response headers.
        for name in ("httpx", "httpcore"):
            logging.getLogger(name).setLevel(logging.CRITICAL + 1)
        try:
            base = httpx.URL(config.normalized_base_url)
        except (ValueError, httpx.InvalidURL):
            raise YouTrackApiError("Invalid YouTrack URL") from None
        local = base.host in {"127.0.0.1", "::1", "localhost"}
        if (
            not base.host
            or base.userinfo
            or base.query
            or base.fragment
            or (base.scheme != "https" and not (base.scheme == "http" and local))
            or not config.verify_tls
        ):
            raise YouTrackApiError("Use a verified HTTPS base URL without credentials or query")
        if (
            not config.token
            or not config.token.isascii()
            or not all(33 <= ord(c) <= 126 for c in config.token)
        ):
            raise YouTrackApiError("Invalid token format; check YOUTRACK_TOKEN locally")
        if config.page_size < 1 or config.max_retries < 1 or config.timeout_seconds <= 0:
            raise YouTrackApiError("Page size, attempts and timeout must be positive")
        self._origin = (base.scheme, base.raw_host, base.port)
        self._resolved_fields: dict[str, str] = {}
        self.field_fallbacks: set[str] = set()
        self._client = httpx.Client(
            base_url=f"{config.normalized_base_url}/api",
            headers={"Accept": "application/json", "User-Agent": "youtrack-parser/0.1.0"},
            timeout=config.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            event_hooks={"request": [self._authorize]},
        )

    def _authorize(self, request: httpx.Request) -> None:
        # Check the final, normalized request URL before adding any credentials.
        url = request.url
        if (url.scheme, url.raw_host, url.port) != self._origin or url.userinfo:
            raise YouTrackApiError("Refusing a request outside the configured YouTrack origin")
        request.headers["Authorization"] = f"Bearer {self._config.token}"

    def __enter__(self) -> "YouTrackClient":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def iter_projects(self) -> Iterator[dict[str, Any]]:
        fields = self._resolve_fields(
            cache_key="projects",
            path="/admin/projects",
            candidates=PROJECT_FIELDS_CANDIDATES,
        )
        yield from self._paginate(path="/admin/projects", fields=fields)

    def iter_issues(self, project_short_name: str) -> Iterator[dict[str, Any]]:
        query = f"project: {{{project_short_name}}}"
        fields = self._resolve_fields(
            cache_key="issues",
            path="/issues",
            candidates=ISSUE_FIELDS_CANDIDATES,
            params={"query": query},
        )
        yield from self._paginate(path="/issues", fields=fields, query=query)

    def iter_issue_comments(self, issue_id: str) -> Iterator[dict[str, Any]]:
        path = f"/issues/{issue_id}/comments"
        fields = self._resolve_fields(
            cache_key="issue_comments",
            path=path,
            candidates=COMMENT_FIELDS_CANDIDATES,
        )
        yield from self._paginate(path=path, fields=fields)

    def iter_issue_attachments(self, issue_id: str) -> Iterator[dict[str, Any]]:
        path = f"/issues/{issue_id}/attachments"
        yield from self._paginate(path=path, fields=ISSUE_ATTACHMENT_FIELDS)

    def iter_articles(self) -> Iterator[dict[str, Any]]:
        fields = self._resolve_fields(
            cache_key="articles",
            path="/articles",
            candidates=ARTICLE_FIELDS_CANDIDATES,
        )
        yield from self._paginate(path="/articles", fields=fields)

    def iter_article_attachments(self, article_id: str) -> Iterator[dict[str, Any]]:
        path = f"/articles/{article_id}/attachments"
        yield from self._paginate(path=path, fields=ARTICLE_ATTACHMENT_FIELDS)

    def download_to_path(self, download_url: str, destination: Path) -> tuple[int, str]:
        try:
            final_url = httpx.URL(
                resolve_download_url(self._config.normalized_base_url, download_url)
            )
        except (ValueError, httpx.InvalidURL):
            raise YouTrackApiError("Invalid attachment URL") from None
        destination.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(1, self._config.max_retries + 1):
            try:
                with self._client.stream("GET", final_url) as response:
                    if response.status_code in RETRYABLE_STATUS_CODES:
                        self._maybe_wait_retry(response, attempt)
                        continue
                    if response.status_code != 200:
                        raise YouTrackApiError(f"Attachment HTTP status {response.status_code}")
                    sha256 = hashlib.sha256()
                    bytes_written = 0
                    with destination.open("wb") as output:
                        for chunk in response.iter_bytes():
                            output.write(chunk)
                            sha256.update(chunk)
                            bytes_written += len(chunk)
                    return bytes_written, sha256.hexdigest()
            except (httpx.HTTPError, OSError):
                if attempt == self._config.max_retries:
                    raise YouTrackApiError(f"Download failed after {attempt} attempts") from None
                LOGGER.warning("Download attempt %s failed; retrying", attempt)
                time.sleep(self._compute_backoff(attempt))
        raise YouTrackApiError("Download failed")

    def _paginate(
        self,
        path: str,
        fields: str,
        query: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        skip = 0
        seen: set[str] = set()
        while True:
            params: dict[str, Any] = {
                "fields": fields,
                "$top": self._config.page_size,
                "$skip": skip,
            }
            if query:
                params["query"] = query

            payload = self._request_json("GET", path, params=params)
            if not isinstance(payload, list) or not all(isinstance(row, dict) for row in payload):
                raise YouTrackApiError("Expected an array of objects from YouTrack")
            if not payload:
                return
            for row in payload:
                if not self._config.continue_on_error:
                    key = row.get("id")
                    if not isinstance(key, str) or not key.strip() or key in seen:
                        raise YouTrackApiError("Missing or duplicate ID in paginated response")
                    seen.add(key)
                yield row
            skip += len(payload)
            # Some instances cap the page size below $top. In a strict snapshot,
            # continue until the API returns an actual empty page.
            if self._config.continue_on_error and len(payload) < self._config.page_size:
                return

    def _resolve_fields(
        self,
        *,
        cache_key: str,
        path: str,
        candidates: list[str],
        params: dict[str, Any] | None = None,
    ) -> str:
        if cache_key in self._resolved_fields:
            return self._resolved_fields[cache_key]

        for index, fields in enumerate(candidates):
            probe_params = {"fields": fields, "$top": 1, "$skip": 0, **(params or {})}
            try:
                probe = self._request_json("GET", path, params=probe_params, retry=False)
            except UnsupportedFields:
                continue
            if not isinstance(probe, list):
                raise YouTrackApiError("Expected an array from the field probe")
            if index:
                self.field_fallbacks.add(cache_key)
                LOGGER.warning("Field fallback: %s (variant %d)", cache_key, index + 1)
            self._resolved_fields[cache_key] = fields
            return fields
        raise YouTrackApiError(f"Unable to resolve fields for {cache_key}")

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        retry: bool = True,
    ) -> Any:
        max_attempts = self._config.max_retries if retry else 1
        for attempt in range(1, max_attempts + 1):
            try:
                response = self._client.request(method, path, params=params)
            except (httpx.HTTPError, httpx.InvalidURL):
                if attempt == max_attempts:
                    raise YouTrackApiError(f"Request failed after {attempt} attempts") from None
                LOGGER.warning("Request attempt %s failed; retrying", attempt)
                time.sleep(self._compute_backoff(attempt))
                continue
            if response.status_code in RETRYABLE_STATUS_CODES and retry:
                self._maybe_wait_retry(response, attempt)
                continue
            if response.status_code in {400, 422} and not retry:
                raise UnsupportedFields("Rejected field set")
            if response.status_code != 200:
                raise YouTrackApiError(f"YouTrack HTTP status {response.status_code}")
            try:
                return response.json()
            except ValueError:
                raise YouTrackApiError("Invalid JSON response") from None
        raise YouTrackApiError("Request failed")

    def _maybe_wait_retry(self, response: httpx.Response, attempt: int) -> None:
        if attempt == self._config.max_retries:
            raise YouTrackApiError(f"YouTrack HTTP status {response.status_code}")
        retry_after_value = response.headers.get("Retry-After")
        if retry_after_value and retry_after_value.isdigit():
            delay = min(float(retry_after_value), 300.0)
        else:
            delay = self._compute_backoff(attempt)
        LOGGER.warning("HTTP %s; retrying in %.1fs", response.status_code, delay)
        time.sleep(delay)

    def _compute_backoff(self, attempt: int) -> float:
        jitter = float(os.urandom(1)[0]) / 255.0
        return self._config.retry_backoff_seconds * (2 ** (attempt - 1)) + jitter

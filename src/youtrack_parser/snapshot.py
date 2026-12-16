"""Read-only, project-scoped YouTrack snapshots. No incremental mode or file bodies."""

import argparse
import json
import os
import re
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

from youtrack_parser import client as yt
from youtrack_parser.config import ExportConfig
from youtrack_parser.exporter import YouTrackExporter


def require(ok: object, reason: str) -> None:
    if not ok:
        raise yt.YouTrackApiError(reason)


def checked_items(value: object) -> list[dict]:
    require(isinstance(value, list), "Missing nested collection")
    ids = set()
    for item in value:
        require(isinstance(item, dict), "Invalid nested record")
        key = item.get("id")
        require(
            isinstance(key, str) and key.strip() and key not in ids,
            "Missing or duplicate nested ID",
        )
        ids.add(key)
    return value


class ProjectSnapshot(yt.YouTrackClient):
    """Use project endpoints, including for probes. Retain one row of side data."""

    def __init__(self, config: ExportConfig, code: str | None) -> None:
        require(config.snapshot, "Strict mode required")
        if code is not None:
            require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", code), "Invalid project code")
        super().__init__(config)
        self.code = code
        self.projects: dict[str, str] = {}
        self.stage = "projects"
        self.side: dict = {}

    def iter_projects(self) -> Iterator[dict]:
        if self.code is None:
            rows = self._paginate("/admin/projects", yt.PROJECT_FIELDS)
        else:
            rows = [
                self._request_json(
                    "GET", "/admin/projects/" + self.code, params={"fields": yt.PROJECT_FIELDS}
                )
            ]
        for row in rows:
            require(isinstance(row, dict), "Invalid project response")
            code = row.get("shortName")
            require(
                isinstance(code, str)
                and code
                and code not in self.projects
                and (self.code is None or self.code == code),
                "Project scope mismatch",
            )
            pid = row.get("id")
            require(re.fullmatch(r"\d+-\d+", pid or ""), "Invalid project ID")
            self.projects[code] = pid
            yield row
        require(self.projects, "No visible projects")

    def _scoped(self, code: str, kind: str, fields: str) -> Iterator[dict]:
        self.stage = kind
        pid = self.projects[code]
        path = f"/admin/projects/{pid}/{kind}"
        for row in self._paginate(path, fields):
            ref = row.get("project") or {}
            require(ref.get("id") == pid and ref.get("shortName") == code, "Project scope mismatch")
            require(re.fullmatch(r"\d+-\d+", row.get("id") or ""), "Invalid row ID")
            self.side = {
                "id": row["id"],
                "attachments": checked_items(row.pop("attachments", None)),
            }
            if kind == "issues":
                self.side["comments"] = checked_items(row.pop("comments", None))
            yield row
            self.side.clear()
            self.stage = kind

    def iter_issues(self, project_short_name: str) -> Iterator[dict]:
        fields = (
            f"{yt.ISSUE_FIELDS},comments({yt.COMMENT_FIELDS}),"
            f"attachments({yt.ISSUE_ATTACHMENT_FIELDS})"
        )
        fields = fields.replace(yt.ISSUE_REF_FIELDS, "id,idReadable")
        yield from self._scoped(project_short_name, "issues", fields)

    def iter_articles(self) -> Iterator[dict]:
        fields = yt.ARTICLE_FIELDS_CANDIDATES[0].replace(yt.ARTICLE_REF_FIELDS, "id,idReadable")
        fields += f",attachments({yt.ARTICLE_ATTACHMENT_FIELDS})"
        for code in self.projects:
            yield from self._scoped(code, "articles", fields)

    def _nested(self, key: str, kind: str, collection: str, fields: str) -> Iterator[dict]:
        require(self.side.get("id") == key, "Parent mismatch")
        self.stage = collection
        rows = self.side[collection]
        # Re-read large collections through their paginated endpoint.
        if len(rows) >= 40:
            yield from self._paginate(f"/{kind}/{key}/{collection}", fields)
        else:
            yield from rows

    def iter_issue_comments(self, issue_id: str) -> Iterator[dict]:
        fields = yt.COMMENT_FIELDS.replace(yt.ISSUE_REF_FIELDS, "id,idReadable")
        yield from self._nested(issue_id, "issues", "comments", fields)

    def iter_issue_attachments(self, issue_id: str) -> Iterator[dict]:
        yield from self._nested(issue_id, "issues", "attachments", yt.ISSUE_ATTACHMENT_FIELDS)

    def iter_article_attachments(self, article_id: str) -> Iterator[dict]:
        yield from self._nested(article_id, "articles", "attachments", yt.ARTICLE_ATTACHMENT_FIELDS)


def private_config(path: Path) -> str:
    """Repair editor-created permissions before reading from the same descriptor."""
    reason = "Private config required"
    parent = path.parent.lstat()
    require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.geteuid(), reason)
    require(not parent.st_mode & 0o022, reason)
    entry = path.lstat()
    require(stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1, reason)
    require(entry.st_uid == os.geteuid(), reason)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "r", encoding="utf-8") as stream:
        fd = stream.fileno()
        current = os.fstat(fd)
        require(os.path.samestat(entry, current) and current.st_nlink == 1, reason)
        mode = stat.S_IMODE(current.st_mode)
        if mode & 0o077:
            # Never grant permissions or chmod arbitrary paths supplied to the CLI.
            require(path.name == ".env" and mode in (0o604, 0o640, 0o644), reason)
            os.fchmod(fd, 0o600)
        checked = os.fstat(fd)
        require(stat.S_IMODE(checked.st_mode) in (0o400, 0o600), reason)
        require(checked.st_nlink == 1 and os.path.samestat(checked, path.lstat()), reason)
        return stream.read()


def configure(path: Path, raw: Path, one: bool) -> tuple[ExportConfig, str | None]:
    require(not raw.exists() and not raw.is_symlink(), "Fresh directory required")
    cfg = {}
    for line in private_config(path).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, val = line.partition("=")
        require(sep and key not in cfg and val.strip(), "Invalid config")
        cfg[key] = val.strip()
    keys = {"YOUTRACK_BASE_URL", "YOUTRACK_TOKEN"}
    if one:
        keys.add("YOUTRACK_PROJECT")
    require(set(cfg) == keys, "Wrong config for selected mode")
    url = cfg["YOUTRACK_BASE_URL"].rstrip("/")
    endpoint = urlsplit(url)
    require(
        endpoint.scheme == "https"
        and endpoint.hostname
        and endpoint.username is None
        and endpoint.password is None
        and not endpoint.query
        and not endpoint.fragment
        and not url.endswith("/api"),
        "Invalid base URL",
    )
    token = cfg["YOUTRACK_TOKEN"]
    require(token.startswith(("perm-", "perm:")) and len(token) > 5, "Invalid token format")
    return ExportConfig(
        url, token, raw, page_size=100, timeout_seconds=90, continue_on_error=False
    ), cfg.get("YOUTRACK_PROJECT")


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--one", action="store_true")
    group.add_argument("--all", action="store_true")
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    args = parser.parse_args()
    client = None
    try:
        config, code = configure(args.env_file, args.raw, args.one)
        with ProjectSnapshot(config, code) as client:
            stats = YouTrackExporter(client, config).export()
        print(json.dumps({"status": "exported", "counts": stats}))
        return 0
    except Exception as exc:
        status = re.fullmatch(r"YouTrack HTTP status (\d{3})", str(exc))
        problem = {
            "status": "needs_review",
            "stage": client.stage if client else "configuration",
            "error": type(exc).__name__,
        }
        if status:
            problem["http_status"] = status[1]
        print(json.dumps(problem))
        return 2


if __name__ == "__main__":
    sys.exit(main())

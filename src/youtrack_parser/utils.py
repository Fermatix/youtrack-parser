import re
from datetime import UTC, datetime
from urllib.parse import urljoin

INVALID_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def safe_filename(value: str, fallback: str = "file") -> str:
    normalized = INVALID_FILENAME_CHARS.sub("_", value.strip())
    normalized = normalized.strip("._")
    return normalized or fallback


def resolve_download_url(base_url: str, download_url: str) -> str:
    return urljoin(base_url.rstrip("/") + "/", download_url)

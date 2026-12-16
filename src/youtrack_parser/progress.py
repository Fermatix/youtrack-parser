import sys
import time


class TerminalProgressReporter:
    def __init__(self, min_interval_seconds: float = 0.15) -> None:
        self._min_interval_seconds = min_interval_seconds
        self._last_rendered_at = 0.0
        self._last_line_length = 0
        self._last_stats = {
            "projects": 0,
            "projects_total": 0,
            "projects_skipped": 0,
            "issues": 0,
            "issues_skipped": 0,
            "articles": 0,
            "articles_skipped": 0,
            "attachments_downloaded": 0,
        }

    def update(self, message: str, stats: dict[str, int]) -> None:
        self._last_stats = dict(stats)
        now = time.monotonic()
        if now - self._last_rendered_at < self._min_interval_seconds:
            return
        self._render(message, stats)

    def complete(self, stats: dict[str, int] | None = None) -> None:
        final_stats = stats or self._last_stats
        self._render("Completed", final_stats, force=True)
        if self._last_line_length > 0:
            sys.stdout.write("\n")
            sys.stdout.flush()

    def failed(self, stats: dict[str, int] | None = None) -> None:
        final_stats = stats or self._last_stats
        self._render("Failed", final_stats, force=True)
        if self._last_line_length > 0:
            sys.stdout.write("\n")
            sys.stdout.flush()

    def _render(self, message: str, stats: dict[str, int], force: bool = False) -> None:
        if not force:
            self._last_rendered_at = time.monotonic()
        else:
            self._last_rendered_at = 0.0

        projects_done = stats.get("projects", 0)
        projects_total = stats.get("projects_total", 0)
        projects_skipped = stats.get("projects_skipped", 0)
        issues_done = stats.get("issues", 0)
        issues_skipped = stats.get("issues_skipped", 0)
        articles_done = stats.get("articles", 0)
        articles_skipped = stats.get("articles_skipped", 0)
        attachments_done = stats.get("attachments_downloaded", 0)

        line = (
            f"Progress: {message} | "
            f"projects {projects_done}/{projects_total} (skip {projects_skipped}) | "
            f"issues {issues_done} (skip {issues_skipped}) | "
            f"articles {articles_done} (skip {articles_skipped}) | "
            f"attachments {attachments_done}"
        )
        padding = " " * max(0, self._last_line_length - len(line))

        sys.stdout.write(f"\r{line}{padding}")
        sys.stdout.flush()
        self._last_line_length = len(line)

from pathlib import Path
from typing import Annotated

import typer

from youtrack_parser.client import YouTrackApiError, YouTrackClient
from youtrack_parser.config import ExportConfig
from youtrack_parser.exporter import YouTrackExporter
from youtrack_parser.grouper import group_by_project
from youtrack_parser.logging_utils import setup_logging
from youtrack_parser.metadata_builder import MetadataPeriod, ProjectMetadataBuilder
from youtrack_parser.organizer import organize
from youtrack_parser.progress import TerminalProgressReporter

app = typer.Typer(no_args_is_help=True, add_completion=False, pretty_exceptions_enable=False)


@app.callback()
def main() -> None:
    """YouTrack parser CLI."""


@app.command("export")
def export_command(
    base_url: Annotated[
        str,
        typer.Option(
            "--base-url",
            envvar="YOUTRACK_BASE_URL",
            help="YouTrack base URL, example: https://tracker.example.com",
        ),
    ],
    token: Annotated[
        str,
        typer.Option(
            "--token",
            envvar="YOUTRACK_TOKEN",
            help="Supply the permanent token via YOUTRACK_TOKEN, not the command line.",
        ),
    ],
    output_dir: Annotated[
        Path,
        typer.Option(
            "--output-dir",
            envvar="YOUTRACK_OUTPUT_DIR",
            help="Directory for raw JSONL output files",
        ),
    ] = Path("output/raw"),
    page_size: Annotated[
        int,
        typer.Option("--page-size", envvar="YOUTRACK_PAGE_SIZE", help="API page size"),
    ] = 100,
    timeout_seconds: Annotated[
        float,
        typer.Option(
            "--timeout-seconds",
            envvar="YOUTRACK_TIMEOUT_SECONDS",
            help="Request timeout",
        ),
    ] = 30.0,
    max_retries: Annotated[
        int,
        typer.Option("--max-retries", envvar="YOUTRACK_MAX_RETRIES", help="Retry attempts"),
    ] = 5,
    retry_backoff_seconds: Annotated[
        float,
        typer.Option(
            "--retry-backoff-seconds",
            envvar="YOUTRACK_RETRY_BACKOFF_SECONDS",
            help="Base retry backoff in seconds",
        ),
    ] = 1.0,
    download_attachments: Annotated[
        bool,
        typer.Option(
            "--download-attachments/--no-download-attachments",
            help="Download attachment binary files",
        ),
    ] = False,
    verify_tls: Annotated[
        bool,
        typer.Option("--verify-tls/--no-verify-tls", help="TLS verification is required"),
    ] = True,
    continue_on_error: Annotated[
        bool,
        typer.Option(
            "--continue-on-error/--fail-fast",
            help="Continue export when a single project/issue/article fails",
        ),
    ] = True,
    log_level: Annotated[
        str,
        typer.Option("--log-level", help="Logging level: DEBUG, INFO, WARNING, ERROR"),
    ] = "INFO",
) -> None:
    config = ExportConfig(
        base_url=base_url,
        token=token,
        output_dir=output_dir,
        page_size=page_size,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        retry_backoff_seconds=retry_backoff_seconds,
        download_attachments=download_attachments,
        verify_tls=verify_tls,
        continue_on_error=continue_on_error,
    )
    progress = TerminalProgressReporter()
    log_path = None
    try:
        if not config.snapshot:
            log_path = setup_logging(output_dir=config.output_dir, level=log_level)
        with YouTrackClient(config) as client:
            exporter = YouTrackExporter(client, config, progress_callback=progress.update)
            stats = exporter.export()
    except YouTrackApiError as exc:
        progress.failed()
        typer.echo(f"YouTrack export failed: {exc}", err=True)
        raise typer.Exit(code=1) from None
    except (OSError, ValueError):
        progress.failed()
        typer.echo("YouTrack export failed: check input format and local storage", err=True)
        raise typer.Exit(code=1) from None

    if client.field_fallbacks:
        typer.echo("Field fallbacks: " + ", ".join(sorted(client.field_fallbacks)), err=True)
    if config.snapshot:
        typer.echo(
            f"Verified commentsCount: {stats['issues_with_comments_count']}/{stats['issues']}"
        )

    progress.complete(stats)
    typer.echo("Export completed.")
    typer.echo(f"Projects: {stats['projects']}")
    typer.echo(f"Skipped projects: {stats['projects_skipped']}")
    typer.echo(f"Issues: {stats['issues']}")
    typer.echo(f"Skipped issues: {stats['issues_skipped']}")
    typer.echo(f"Knowledge base articles: {stats['articles']}")
    typer.echo(f"Skipped knowledge base articles: {stats['articles_skipped']}")
    typer.echo(f"Downloaded attachments: {stats['attachments_downloaded']}")
    if log_path:
        typer.echo(f"Log file: {log_path}")


@app.command("metadata")
def metadata_command(
    input_dir: Annotated[
        Path,
        typer.Option(
            "--input-dir",
            envvar="YOUTRACK_OUTPUT_DIR",
            help="Directory with raw export files (projects.jsonl/issues.jsonl/articles.jsonl)",
        ),
    ] = Path("output/raw"),
    output_file: Annotated[
        Path | None,
        typer.Option(
            "--output-file",
            envvar="YOUTRACK_METADATA_OUTPUT",
            help="Path for project metadata JSONL. Default: <input-dir>/project_metadata.jsonl",
        ),
    ] = None,
    output_csv_file: Annotated[
        Path | None,
        typer.Option(
            "--output-csv-file",
            envvar="YOUTRACK_METADATA_CSV_OUTPUT",
            help="Path for project metadata CSV. Default: <input-dir>/project_metadata.csv",
        ),
    ] = None,
    periods: Annotated[
        list[MetadataPeriod] | None,
        typer.Option(
            "--period",
            help="Aggregation period. Repeat option for multiple values: all, month, week, day",
        ),
    ] = None,
    stale_issue_days: Annotated[
        int,
        typer.Option("--stale-issue-days", help="Issue stale threshold in days"),
    ] = 30,
    stale_article_days: Annotated[
        int,
        typer.Option("--stale-article-days", help="Knowledge base stale threshold in days"),
    ] = 90,
    stale_article_long_days: Annotated[
        int,
        typer.Option(
            "--stale-article-long-days",
            help="Knowledge base long stale threshold in days",
        ),
    ] = 180,
    log_level: Annotated[
        str,
        typer.Option("--log-level", help="Logging level: DEBUG, INFO, WARNING, ERROR"),
    ] = "INFO",
) -> None:
    log_path = setup_logging(
        output_dir=input_dir,
        level=log_level,
        run_name="youtrack_metadata",
    )
    resolved_output_file = output_file or (input_dir / "project_metadata.jsonl")
    resolved_output_csv_file = output_csv_file or (input_dir / "project_metadata.csv")
    builder = ProjectMetadataBuilder(
        input_dir=input_dir,
        periods=periods,
        stale_issue_days=stale_issue_days,
        stale_article_days=stale_article_days,
        stale_article_long_days=stale_article_long_days,
    )
    stats = builder.build(
        output_file=resolved_output_file,
        output_csv_file=resolved_output_csv_file,
    )

    typer.echo("Metadata completed.")
    typer.echo(f"Metadata JSONL file: {resolved_output_file}")
    typer.echo(f"Metadata CSV file: {resolved_output_csv_file}")
    typer.echo(f"Projects metadata: {stats['projects_metadata_total']}")
    typer.echo(f"Issues processed: {stats['issues_processed']}")
    typer.echo(f"Duplicate issues skipped: {stats['issues_skipped_duplicate']}")
    typer.echo(f"Issues skipped without period bucket: {stats['issues_skipped_without_period']}")
    typer.echo(f"Articles processed: {stats['articles_processed']}")
    typer.echo(f"Duplicate articles skipped: {stats['articles_skipped_duplicate']}")
    typer.echo(
        f"Articles skipped without period bucket: {stats['articles_skipped_without_period']}"
    )
    typer.echo(f"Output records: {stats['output_records']}")
    typer.echo(f"CSV records: {stats['output_csv_records']}")
    typer.echo(f"Log file: {log_path}")


@app.command("organize")
def organize_command(
    input_dir: Annotated[
        Path,
        typer.Option(
            "--input-dir",
            envvar="YOUTRACK_OUTPUT_DIR",
            help="Directory with raw export files (issues.jsonl / knowledge_base_articles.jsonl)",
        ),
    ] = Path("output/raw"),
    output_dir: Annotated[
        Path,
        typer.Option(
            "--output-dir",
            help="Root directory for the organized year/month/week output",
        ),
    ] = Path("output/organized"),
    log_level: Annotated[
        str,
        typer.Option("--log-level", help="Logging level: DEBUG, INFO, WARNING, ERROR"),
    ] = "INFO",
) -> None:
    """Group exported data into year/month/week folder hierarchy."""
    setup_logging(output_dir=input_dir, level=log_level, run_name="youtrack_organize")
    stats = organize(input_dir=input_dir, output_dir=output_dir)

    typer.echo("Organize completed.")
    typer.echo(f"Output directory: {output_dir}")
    typer.echo(f"Weeks created: {stats['weeks_created']}")
    typer.echo(f"Issues written: {stats['issues_written']}")
    typer.echo(f"Issues skipped (no timestamp): {stats['issues_skipped']}")
    typer.echo(f"Articles written: {stats['articles_written']}")
    typer.echo(f"Articles skipped (no timestamp): {stats['articles_skipped']}")
    typer.echo(f"Attachments copied: {stats['attachments_copied']}")


@app.command("group-by-project")
def group_by_project_command(
    input_dir: Annotated[
        Path,
        typer.Option(
            "--input-dir",
            envvar="YOUTRACK_OUTPUT_DIR",
            help="Directory with raw export files (issues.jsonl / knowledge_base_articles.jsonl)",
        ),
    ] = Path("output/raw"),
    output_dir: Annotated[
        Path,
        typer.Option(
            "--output-dir",
            help="Root directory for the grouped per-project output",
        ),
    ] = Path("output/by_project"),
    log_level: Annotated[
        str,
        typer.Option("--log-level", help="Logging level: DEBUG, INFO, WARNING, ERROR"),
    ] = "INFO",
) -> None:
    """Group exported data into per-project folder hierarchy."""
    setup_logging(output_dir=input_dir, level=log_level, run_name="youtrack_group_by_project")
    stats = group_by_project(input_dir=input_dir, output_dir=output_dir)

    typer.echo("Group by project completed.")
    typer.echo(f"Output directory: {output_dir}")
    typer.echo(f"Projects created: {stats['projects_created']}")
    typer.echo(f"Issues written: {stats['issues_written']}")
    typer.echo(f"Issues skipped (no project): {stats['issues_skipped']}")
    typer.echo(f"Articles written: {stats['articles_written']}")
    typer.echo(f"Articles skipped (no project): {stats['articles_skipped']}")
    typer.echo(f"Attachments copied: {stats['attachments_copied']}")


def app_main() -> None:
    app()


if __name__ == "__main__":
    app_main()

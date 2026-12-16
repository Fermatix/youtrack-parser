from youtrack_parser.utils import resolve_download_url, safe_filename


def test_safe_filename_replaces_invalid_chars() -> None:
    assert safe_filename(" report 2026/02?.txt ") == "report_2026_02_.txt"


def test_safe_filename_fallback() -> None:
    assert safe_filename("...", fallback="attachment") == "attachment"


def test_resolve_download_url_with_absolute_path() -> None:
    base_url = "https://example.com/youtrack"
    assert (
        resolve_download_url(base_url, "/youtrack/api/files/12-34")
        == "https://example.com/youtrack/api/files/12-34"
    )


def test_resolve_download_url_with_relative_path() -> None:
    base_url = "https://example.com/youtrack"
    assert (
        resolve_download_url(base_url, "api/files/12-34")
        == "https://example.com/youtrack/api/files/12-34"
    )

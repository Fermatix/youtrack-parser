from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ExportConfig:
    base_url: str
    token: str = field(repr=False)
    output_dir: Path
    page_size: int = 100
    timeout_seconds: float = 30.0
    max_retries: int = 5
    retry_backoff_seconds: float = 1.0
    download_attachments: bool = False
    verify_tls: bool = True
    continue_on_error: bool = True

    @property
    def snapshot(self) -> bool:
        return not self.continue_on_error and not self.download_attachments

    @property
    def normalized_base_url(self) -> str:
        return self.base_url.rstrip("/")

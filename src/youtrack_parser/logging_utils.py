import logging
from datetime import UTC, datetime
from pathlib import Path


def setup_logging(
    output_dir: Path,
    level: str = "INFO",
    run_name: str = "youtrack_export",
) -> Path:
    logs_dir = output_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    log_path = logs_dir / f"{run_name}_{timestamp}.log"

    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
        handlers=[logging.FileHandler(log_path, encoding="utf-8")],
        force=True,
    )

    return log_path

import json
from pathlib import Path
from typing import Any


class JsonlWriter:
    def __init__(self, path: Path, mode: str = "w") -> None:
        if mode not in {"w", "a", "x"}:
            raise ValueError("JsonlWriter mode must be 'w', 'a' or 'x'")
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open(mode, encoding="utf-8")

    def write(self, record: dict[str, Any]) -> None:
        self._handle.write(json.dumps(record, ensure_ascii=False))
        self._handle.write("\n")

    def close(self) -> None:
        self._handle.close()

    def __enter__(self) -> "JsonlWriter":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

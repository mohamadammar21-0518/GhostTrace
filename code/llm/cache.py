from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .base import Usage


class ResponseCache:
    def __init__(self, root: Path):
        self.root = root

    def get(self, key: str) -> tuple[str, Usage | None] | None:
        path = self.root / f"{key}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            usage = Usage.from_dict(data["usage"]) if data.get("usage") else None
            return str(data["text"]), usage
        except (FileNotFoundError, OSError, ValueError, TypeError, KeyError):
            return None

    def put(self, key: str, text: str, usage: Usage | None) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = {"text": text, "usage": usage.to_dict() if usage else None}
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        target = self.root / f"{key}.json"
        temporary = self.root / f".{key}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            temporary.write_text(serialized, encoding="utf-8", newline="\n")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)

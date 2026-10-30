from __future__ import annotations

import re
import zipfile
from pathlib import Path

from config import REPO_ROOT


INCLUDE_ROOTS = ("code", "docs", "portfolio-site", ".github")
INCLUDE_FILES = (
    "README.md", ".env.example", ".gitignore", "docker-compose.yml",
    "docker-compose.service.yml", "privacy_chaos.json",
)
EXCLUDED_PARTS = {
    ".git", ".venv", "venv", "__pycache__", ".llm_cache", ".ghostops",
    ".test-cache", "node_modules", ".openai", ".service-state",
}
EXCLUDED_NAMES = {
    ".env",
    "code.zip",
    "portfolio-release.zip",
    # Superseded prototypes are retained in the working repository for history,
    # but are intentionally omitted from the focused portfolio release.
    "dashboard.py",
    "workflow.py",
    "test_workflow.py",
}
SECRET_RE = re.compile(
    rb"AIza[A-Za-z0-9_-]{20,}|(?:api[_-]?key|token|secret|password)\s*[=:]\s*[\"']?[A-Za-z0-9_-]{16,}",
    re.IGNORECASE,
)


def _eligible(path: Path) -> bool:
    relative = path.relative_to(REPO_ROOT)
    return (
        path.is_file()
        and not any(part in EXCLUDED_PARTS for part in relative.parts)
        and relative.name not in EXCLUDED_NAMES
        and relative.suffix not in {".pyc", ".zip"}
    )


def source_files() -> list[Path]:
    paths: list[Path] = []
    for name in INCLUDE_ROOTS:
        root = REPO_ROOT / name
        if root.is_dir():
            paths.extend(path for path in root.rglob("*") if _eligible(path))
    paths.extend(REPO_ROOT / name for name in INCLUDE_FILES if (REPO_ROOT / name).is_file())
    return sorted(set(paths), key=lambda path: path.relative_to(REPO_ROOT).as_posix())


def build(destination: Path) -> dict[str, int]:
    files = source_files()
    for path in files:
        if SECRET_RE.search(path.read_bytes()):
            raise ValueError(f"potential credential pattern in {path.relative_to(REPO_ROOT)}")
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, path.relative_to(REPO_ROOT).as_posix())
    return {"files": len(files), "bytes": destination.stat().st_size}


if __name__ == "__main__":
    destination = REPO_ROOT / "portfolio-release.zip"
    result = build(destination)
    print(f"Built {destination} with {result['files']} files ({result['bytes']} bytes)")

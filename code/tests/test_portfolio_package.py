from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


CODE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from package_portfolio import build


class PortfolioPackageTests(unittest.TestCase):
    def test_release_contains_product_assets_and_excludes_sensitive_runtime_data(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".test-portfolio-", dir=REPO_ROOT) as temporary:
            archive_path = Path(temporary) / "portfolio.zip"
            build(archive_path)
            with zipfile.ZipFile(archive_path) as archive:
                names = set(archive.namelist())
        self.assertIn("README.md", names)
        self.assertIn("code/api.py", names)
        self.assertIn("docs/architecture.md", names)
        self.assertIn("docs/ghosttrace-demo.gif", names)
        self.assertIn("docs/interview-guide.md", names)
        self.assertIn("code/evaluation/intent_benchmark_report.md", names)
        self.assertIn("code/evaluation/intent_benchmark_results.json", names)
        self.assertIn("portfolio-site/dist/index.html", names)
        self.assertIn("portfolio-site/dist/data/demo.json", names)
        self.assertFalse(any(name.startswith("dataset/") for name in names))
        self.assertFalse(any(name.endswith("/.env") or name == ".env" for name in names))
        self.assertFalse(any("ghosttrace.jsonl" in name for name in names))


if __name__ == "__main__":
    unittest.main()

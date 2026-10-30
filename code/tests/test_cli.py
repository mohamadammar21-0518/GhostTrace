from __future__ import annotations

import sys
import unittest
from pathlib import Path


CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from main import _normalized_argv


class CommandLineTests(unittest.TestCase):
    def test_no_command_defaults_to_audit(self) -> None:
        self.assertEqual(["audit"], _normalized_argv([]))
        self.assertEqual(["audit", "--output", "x.csv"], _normalized_argv(["--output", "x.csv"]))

    def test_global_help_is_not_rewritten_as_audit_help(self) -> None:
        self.assertEqual(["--help"], _normalized_argv(["--help"]))


if __name__ == "__main__":
    unittest.main()

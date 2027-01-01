"""Tests for the AST safety checker used by ``/restart_pull``."""
from __future__ import annotations

import unittest

from timerbot.domain.safety import check_code_safety


class SafetyCheckerTests(unittest.TestCase):
    def test_valid_code_is_safe(self) -> None:
        safe, message = check_code_safety("import os\nprint(os.getcwd())\n", "ok.py")
        self.assertTrue(safe)
        self.assertEqual(message, "Code is safe")

    def test_syntax_error_is_reported(self) -> None:
        safe, message = check_code_safety("def broken(:\n    pass\n", "bad.py")
        self.assertFalse(safe)
        self.assertIn("SyntaxError", message)

    def test_undefined_name_is_reported(self) -> None:
        safe, message = check_code_safety("print(tidak_ada)\n", "bad.py")
        self.assertFalse(safe)
        self.assertIn("NameError", message)
        self.assertIn("tidak_ada", message)

    def test_implicit_legacy_names_are_allowed(self) -> None:
        safe, _ = check_code_safety("dp.add_handler(update, context)\n", "legacy.py")
        self.assertTrue(safe)

    def test_star_import_skips_undefined_name_check(self) -> None:
        # Legacy v3/modul/*.py all do ``from config import *``; flagging their
        # names blocked /restart_pull on files that import fine.
        code = "from config import *\neksekusi('SELECT 1')\n"
        safe, message = check_code_safety(code, "legacy.py")
        self.assertTrue(safe, message)
        self.assertIn("star import", message)

    def test_star_import_still_reports_syntax_errors(self) -> None:
        safe, message = check_code_safety("from config import *\ndef broken(:\n", "legacy.py")
        self.assertFalse(safe)
        self.assertIn("SyntaxError", message)

    def test_comprehension_scope(self) -> None:
        safe, message = check_code_safety("hasil = [x for x in range(3)]\n", "comp.py")
        self.assertTrue(safe, message)


if __name__ == "__main__":
    unittest.main()

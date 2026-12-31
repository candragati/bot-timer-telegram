"""Regression guards for the Python-version dependency markers (3.10 / 3.11+)."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class DependencyMarkerTests(unittest.TestCase):
    def test_requirements_markers_for_310_and_311(self) -> None:
        req = _read("requirements.txt")
        expected = [
            'Pillow==13.0.0; python_version >= "3.11"',
            'Pillow==12.3.0; python_version < "3.11"',
            'python-bidi==0.7.0; python_version >= "3.11"',
            'python-bidi==0.6.12; python_version < "3.11"',
            'reportlab==5.2.0; python_version >= "3.11"',
            'reportlab==5.1.0; python_version < "3.11"',
            "apscheduler==3.11.4",
            "tzdata==2026.6",
            "python-dateutil==2.9.0.post0",
        ]
        for line in expected:
            self.assertIn(line, req, line)

    def test_pyproject_supports_python_310(self) -> None:
        pyproject = _read("pyproject.toml")
        self.assertIn('requires-python = ">=3.10"', pyproject)
        for expected in (
            "Pillow==13.0.0; python_version >= '3.11'",
            "Pillow==12.3.0; python_version < '3.11'",
            "python-bidi==0.7.0; python_version >= '3.11'",
            "python-bidi==0.6.12; python_version < '3.11'",
            "reportlab==5.2.0; python_version >= '3.11'",
            "reportlab==5.1.0; python_version < '3.11'",
            '"apscheduler==3.11.4"',
            '"tzdata==2026.6"',
        ):
            self.assertIn(expected, pyproject, expected)

    def test_requirements_does_not_pin_311_only_versions_unconditionally(self) -> None:
        for line in _read("requirements.txt").splitlines():
            stripped = line.split("#", 1)[0].strip()
            if not stripped:
                continue
            for package in ("Pillow==13", "python-bidi==0.7", "reportlab==5.2", "pyflakes==4.1"):
                if stripped.startswith(package):
                    self.assertIn("python_version", stripped, stripped)


if __name__ == "__main__":
    unittest.main()

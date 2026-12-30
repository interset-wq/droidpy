import re
import unittest
from pathlib import Path

import pymobile

ROOT = Path(__file__).resolve().parent.parent


class ReleaseMetadataTests(unittest.TestCase):
    def test_pyproject_and_package_versions_match(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
        self.assertIsNotNone(match, "pyproject.toml has no version")
        self.assertEqual(match.group(1), pymobile.__version__)

    def test_version_is_semver_like(self):
        self.assertRegex(pymobile.__version__, r"^\d+\.\d+\.\d+$")

    def test_changelog_has_current_version_section(self):
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn(f"## [{pymobile.__version__}]", changelog)
        self.assertRegex(changelog, r"(?m)^## \[0\.1\.0\]")

    def test_release_docs_exist(self):
        for name in ("release.md", "benchmarks.md", "troubleshooting.md"):
            path = ROOT / "docs" / name
            self.assertTrue(path.is_file(), f"missing docs/{name}")
            self.assertGreater(len(path.read_text(encoding="utf-8")), 200)


if __name__ == "__main__":
    unittest.main()

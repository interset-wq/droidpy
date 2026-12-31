import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from droidpy.checksums import (
    ChecksumError,
    sha256_file,
    verify_sha256sums,
    write_sha256sums,
)
from droidpy.cli import main


class ChecksumTests(unittest.TestCase):
    def test_write_and_verify_checksums(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            first = root / "dist" / "a.aar"
            second = root / "dist" / "b.apk"
            first.parent.mkdir()
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            output = write_sha256sums([second, first], root / "dist" / "SHA256SUMS")
            text = output.read_text(encoding="ascii")
            self.assertIn(f"{sha256_file(first)}  a.aar\n", text)
            self.assertIn(f"{sha256_file(second)}  b.apk\n", text)
            self.assertEqual(text.splitlines()[0].split()[1], "a.aar")
            self.assertEqual(verify_sha256sums(output), [])

            # Base directory support for artifacts outside the checksum directory.
            nested = root / "out" / "checksums" / "SHA256SUMS"
            write_sha256sums([first], nested, base=root)
            self.assertIn("dist/a.aar", nested.read_text(encoding="ascii"))
            self.assertEqual(verify_sha256sums(nested, base=root), [])

    def test_verify_detects_mismatch_and_malformed_lines(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            artifact = root / "artifact.bin"
            artifact.write_bytes(b"content")
            sums = root / "SHA256SUMS"
            write_sha256sums([artifact], sums)
            artifact.write_bytes(b"changed")
            failures = verify_sha256sums(sums)
            self.assertEqual(len(failures), 1)
            self.assertIn("sha256 mismatch", failures[0])

            sums.write_text("not a checksum\n", encoding="utf-8")
            with self.assertRaises(ChecksumError):
                verify_sha256sums(sums)
            sums.write_text("\n", encoding="utf-8")
            with self.assertRaises(ChecksumError):
                verify_sha256sums(sums)
            with self.assertRaises(ChecksumError):
                write_sha256sums([root / "missing.bin"], root / "sha")
            with self.assertRaises(ChecksumError):
                write_sha256sums([], root / "sha")

    def test_cli_checksums_write_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            artifact = root / "release.aar"
            artifact.write_bytes(b"payload")
            sums = root / "SHA256SUMS"
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["checksums", str(artifact), "-o", str(sums)])
            self.assertEqual(code, 0)
            self.assertEqual(buffer.getvalue().strip(), str(sums))
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["checksums", "--verify", str(sums)])
            self.assertEqual(code, 0)
            self.assertIn("OK", buffer.getvalue())
            artifact.write_bytes(b"tampered")
            with contextlib.redirect_stderr(io.StringIO()):
                code = main(["checksums", "--verify", str(sums)])
            self.assertEqual(code, 1)
            with contextlib.redirect_stderr(io.StringIO()):
                code = main(["checksums"])
            self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()

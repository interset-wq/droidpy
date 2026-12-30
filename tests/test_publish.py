import json
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree

from pymobile.publish import PublishError, maven_artifact_id, publish_artifact, render_pom


class PublishTests(unittest.TestCase):
    def _write_artifact(self, root: Path, metadata: dict) -> Path:
        aar = root / "artifact.aar"
        aar.write_bytes(b"PK\x05\x06" + b"\0" * 18)
        aar.with_suffix(".json").write_text(json.dumps(metadata), encoding="utf-8")
        return aar

    def test_render_pom_for_feature_depends_on_runtime(self):
        metadata = {
            "name": "hello_core",
            "description": "demo core",
            "version": "0.1.0",
            "python_version": "3.14",
            "abis": ["arm64-v8a"],
            "classifier": "cp314-arm64-v8a",
            "runtime_version": "0.1.0",
            "runtime": {
                "shared": True,
                "version": "0.1.0",
                "classifier": "cp314-arm64-v8a",
                "core_id": "hello_core",
            },
        }
        self.assertEqual(maven_artifact_id(metadata), "hello_core-cp314-arm64-v8a")
        pom = render_pom(
            metadata,
            group_id="io.example",
            artifact_id="hello_core-cp314-arm64-v8a",
            version="0.1.0",
        )
        root = ElementTree.fromstring(pom)
        ns = {"m": "http://maven.apache.org/POM/4.0.0"}
        self.assertEqual(root.findtext("m:groupId", namespaces=ns), "io.example")
        self.assertEqual(root.findtext("m:artifactId", namespaces=ns), "hello_core-cp314-arm64-v8a")
        self.assertEqual(root.findtext("m:packaging", namespaces=ns), "aar")
        dependency = root.find("m:dependencies/m:dependency", ns)
        self.assertIsNotNone(dependency)
        self.assertEqual(
            dependency.findtext("m:artifactId", namespaces=ns),
            "pymobile-runtime-cp314-arm64-v8a",
        )
        self.assertEqual(dependency.findtext("m:scope", namespaces=ns), "compile")
        self.assertIn("<pymobile.abi>arm64-v8a</pymobile.abi>", pom)
        self.assertIn("<pymobile.runtime.version>0.1.0</pymobile.runtime.version>", pom)

    def test_render_pom_for_runtime_has_no_dependency(self):
        metadata = {
            "kind": "runtime",
            "artifact_id": "pymobile-runtime",
            "name": "pymobile-runtime",
            "version": "0.1.0",
            "runtime_version": "0.1.0",
            "python_version": "3.14",
            "abi": "arm64-v8a",
            "classifier": "cp314-arm64-v8a",
        }
        pom = render_pom(
            metadata,
            group_id="io.example",
            artifact_id="pymobile-runtime-cp314-arm64-v8a",
            version="0.1.0",
        )
        self.assertNotIn("<dependencies>", pom)
        self.assertIn("<pymobile.abi>arm64-v8a</pymobile.abi>", pom)

    def test_publish_writes_maven_layout_and_checksums(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            metadata = {
                "kind": "runtime",
                "artifact_id": "pymobile-runtime",
                "name": "pymobile-runtime",
                "description": "shared runtime",
                "version": "0.1.0",
                "runtime_version": "0.1.0",
                "python_version": "3.14",
                "abi": "arm64-v8a",
                "classifier": "cp314-arm64-v8a",
            }
            aar = self._write_artifact(root, metadata)
            result = publish_artifact(
                aar,
                group_id="io.example",
                repo_dir=root / "m2",
            )
            self.assertEqual(result.artifact_id, "pymobile-runtime-cp314-arm64-v8a")
            directory = (
                root
                / "m2"
                / "io"
                / "example"
                / "pymobile-runtime-cp314-arm64-v8a"
                / "0.1.0"
            )
            self.assertTrue((directory / "pymobile-runtime-cp314-arm64-v8a-0.1.0.aar").is_file())
            self.assertTrue((directory / "pymobile-runtime-cp314-arm64-v8a-0.1.0.pom").is_file())
            for suffix in (".sha1", ".sha256", ".sha512", ".md5"):
                self.assertTrue(
                    (directory / ("pymobile-runtime-cp314-arm64-v8a-0.1.0.aar" + suffix)).is_file()
                )
            metadata_xml = (
                root / "m2" / "io" / "example" / "pymobile-runtime-cp314-arm64-v8a" / "maven-metadata.xml"
            )
            self.assertIn("<version>0.1.0</version>", metadata_xml.read_text(encoding="utf-8"))

            # Publishing a second version updates maven-metadata.xml.
            metadata2 = dict(metadata, version="0.2.0")
            aar2 = root / "artifact2.aar"
            aar2.write_bytes(b"PK\x05\x06" + b"\0" * 18)
            aar2.with_suffix(".json").write_text(json.dumps(metadata2), encoding="utf-8")
            publish_artifact(aar2, group_id="io.example", repo_dir=root / "m2")
            text = metadata_xml.read_text(encoding="utf-8")
            self.assertIn("<version>0.1.0</version>", text)
            self.assertIn("<version>0.2.0</version>", text)

    def test_publish_errors(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            aar = root / "artifact.aar"
            aar.write_bytes(b"x")
            with self.assertRaises(PublishError):
                publish_artifact(aar, repo_dir=root / "m2")
            metadata = {
                "name": "demo",
                "version": "0.1.0",
                "classifier": "cp314-arm64-v8a",
            }
            aar.with_suffix(".json").write_text(json.dumps(metadata), encoding="utf-8")
            with self.assertRaises(PublishError):
                publish_artifact(aar)
            with self.assertRaises(PublishError):
                publish_artifact(aar, remote_url="https://example.invalid/maven")


if __name__ == "__main__":
    unittest.main()

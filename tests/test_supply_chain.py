import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from droidpy.cli import main
from droidpy.supply_chain import (
    SupplyChainError,
    audit_artifact,
    audit_metadata,
    compare_versions,
    load_advisories,
    load_artifact_metadata,
    render_cyclonedx_sbom,
    render_notice,
    supply_chain_paths,
    version_matches,
    write_supply_chain,
)


def _metadata(**overrides):
    metadata = {
        "name": "demo_core",
        "version": "0.1.0",
        "artifact": "demo_core-0.1.0-android.aar",
        "sha256": "a" * 64,
        "size_bytes": 1234,
        "abis": ["arm64-v8a"],
        "python_version": "3.14",
        "runtime_version": "0.2.0",
        "runtime_engine": "droidpy",
        "min_sdk": 24,
        "namespace": "io.example.demo",
        "java_class": "DemoCore",
        "gradle_version": "9.5.0",
        "droidpy_version": "0.2.0",
        "payloads": [
            {
                "abi": "arm64-v8a",
                "payload_id": "cp314-arm64-v8a-abc123",
                "wheels": [
                    {"name": "demo_core-0.1.0-py3-none-any.whl", "sha256": "b" * 64},
                    {
                        "name": "requests-2.34.2-py3-none-any.whl",
                        "sha256": "c" * 64,
                    },
                    {
                        "name": "urllib3-2.8.1-py3-none-any.whl",
                        "sha256": "d" * 64,
                    },
                ],
            }
        ],
        "licenses": [
            {
                "name": "requests",
                "version": "2.34.2",
                "license": "Apache-2.0",
                "classifiers": ["License :: OSI Approved :: Apache Software License"],
            },
            {
                "name": "urllib3",
                "version": "2.8.1",
                "license": "MIT",
                "classifiers": [],
            },
        ],
    }
    metadata.update(overrides)
    return metadata


class SupplyChainTests(unittest.TestCase):
    def test_cyclonedx_sbom_is_deterministic_and_lists_wheels(self) -> None:
        metadata = _metadata()
        first = render_cyclonedx_sbom(metadata)
        second = render_cyclonedx_sbom(metadata)
        self.assertEqual(first, second)
        self.assertEqual(first["bomFormat"], "CycloneDX")
        self.assertEqual(first["specVersion"], "1.5")
        self.assertTrue(first["serialNumber"].startswith("urn:uuid:"))
        root = first["metadata"]["component"]
        self.assertEqual(root["name"], "demo_core")
        self.assertEqual(root["hashes"][0]["content"], "a" * 64)
        tool = first["metadata"]["tools"]["components"][0]
        self.assertEqual(tool["name"], "droidpy")

        refs = {component["bom-ref"]: component for component in first["components"]}
        self.assertIn("pkg:pypi/requests@2.34.2", refs)
        self.assertIn("pkg:pypi/urllib3@2.8.1", refs)
        self.assertIn("pkg:generic/cpython@3.14", refs)
        requests = refs["pkg:pypi/requests@2.34.2"]
        self.assertEqual(requests["licenses"][0]["license"]["name"], "Apache-2.0")
        wheel_props = [
            prop["value"]
            for prop in requests["properties"]
            if prop["name"] == "droidpy:wheel"
        ]
        self.assertEqual(
            wheel_props,
            [f"requests-2.34.2-py3-none-any.whl#sha256={'c' * 64}"],
        )
        self.assertEqual(
            first["dependencies"][0]["dependsOn"],
            sorted(refs),
        )

        # Different artifact content changes the deterministic serial number.
        changed = render_cyclonedx_sbom(_metadata(sha256="e" * 64))
        self.assertNotEqual(first["serialNumber"], changed["serialNumber"])

    def test_notice_summary_and_files(self) -> None:
        metadata = _metadata()
        notice = render_notice(metadata)
        self.assertIn("demo_core 0.1.0 NOTICE", notice)
        self.assertIn("Artifact: demo_core-0.1.0-android.aar", notice)
        self.assertIn("CPython: PSF-2.0", notice)
        self.assertIn("requests 2.34.2: Apache-2.0", notice)
        self.assertIn(
            f"wheel: requests-2.34.2-py3-none-any.whl sha256={'c' * 64}",
            notice,
        )
        self.assertIn("classifier: License :: OSI Approved :: Apache Software License", notice)
        self.assertIn("None (stdlib-only artifact).", render_notice(_metadata(licenses=[])))

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            metadata_path = root / "demo_core-0.1.0-android.json"
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
            sbom_path, notice_path = write_supply_chain(metadata, metadata_path)
            self.assertEqual(sbom_path, root / "demo_core-0.1.0-android.cdx.json")
            self.assertEqual(notice_path, root / "demo_core-0.1.0-android.NOTICE")
            parsed = json.loads(sbom_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["bomFormat"], "CycloneDX")
            self.assertIn("requests 2.34.2: Apache-2.0", notice_path.read_text(encoding="utf-8"))
            self.assertEqual(supply_chain_paths(metadata_path), (sbom_path, notice_path))

    def test_version_matching_and_advisories(self) -> None:
        self.assertLess(compare_versions("2.2.1", "2.2.2"), 0)
        self.assertLess(compare_versions("2.2.2", "2.2.10"), 0)
        self.assertEqual(compare_versions("2.2.2", "2.2.2"), 0)
        self.assertTrue(version_matches("2.2.1", "<2.2.2"))
        self.assertFalse(version_matches("2.2.2", "<2.2.2"))
        self.assertTrue(version_matches("2.0", ">=1.0,<3.0"))
        self.assertTrue(version_matches("2.0", "==2.0"))
        self.assertFalse(version_matches("2.0", "!=2.0"))
        with self.assertRaises(SupplyChainError):
            version_matches("2.0", "")

        advisories = [
            {
                "id": "TEST-1",
                "package": "urllib3",
                "affected": "<2.2.2",
                "fixed": "2.2.2",
                "summary": "old urllib3",
            }
        ]
        old = _metadata(
            licenses=[
                {"name": "urllib3", "version": "2.2.1", "license": "MIT", "classifiers": []}
            ]
        )
        findings = audit_metadata(old, advisories)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["id"], "TEST-1")
        self.assertEqual(findings[0]["fixed"], "2.2.2")
        self.assertEqual(audit_metadata(_metadata(), advisories), [])

        # The bundled starter database parses and current example pins pass.
        bundled = load_advisories()
        self.assertGreater(len(bundled), 0)
        self.assertEqual(audit_metadata(_metadata(), bundled), [])

        with tempfile.TemporaryDirectory() as name:
            bad = Path(name) / "bad.json"
            bad.write_text('{"advisories": [{"id": "x"}]}', encoding="utf-8")
            with self.assertRaises(SupplyChainError):
                load_advisories(bad)
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(SupplyChainError):
                load_advisories(bad)
            with self.assertRaises(SupplyChainError):
                load_advisories(Path(name) / "missing.json")

    def test_load_and_audit_artifact_and_cli(self) -> None:
        metadata = _metadata(
            licenses=[
                {"name": "requests", "version": "2.31.0", "license": "Apache-2.0", "classifiers": []}
            ]
        )
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            artifact = root / "demo_core-0.1.0-android.aar"
            artifact.write_bytes(b"aar-payload")
            metadata["sha256"] = hashlib.sha256(b"aar-payload").hexdigest()
            metadata_path = root / "demo_core-0.1.0-android.json"
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")

            loaded, resolved_metadata, resolved_artifact = load_artifact_metadata(artifact)
            self.assertEqual(loaded["name"], "demo_core")
            self.assertEqual(resolved_metadata, metadata_path)
            self.assertEqual(resolved_artifact, artifact)
            with self.assertRaises(SupplyChainError):
                load_artifact_metadata(root / "missing.aar")
            artifact.write_bytes(b"changed")
            with self.assertRaises(SupplyChainError):
                load_artifact_metadata(artifact)
            artifact.write_bytes(b"aar-payload")

            db = root / "advisories.json"
            db.write_text(
                json.dumps(
                    {
                        "advisories": [
                            {
                                "id": "TEST-REQ",
                                "package": "requests",
                                "affected": "<2.32.0",
                                "fixed": "2.32.0",
                                "summary": "old requests",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            result = audit_artifact(artifact, db)
            self.assertEqual([item["id"] for item in result["findings"]], ["TEST-REQ"])

            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["sbom", str(artifact)])
            self.assertEqual(code, 0)
            self.assertTrue((root / "demo_core-0.1.0-android.cdx.json").is_file())
            self.assertTrue((root / "demo_core-0.1.0-android.NOTICE").is_file())
            self.assertIn("SBOM:", buffer.getvalue())

            buffer = io.StringIO()
            with contextlib.redirect_stderr(io.StringIO()):
                with contextlib.redirect_stdout(buffer):
                    code = main(["audit", str(artifact), "--advisory-db", str(db)])
            self.assertEqual(code, 1)
            self.assertIn("TEST-REQ", buffer.getvalue())
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(
                    ["audit", str(artifact), "--advisory-db", str(db), "--json"]
                )
            self.assertEqual(code, 1)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["findings"][0]["id"], "TEST-REQ")


if __name__ == "__main__":
    unittest.main()

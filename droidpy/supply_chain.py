"""SBOM, license summary and offline advisory checks for droidpy artifacts."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from .checksums import sha256_file

DEFAULT_ADVISORY_DB = Path(__file__).with_name("advisories.json")
RUNTIME_BUNDLED_COMPONENTS = (
    ("OpenSSL 3.x", "Apache-2.0"),
    ("SQLite 3.x", "public domain"),
    ("zlib", "zlib License"),
    ("expat", "MIT"),
    ("bzip2", "BSD-style"),
    ("XZ Utils / liblzma", "public domain / 0BSD"),
    ("Zstandard", "BSD-3-Clause"),
)


class SupplyChainError(Exception):
    """Raised when SBOM/notice generation or advisory checking fails."""


def _normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", str(name)).lower()


def _wheel_lookup(metadata: dict) -> dict[tuple[str, str], list[tuple[str, str]]]:
    lookup: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for payload in metadata.get("payloads") or []:
        for wheel in payload.get("wheels") or []:
            filename = str(wheel.get("name") or "")
            digest = str(wheel.get("sha256") or "")
            if not filename.endswith(".whl"):
                continue
            parts = filename[:-4].split("-")
            if len(parts) < 5:
                continue
            key = (_normalize_name(parts[0]), parts[1])
            lookup.setdefault(key, []).append((filename, digest))
    for entries in lookup.values():
        entries.sort()
    return lookup


def _license_rows(metadata: dict) -> list[dict]:
    rows = []
    for row in metadata.get("licenses") or []:
        if not isinstance(row, dict):
            continue
        rows.append(
            {
                "name": str(row.get("name") or ""),
                "version": str(row.get("version") or ""),
                "license": str(row.get("license") or "UNKNOWN"),
                "classifiers": sorted(str(item) for item in row.get("classifiers") or []),
            }
        )
    rows.sort(key=lambda row: (_normalize_name(row["name"]), row["version"], row["license"]))
    return rows


def render_cyclonedx_sbom(metadata: dict) -> dict:
    """Return a deterministic CycloneDX 1.5 JSON object for one artifact."""
    name = str(metadata.get("name") or metadata.get("artifact_id") or "droidpy-artifact")
    version = str(metadata.get("version") or "")
    digest = str(metadata.get("sha256") or "")
    root_ref = f"pkg:generic/{_normalize_name(name)}@{version}"
    serial = "urn:uuid:" + str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"droidpy:{name}:{version}:{digest}",
        )
    )

    root_properties: list[dict] = []

    def add_property(properties: list[dict], key: str, value: Any) -> None:
        if value is None or value == "" or value == []:
            return
        properties.append({"name": key, "value": str(value)})

    for key, field in (
        ("droidpy:kind", "kind"),
        ("droidpy:artifact", "artifact"),
        ("droidpy:abi", "abi"),
        ("droidpy:abis", "abis"),
        ("droidpy:python_version", "python_version"),
        ("droidpy:runtime_version", "runtime_version"),
        ("droidpy:runtime_engine", "runtime_engine"),
        ("droidpy:min_sdk", "min_sdk"),
        ("droidpy:namespace", "namespace"),
        ("droidpy:java_class", "java_class"),
        ("droidpy:gradle_version", "gradle_version"),
    ):
        value = metadata.get(field)
        if isinstance(value, list):
            value = ",".join(str(item) for item in value)
        add_property(root_properties, key, value)
    add_property(root_properties, "droidpy:sha256", digest)
    if metadata.get("size_bytes") is not None:
        add_property(root_properties, "droidpy:size_bytes", metadata["size_bytes"])
    payload_ids = [
        str(payload.get("payload_id") or "")
        for payload in metadata.get("payloads") or []
        if isinstance(payload, dict)
    ]
    for payload_id in payload_ids:
        add_property(root_properties, "droidpy:payload_id", payload_id)

    root_component: dict[str, Any] = {
        "type": "library",
        "bom-ref": root_ref,
        "name": name,
        "version": version,
        "properties": root_properties,
    }
    if digest:
        root_component["hashes"] = [{"alg": "SHA-256", "content": digest}]

    components: list[dict] = []
    python_version = str(metadata.get("python_version") or "")
    if python_version:
        components.append(
            {
                "type": "framework",
                "bom-ref": f"pkg:generic/cpython@{python_version}",
                "name": "CPython",
                "version": python_version,
                "licenses": [{"license": {"name": "PSF-2.0"}}],
                "properties": [
                    {"name": "droidpy:component", "value": "cpython-runtime"}
                ],
            }
        )

    lookup = _wheel_lookup(metadata)
    for row in _license_rows(metadata):
        normalized = _normalize_name(row["name"])
        ref = f"pkg:pypi/{normalized}@{row['version']}"
        component_properties = [
            {
                "name": "droidpy:license",
                "value": f"{row['name']} {row['version']}: {row['license']}",
            }
        ]
        for classifier in row["classifiers"]:
            component_properties.append(
                {"name": "droidpy:license_classifier", "value": classifier}
            )
        wheels = lookup.get((normalized, row["version"]), [])
        for filename, wheel_digest in wheels:
            component_properties.append(
                {
                    "name": "droidpy:wheel",
                    "value": f"{filename}#sha256={wheel_digest}",
                }
            )
        components.append(
            {
                "type": "library",
                "bom-ref": ref,
                "name": row["name"],
                "version": row["version"],
                "purl": f"pkg:pypi/{normalized}@{row['version']}",
                "licenses": [{"license": {"name": row["license"]}}],
                "properties": component_properties,
            }
        )
    components.sort(key=lambda component: component["bom-ref"])

    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": serial,
        "version": 1,
        "metadata": {
            "tools": {
                "components": [
                    {
                        "type": "application",
                        "name": "droidpy",
                        "version": __version__,
                        "licenses": [{"license": {"name": "MIT"}}],
                    }
                ]
            },
            "component": root_component,
        },
        "components": components,
        "dependencies": [
            {
                "ref": root_ref,
                "dependsOn": [component["bom-ref"] for component in components],
            }
        ],
    }


def render_notice(metadata: dict) -> str:
    """Return a deterministic license/NOTICE summary for one artifact."""
    name = str(metadata.get("name") or metadata.get("artifact_id") or "droidpy-artifact")
    version = str(metadata.get("version") or "")
    title = f"{name} {version} NOTICE".strip()
    lines = [title, "=" * len(title), ""]
    lines.append(f"Artifact: {metadata.get('artifact') or '(not recorded)'}")
    if metadata.get("sha256"):
        lines.append(f"SHA-256: {metadata['sha256']}")
    if metadata.get("size_bytes") is not None:
        lines.append(f"Size: {metadata['size_bytes']} bytes")
    if metadata.get("abis"):
        lines.append(f"ABIs: {', '.join(str(item) for item in metadata['abis'])}")
    if metadata.get("python_version"):
        lines.append(f"Python: {metadata['python_version']}")
    if metadata.get("runtime_version"):
        lines.append(f"Runtime version: {metadata['runtime_version']}")
    lines.append(f"droidpy: {metadata.get('droidpy_version') or __version__} (MIT)")
    payload_ids = [
        str(payload.get("payload_id") or "")
        for payload in metadata.get("payloads") or []
        if isinstance(payload, dict)
    ]
    if payload_ids:
        lines.append(f"Payloads: {', '.join(payload_ids)}")
    lines.extend(["", "Runtime components:", "  CPython: PSF-2.0"])
    for component, license_name in RUNTIME_BUNDLED_COMPONENTS:
        lines.append(f"  {component}: {license_name} (bundled in runtime libraries)")

    lines.extend(["", "Selected third-party Python wheels:"])
    rows = _license_rows(metadata)
    lookup = _wheel_lookup(metadata)
    if not rows:
        lines.append("  None (stdlib-only artifact).")
    for row in rows:
        lines.append(f"  {row['name']} {row['version']}: {row['license']}")
        for classifier in row["classifiers"]:
            lines.append(f"    classifier: {classifier}")
        for filename, digest in lookup.get(
            (_normalize_name(row["name"]), row["version"]), []
        ):
            lines.append(f"    wheel: {filename} sha256={digest}")
    lines.extend(
        [
            "",
            "Full license texts are carried inside the packaged wheels and the",
            "CPython distribution; see the repository NOTICE for the standing",
            "runtime component notices.",
            "",
        ]
    )
    return "\n".join(lines)


def supply_chain_paths(metadata_path: str | Path) -> tuple[Path, Path]:
    path = Path(metadata_path)
    return (
        path.with_name(path.stem + ".cdx.json"),
        path.with_name(path.stem + ".NOTICE"),
    )


def write_supply_chain(metadata: dict, metadata_path: str | Path) -> tuple[Path, Path]:
    sbom_path, notice_path = supply_chain_paths(metadata_path)
    sbom_path.write_text(
        json.dumps(render_cyclonedx_sbom(metadata), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    notice_path.write_text(render_notice(metadata), encoding="utf-8")
    return sbom_path, notice_path


def load_artifact_metadata(path: str | Path) -> tuple[dict, Path, Path | None]:
    """Load metadata from a metadata JSON or an AAR's sidecar JSON."""
    source = Path(path).expanduser()
    artifact: Path | None = None
    if source.suffix.lower() == ".json":
        metadata_path = source
    elif source.suffix.lower() == ".aar":
        artifact = source
        metadata_path = source.with_name(source.stem + ".json")
    else:
        raise SupplyChainError(
            f"expected an .aar or metadata .json file, got: {source}"
        )
    if not metadata_path.is_file():
        raise SupplyChainError(f"metadata sidecar not found: {metadata_path}")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SupplyChainError(f"invalid metadata {metadata_path}: {exc}") from exc
    if not isinstance(metadata, dict):
        raise SupplyChainError(f"metadata is not a JSON object: {metadata_path}")
    if artifact is not None:
        if not artifact.is_file():
            raise SupplyChainError(f"artifact not found: {artifact}")
        expected = metadata.get("sha256")
        if expected:
            actual = sha256_file(artifact)
            if actual != expected:
                raise SupplyChainError(
                    f"artifact sha256 mismatch for {artifact}: metadata {expected}, file {actual}"
                )
    return metadata, metadata_path, artifact


def _version_key(version: str) -> tuple[tuple[int, Any], ...]:
    cleaned = str(version).strip().lower()
    if cleaned.startswith("v"):
        cleaned = cleaned[1:]
    parts = re.findall(r"\d+|[a-z]+", cleaned)
    if not parts:
        raise SupplyChainError(f"invalid version: {version!r}")
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part) for part in parts
    )


def compare_versions(left: str, right: str) -> int:
    left_key = _version_key(left)
    right_key = _version_key(right)
    if left_key < right_key:
        return -1
    if left_key > right_key:
        return 1
    return 0


def version_matches(version: str, spec: str) -> bool:
    """Match a version against comma-separated shell-style comparators."""
    clauses = [clause.strip() for clause in str(spec).split(",") if clause.strip()]
    if not clauses:
        raise SupplyChainError(f"empty version specifier: {spec!r}")
    for clause in clauses:
        operator = "=="
        value = clause
        for candidate in (">=", "<=", "==", "!=", ">", "<"):
            if clause.startswith(candidate):
                operator = candidate
                value = clause[len(candidate):].strip()
                break
        if not value:
            raise SupplyChainError(f"invalid version clause: {clause!r}")
        comparison = compare_versions(version, value)
        if operator == "<" and not comparison < 0:
            return False
        if operator == "<=" and not comparison <= 0:
            return False
        if operator == ">" and not comparison > 0:
            return False
        if operator == ">=" and not comparison >= 0:
            return False
        if operator == "==" and comparison != 0:
            return False
        if operator == "!=" and comparison == 0:
            return False
    return True


def load_advisories(path: str | Path | None = None) -> list[dict]:
    db_path = Path(path).expanduser() if path else DEFAULT_ADVISORY_DB
    if not db_path.is_file():
        raise SupplyChainError(f"advisory database not found: {db_path}")
    try:
        payload = json.loads(db_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SupplyChainError(f"invalid advisory database {db_path}: {exc}") from exc
    entries = payload.get("advisories") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        raise SupplyChainError(f"advisory database has no advisories list: {db_path}")
    advisories: list[dict] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise SupplyChainError(f"advisory #{index} is not an object")
        for field in ("id", "package", "affected"):
            if not isinstance(entry.get(field), str) or not entry[field].strip():
                raise SupplyChainError(
                    f"advisory #{index} is missing string field {field!r}"
                )
        advisories.append(dict(entry))
    return advisories


def audit_metadata(
    metadata: dict, advisories: Iterable[dict]
) -> list[dict]:
    """Return advisory matches for the selected wheels recorded in metadata."""
    packages = [
        (row["name"], row["version"])
        for row in _license_rows(metadata)
        if row["name"] and row["version"]
    ]
    findings: list[dict] = []
    for advisory in advisories:
        advisory_name = _normalize_name(str(advisory["package"]))
        affected = str(advisory["affected"])
        for package_name, package_version in packages:
            if _normalize_name(package_name) != advisory_name:
                continue
            if version_matches(package_version, affected):
                fixed = str(advisory.get("fixed") or "")
                findings.append(
                    {
                        "id": str(advisory["id"]),
                        "package": package_name,
                        "version": package_version,
                        "affected": affected,
                        "fixed": fixed,
                        "summary": str(advisory.get("summary") or ""),
                        "url": str(advisory.get("url") or ""),
                    }
                )
    findings.sort(
        key=lambda item: (
            item["id"],
            _normalize_name(item["package"]),
            item["version"],
        )
    )
    return findings


def audit_artifact(
    path: str | Path, advisory_db: str | Path | None = None
) -> dict:
    metadata, _, _ = load_artifact_metadata(path)
    advisories = load_advisories(advisory_db)
    findings = audit_metadata(metadata, advisories)
    return {
        "artifact": str(path),
        "name": metadata.get("name"),
        "version": metadata.get("version"),
        "packages": len(_license_rows(metadata)),
        "advisoryDbEntries": len(advisories),
        "findings": findings,
    }


__all__ = [
    "DEFAULT_ADVISORY_DB",
    "RUNTIME_BUNDLED_COMPONENTS",
    "SupplyChainError",
    "audit_artifact",
    "audit_metadata",
    "compare_versions",
    "load_advisories",
    "load_artifact_metadata",
    "render_cyclonedx_sbom",
    "render_notice",
    "supply_chain_paths",
    "version_matches",
    "write_supply_chain",
]

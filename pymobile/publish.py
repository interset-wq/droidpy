"""Publish pymobile runtime and feature AARs to Maven repositories (M5)."""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

DEFAULT_GROUP_ID = "io.github.intersetwq.pymobile"


class PublishError(Exception):
    """Raised when an artifact cannot be published."""


@dataclass(frozen=True)
class PublishedArtifact:
    group_id: str
    artifact_id: str
    version: str
    files: tuple[Path, ...]
    local_dir: Path | None = None
    remote_url: str | None = None


def _load_metadata(aar: Path, metadata_path: Path | None) -> dict:
    path = metadata_path or aar.with_suffix(".json")
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PublishError(f"invalid metadata {path}: {exc}") from exc
    raise PublishError(
        f"metadata sidecar not found for {aar} (expected {path}); build it with pymobile first"
    )


def maven_artifact_id(metadata: dict) -> str:
    base = str(metadata.get("artifact_id") or metadata.get("name") or "").strip()
    if not base:
        raise PublishError("metadata has no artifact name")
    classifier = metadata.get("classifier")
    if classifier:
        return f"{base}-{classifier}"
    return base


def _runtime_dependency(metadata: dict, group_id: str) -> tuple[str, str, str] | None:
    runtime = metadata.get("runtime")
    if not runtime:
        return None
    version = str(runtime.get("version") or metadata.get("runtime_version") or "")
    classifier = str(runtime.get("classifier") or metadata.get("classifier") or "")
    if not version:
        raise PublishError("feature metadata has no runtime version")
    artifact = f"pymobile-runtime-{classifier}" if classifier else "pymobile-runtime"
    return group_id, artifact, version


def render_pom(
    metadata: dict,
    *,
    group_id: str,
    artifact_id: str,
    version: str,
) -> str:
    name = escape(str(metadata.get("name") or artifact_id))
    description = escape(str(metadata.get("description") or ""))
    properties = [
        ("pymobile.python.version", metadata.get("python_version")),
        ("pymobile.abi", metadata.get("abi") or ",".join(metadata.get("abis") or [])),
        ("pymobile.classifier", metadata.get("classifier")),
        ("pymobile.runtime.version", metadata.get("runtime_version")),
    ]
    props_xml = "\n".join(
        f"    <{key}>{escape(str(value))}</{key}>"
        for key, value in properties
        if value
    )
    dependency = _runtime_dependency(metadata, group_id)
    deps_xml = ""
    if dependency is not None:
        dep_group, dep_artifact, dep_version = dependency
        deps_xml = f"""\
  <dependencies>
    <dependency>
      <groupId>{escape(dep_group)}</groupId>
      <artifactId>{escape(dep_artifact)}</artifactId>
      <version>{escape(dep_version)}</version>
      <type>aar</type>
      <scope>compile</scope>
    </dependency>
  </dependencies>
"""
    return f"""\
<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 https://maven.apache.org/xsd/maven-4.0.0.xsd">
  <modelVersion>4.0.0</modelVersion>
  <groupId>{escape(group_id)}</groupId>
  <artifactId>{escape(artifact_id)}</artifactId>
  <version>{escape(version)}</version>
  <packaging>aar</packaging>
  <name>{name}</name>
  <description>{description}</description>
  <properties>
{props_xml}
  </properties>
{deps_xml}</project>
"""


def _sha(path: Path, algorithm: str) -> str:
    digest = hashlib.new(algorithm)
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _checksums(path: Path) -> list[Path]:
    written: list[Path] = []
    for algorithm, suffix in (("sha512", ".sha512"), ("sha256", ".sha256"), ("sha1", ".sha1"), ("md5", ".md5")):
        target = Path(str(path) + suffix)
        target.write_text(_sha(path, algorithm) + "\n", encoding="ascii")
        written.append(target)
    return written


def _sign_file(path: Path, gpg_key: str) -> Path:
    gpg = shutil.which("gpg")
    if gpg is None:
        raise PublishError("gpg is required for signing but was not found on PATH")
    signature = Path(str(path) + ".asc")
    result = subprocess.run(
        [gpg, "--batch", "--yes", "--local-user", gpg_key, "--detach-sign", "--armor", "--output", str(signature), str(path)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise PublishError(f"gpg signing failed for {path.name}: {result.stderr.strip()}")
    return signature


def _put_file(url: str, path: Path, username: str, password: str) -> None:
    request = urllib.request.Request(url, data=path.read_bytes(), method="PUT")
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request.add_header("Authorization", f"Basic {token}")
    request.add_header("Content-Type", "application/octet-stream")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        raise PublishError(f"PUT {url} failed: HTTP {exc.code} {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise PublishError(f"PUT {url} failed: {exc.reason}") from exc
    if status not in (200, 201, 204):
        raise PublishError(f"PUT {url} returned HTTP {status}")


def _update_metadata_xml(directory: Path, group_id: str, artifact_id: str, version: str) -> None:
    versions: list[str] = [version]
    existing = directory / "maven-metadata.xml"
    if existing.is_file():
        text = existing.read_text(encoding="utf-8", errors="ignore")
        for candidate in _extract_versions(text):
            if candidate not in versions:
                versions.append(candidate)
    versions.sort()
    latest = versions[-1]
    body = "\n".join(f"      <version>{escape(item)}</version>" for item in versions)
    existing.write_text(
        f"""\
<?xml version="1.0" encoding="UTF-8"?>
<metadata>
  <groupId>{escape(group_id)}</groupId>
  <artifactId>{escape(artifact_id)}</artifactId>
  <versioning>
    <latest>{escape(latest)}</latest>
    <release>{escape(latest)}</release>
    <versions>
{body}
    </versions>
  </versioning>
</metadata>
""",
        encoding="utf-8",
    )


def _extract_versions(text: str) -> list[str]:
    from xml.etree import ElementTree

    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError:
        return []
    values: list[str] = []
    for node in root.iter():
        if node.tag.endswith("version") and node.text:
            values.append(node.text.strip())
    return values


def publish_artifact(
    aar: str | Path,
    *,
    group_id: str = DEFAULT_GROUP_ID,
    artifact_id: str | None = None,
    version: str | None = None,
    metadata_path: str | Path | None = None,
    repo_dir: str | Path | None = None,
    remote_url: str | None = None,
    username: str | None = None,
    password: str | None = None,
    gpg_key: str | None = None,
) -> PublishedArtifact:
    artifact_path = Path(aar).expanduser().resolve()
    if not artifact_path.is_file():
        raise PublishError(f"AAR not found: {artifact_path}")
    metadata = _load_metadata(artifact_path, Path(metadata_path).expanduser().resolve() if metadata_path else None)
    resolved_version = version or str(metadata.get("version") or "")
    if not resolved_version:
        raise PublishError("metadata has no version")
    resolved_artifact = artifact_id or maven_artifact_id(metadata)
    if not resolved_artifact:
        raise PublishError("no artifact id available")
    if not repo_dir and not remote_url:
        raise PublishError("one of --repo-dir or --url is required")
    if remote_url and (not username or not password):
        raise PublishError("--url requires --username and --password")

    pom = render_pom(
        metadata,
        group_id=group_id,
        artifact_id=resolved_artifact,
        version=resolved_version,
    )
    aar_name = f"{resolved_artifact}-{resolved_version}.aar"
    pom_name = f"{resolved_artifact}-{resolved_version}.pom"
    relative_dir = Path(*group_id.split(".")) / resolved_artifact / resolved_version
    staging = (
        Path(repo_dir).expanduser().resolve()
        if repo_dir
        else Path.cwd() / ".pymobile-publish" / resolved_artifact / resolved_version
    )
    target_dir = staging / relative_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    target_aar = target_dir / aar_name
    target_pom = target_dir / pom_name
    shutil.copy2(artifact_path, target_aar)
    target_pom.write_text(pom, encoding="utf-8")
    files = [target_aar, target_pom]
    if gpg_key:
        files.append(_sign_file(target_aar, gpg_key))
        files.append(_sign_file(target_pom, gpg_key))
    for file in list(files):
        files.extend(_checksums(file))
    metadata_dir = staging / Path(*group_id.split(".")) / resolved_artifact
    _update_metadata_xml(metadata_dir, group_id, resolved_artifact, resolved_version)

    result_files = tuple(target_dir / item.name for item in files)
    if remote_url:
        base = remote_url.rstrip("/")
        for file in result_files:
            file_url = f"{base}/{relative_dir.as_posix()}/{file.name}"
            _put_file(file_url, file, username or "", password or "")
        metadata_url = f"{base}/{(Path(*group_id.split('.')) / resolved_artifact).as_posix()}/maven-metadata.xml"
        _put_file(metadata_url, metadata_dir / "maven-metadata.xml", username or "", password or "")
    return PublishedArtifact(
        group_id=group_id,
        artifact_id=resolved_artifact,
        version=resolved_version,
        files=result_files,
        local_dir=target_dir if repo_dir else None,
        remote_url=remote_url.rstrip("/") if remote_url else None,
    )

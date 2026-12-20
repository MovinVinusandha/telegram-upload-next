"""Validate release identity and the contents of the distribution archives."""

import re
import sys
import tarfile
import tomllib
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def check_metadata(data, project):
    metadata = BytesParser().parsebytes(data)
    require(metadata["Name"] == project["name"], "Unexpected distribution name")
    require(metadata["Version"] == project["version"], "Unexpected distribution version")
    require(metadata["License-Expression"] == "MIT", "Missing MIT license metadata")


def check_artifacts(directory, project):
    name = project["name"].replace("-", "_")
    prefix = f"{name}-{project['version']}"
    license_text = Path("LICENSE").read_bytes()
    package_files = list(Path("telegram_upload").rglob("*.py"))

    with ZipFile(directory / f"{prefix}-py3-none-any.whl") as wheel:
        metadata_dir = f"{prefix}.dist-info"
        check_metadata(wheel.read(f"{metadata_dir}/METADATA"), project)
        require(wheel.read(f"{metadata_dir}/licenses/LICENSE") == license_text, "Incorrect wheel license")
        for path in package_files:
            require(wheel.read(path.as_posix()) == path.read_bytes(), f"Incorrect wheel resource: {path}")

    with tarfile.open(directory / f"{prefix}.tar.gz") as sdist:
        check_metadata(sdist.extractfile(f"{prefix}/PKG-INFO").read(), project)
        paths = package_files + [
            Path(name) for name in ("LICENSE", "AUTHORS.md", "README.md", "CHANGELOG.md", "pyproject.toml", "uv.lock")
        ]
        for path in paths:
            require(
                sdist.extractfile(f"{prefix}/{path.as_posix()}").read() == path.read_bytes(),
                f"Incorrect source resource: {path}",
            )
        for member in sdist.getmembers():
            require(
                not re.search(r"(^|/)(\.env[^/]*|\.git|__pycache__)(/|$)|\.session(?:[.-]|$)", member.name),
                f"Unexpected file in source distribution: {member.name}",
            )


project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
require(project["name"] == "telegram-upload-next", "Only the independent distribution may be published")

mode, value = sys.argv[1:]
if mode == "tag":
    version = re.fullmatch(
        r"v((?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2})(?:-(alpha|beta|rc)\.([1-9][0-9]*))?",
        value,
    )
    require(version, f"Unsupported release tag: {value}")
    base, kind, number = version.groups()
    suffix = {"alpha": "a", "beta": "b", "rc": "rc"}[kind] + number if kind else ""
    require(project["version"] == base + suffix, f"{value} does not match package version {project['version']}")
    changelog = Path("CHANGELOG.md").read_text(encoding="utf-8")
    heading = rf"^### \[{re.escape(value[1:])}\] - \d{{4}}-\d{{2}}-\d{{2}}\n"
    section = re.split(heading, changelog, maxsplit=1, flags=re.MULTILINE)
    require(len(section) == 2, f"Missing dated changelog entry for {value}")
    notes = re.split(r"^(?:### |## |---$)", section[1], maxsplit=1, flags=re.MULTILINE)[0].strip()
    require(notes, f"Empty changelog entry for {value}")
    print(notes)
elif mode == "artifacts":
    check_artifacts(Path(value), project)
else:
    raise SystemExit(f"Unknown check: {mode}")

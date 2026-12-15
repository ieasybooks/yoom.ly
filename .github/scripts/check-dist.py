"""Check the two artifacts before offline tests and PyPI Trusted Publishing."""

import json
import sys
import tarfile
import zipfile
from email.parser import BytesHeaderParser
from pathlib import Path

import tomllib

project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
version = project["version"]
released = json.loads(Path(".release-please-manifest.json").read_text())["."]
if len(sys.argv) == 2:
    if sys.argv[1] != f"v{version}" or released != version:
        raise SystemExit("The tag, manifest and package version must agree")
elif len(sys.argv) != 1 or released not in (version, "0.0.0"):
    raise SystemExit("Unexpected version in the release manifest")


def check(metadata):
    message = BytesHeaderParser().parsebytes(metadata)
    if message["Name"] != "yoomly" or message["Version"] != version:
        raise SystemExit("Unexpected package name or version in distribution")


dist = Path("dist")
stem = f"yoomly-{version}"
wheel = dist / f"{stem}-py3-none-any.whl"
source = dist / f"{stem}.tar.gz"
if set(dist.iterdir()) != {wheel, source}:
    raise SystemExit(f"Expected exactly one wheel and one source archive for {stem}")
with zipfile.ZipFile(wheel) as archive:
    check(archive.read(f"{stem}.dist-info/METADATA"))
with tarfile.open(source) as archive:
    check(archive.extractfile(f"{stem}/PKG-INFO").read())
print(f"Verified both distributions for {stem}")

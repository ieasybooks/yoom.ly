"""Versioned runtime-model bundle loading and integrity checks.

The repository keeps one canonical runtime bundle under ``yoomly/resources``.
Both an editable checkout and an installed wheel therefore resolve the same
files without relying on the current working directory or repository layout.

"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, TextIO

BUNDLE_SCHEMA_VERSION = 1
ENGINE_SCHEMA_VERSION = 1
DEFAULT_BUNDLE_DIR = Path(__file__).resolve().with_name("resources")
IN_PROGRESS_MARKER = ".in-progress"
REQUIRED_RESOURCES = {
    "lexicon": "lexicon.jsonl",
    "lexicon_sqlite": "lexicon.sqlite3",
    "rules_core": "rules_core.json",
    "rules_name": "rules_name.json",
    "seat_rules": "seat_rules.json",
    "rank_weights": "rank_weights.json",
    "mlp_ranker": "mlp_ranker.json",
}
BASE_RESOURCE_KEYS = frozenset(REQUIRED_RESOURCES) - {"mlp_ranker"}


class ModelBundleError(RuntimeError):
    """Raised when a runtime bundle is absent, damaged, or incompatible."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_manifest_structure(
    manifest: Any,
    *,
    require_mlp: bool,
    require_sqlite: bool = True,
) -> set[str]:
    if not isinstance(manifest, dict):
        raise ModelBundleError("model bundle manifest must be a JSON object")
    if manifest.get("schema_version") != BUNDLE_SCHEMA_VERSION:
        raise ModelBundleError(
            "unsupported model bundle schema: "
            f"{manifest.get('schema_version')!r}; expected {BUNDLE_SCHEMA_VERSION}"
        )
    if manifest.get("engine_schema") != ENGINE_SCHEMA_VERSION:
        raise ModelBundleError(
            "incompatible engine schema: "
            f"{manifest.get('engine_schema')!r}; expected {ENGINE_SCHEMA_VERSION}"
        )
    if (
        not isinstance(manifest.get("bundle_version"), str)
        or not manifest["bundle_version"]
    ):
        raise ModelBundleError("model bundle manifest has no bundle version")

    files = manifest.get("files")
    if not isinstance(files, dict):
        raise ModelBundleError("model bundle manifest has no files mapping")

    required_keys = set(BASE_RESOURCE_KEYS)
    if not require_sqlite:
        required_keys.discard("lexicon_sqlite")
    if require_mlp:
        required_keys.add("mlp_ranker")
    for key in sorted(required_keys):
        expected_name = REQUIRED_RESOURCES[key]
        entry = files.get(key)
        if not isinstance(entry, dict):
            raise ModelBundleError(f"model bundle is missing required resource {key!r}")
        if entry.get("path") != expected_name:
            raise ModelBundleError(
                f"unexpected path for resource {key!r}: {entry.get('path')!r}"
            )
        if entry.get("schema_version") != 1:
            raise ModelBundleError(
                f"unsupported schema for resource {key!r}: "
                f"{entry.get('schema_version')!r}"
            )
    return required_keys


@dataclass(frozen=True)
class ModelBundle:
    """A validated set of mutually compatible engine resources."""

    root: Path
    manifest: Mapping[str, Any]

    @classmethod
    def load(
        cls,
        root: str | Path | None = None,
        *,
        require_mlp: bool = True,
        require_sqlite: bool = True,
        allow_stale: bool = False,
        verify_hashes: bool = False,
    ) -> "ModelBundle":
        bundle_root = Path(root or DEFAULT_BUNDLE_DIR).expanduser().resolve()
        manifest_path = bundle_root / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ModelBundleError(
                f"model bundle manifest not found: {manifest_path}"
            ) from exc
        except json.JSONDecodeError as exc:
            raise ModelBundleError(
                f"model bundle manifest is not valid JSON: {manifest_path}"
            ) from exc

        bundle = cls(bundle_root, manifest)
        bundle.validate(
            require_mlp=require_mlp,
            require_sqlite=require_sqlite,
            allow_stale=allow_stale,
            verify_hashes=verify_hashes,
        )
        return bundle

    def path(self, key: str) -> Path:
        try:
            relative = self.manifest["files"][key]["path"]
        except (KeyError, TypeError) as exc:
            raise ModelBundleError(
                f"model bundle has no resource named {key!r}"
            ) from exc

        path = (self.root / relative).resolve()
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise ModelBundleError(
                f"model bundle resource escapes its root: {relative!r}"
            ) from exc
        return path

    def open_text(self, key: str) -> TextIO:
        return self.path(key).open(encoding="utf-8")

    def read_json(self, key: str) -> Any:
        try:
            with self.open_text(key) as stream:
                return json.load(stream)
        except json.JSONDecodeError as exc:
            raise ModelBundleError(
                f"model bundle resource is not valid JSON: {self.path(key)}"
            ) from exc

    def resource_sha256(self, key: str) -> str:
        """Hash the current bytes of one validated bundle resource."""

        return _sha256(self.path(key))

    def expected_sha256(self, key: str) -> str:
        """Return a well-formed SHA-256 recorded for a bundle resource."""

        try:
            value = self.manifest["files"][key].get("sha256")
        except (KeyError, TypeError) as exc:
            raise ModelBundleError(
                f"model bundle has no resource named {key!r}"
            ) from exc
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(character not in "0123456789abcdef" for character in value)
        ):
            raise ModelBundleError(
                f"model bundle resource {key!r} has no valid SHA-256"
            )
        return value

    def validate(
        self,
        *,
        require_mlp: bool = True,
        require_sqlite: bool = True,
        allow_stale: bool = False,
        verify_hashes: bool = False,
    ) -> None:
        if allow_stale and verify_hashes:
            raise ModelBundleError(
                "cannot verify hashes while allowing a stale manifest"
            )
        marker = self.root / IN_PROGRESS_MARKER
        if marker.exists() and not allow_stale:
            raise ModelBundleError(f"incomplete model bundle: {marker}")
        required_keys = _validate_manifest_structure(
            self.manifest,
            require_mlp=require_mlp,
            require_sqlite=require_sqlite,
        )
        files = self.manifest["files"]
        for key in sorted(required_keys):
            entry = files[key]
            path = self.path(key)
            if not path.is_file():
                raise ModelBundleError(f"model bundle resource not found: {path}")
            if allow_stale:
                continue
            actual_size = path.stat().st_size
            if entry.get("size") != actual_size:
                raise ModelBundleError(
                    f"size mismatch for {path.name}: expected {entry.get('size')}, "
                    f"found {actual_size}"
                )
            if verify_hashes:
                actual_hash = _sha256(path)
                if entry.get("sha256") != actual_hash:
                    raise ModelBundleError(
                        f"SHA-256 mismatch for {path.name}: expected "
                        f"{entry.get('sha256')}, found {actual_hash}"
                    )

"""Strict loaders for bundle-bound exact-memory runtime artifacts.

The runtime does not accept a bare SQLite path or caller-selected mixture
weights.  A canonical configuration artifact binds the B1-evaluated policy
provenance, exact database bytes, and production model bundle on which the
policy was tested.  The accepted artifact is packaged as the default runtime
overlay, while callers may still provide another fully bound config as an
advanced override.  Any mismatch fails while the engine starts.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .bundle import ModelBundle, ModelBundleError
from .exact_memory import (
    EXACT_MEMORY_CANDIDATE_LIMIT,
    EXACT_MEMORY_SCHEMA_VERSION,
    ExactMemoryError,
    ExactMemoryStore,
)
from .exact_memory_policy import (
    RANK_DECAY,
    TEMPORAL_V1_POLICY,
    TEMPORAL_V1_REPORT_SHA256,
    ExactMemoryPolicy,
)
from .normalization import NORMALIZATION_VERSION

EXACT_MEMORY_CONFIG_SCHEMA_VERSION = 1
EXACT_MEMORY_CONFIG_ARTIFACT = "exact_memory_runtime_config"
EXACT_MEMORY_DATABASE_NAME = "exact-memory.sqlite3"
DEFAULT_EXACT_MEMORY_PROFILE_DIRECTORY = "exact-memory-v1"
DEFAULT_EXACT_MEMORY_CONFIG_NAME = "config.json"
DEFAULT_EXACT_MEMORY_CONFIG_SHA256 = (
    "50eaf3a0746c6bb6c8ed6323cf77d6175beeb6ad90922b4127f20ccecc7e7550"
)
DEFAULT_EXACT_MEMORY_ARTIFACT_SHA256 = (
    "0e247bd5a77a8b9da1fc150c774f6770d3c741e30067191b14e395471ccad72e"
)
DEFAULT_EXACT_MEMORY_TRANSFER_REPORT_ARTIFACT_SHA256 = (
    "90522f5faebfe547cc8e98c4f7d6010d8bc65857456351370f0f857c43a256e5"
)

_TOP_LEVEL_KEYS = frozenset(
    {"artifact", "artifact_sha256", "bundle", "database", "policy", "schema_version"}
)
_BUNDLE_KEYS = frozenset({"bundle_version", "manifest_sha256", "mlp_ranker_sha256"})
_DATABASE_KEYS = frozenset(
    {
        "candidate_count",
        "candidate_limit",
        "conflict_count",
        "normalization_version",
        "observation_count",
        "path",
        "query_count",
        "schema_version",
        "sha256",
        "size",
    }
)
_POLICY_KEYS = frozenset(
    {
        "lambda0",
        "lambda1",
        "lambda2",
        "name",
        "rank_decay",
        "report_artifact_sha256",
    }
)


class ExactMemoryConfigError(RuntimeError):
    """The exact-memory runtime configuration is invalid or incompatible."""


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError) as exc:
        raise ExactMemoryConfigError(
            f"exact-memory config is not canonical JSON data: {exc}"
        ) from exc


def _reject_constant(value: str) -> None:
    raise ExactMemoryConfigError(
        f"exact-memory config contains a non-finite JSON number: {value}"
    )


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ExactMemoryConfigError(
                f"exact-memory config contains duplicate key {key!r}"
            )
        result[key] = value
    return result


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise ExactMemoryConfigError(
            f"cannot hash runtime artifact {path}: {exc}"
        ) from exc
    return digest.hexdigest()


def _expect_keys(value: Any, expected: frozenset[str], *, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ExactMemoryConfigError(f"{label} must be a JSON object")
    actual = set(value)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        detail = []
        if missing:
            detail.append(f"missing={missing!r}")
        if extra:
            detail.append(f"extra={extra!r}")
        raise ExactMemoryConfigError(
            f"{label} keys do not match schema ({', '.join(detail)})"
        )
    return value


def _expect_exact(value: Any, expected: Any, *, label: str) -> None:
    # bool is an int subclass and int/float compare equal, so type identity is
    # part of the artifact contract as well as value equality.
    if type(value) is not type(expected) or value != expected:  # noqa: E721
        raise ExactMemoryConfigError(
            f"{label} must be exactly {expected!r}; found {value!r}"
        )


def _expect_sha256(value: Any, *, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ExactMemoryConfigError(f"{label} must be a lowercase SHA-256")
    return value


def _expect_positive_int(value: Any, *, label: str) -> int:
    if type(value) is not int or value <= 0:  # noqa: E721
        raise ExactMemoryConfigError(f"{label} must be a positive integer")
    return value


def _expect_nonnegative_int(value: Any, *, label: str) -> int:
    if type(value) is not int or value < 0:  # noqa: E721
        raise ExactMemoryConfigError(f"{label} must be a non-negative integer")
    return value


def _read_config(path: Path) -> tuple[dict[str, Any], bytes]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ExactMemoryConfigError(
            f"exact-memory config not found or unreadable: {path}: {exc}"
        ) from exc
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ExactMemoryConfigError(
            f"exact-memory config is not valid UTF-8: {path}"
        ) from exc
    try:
        value = json.loads(
            text,
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except ExactMemoryConfigError:
        raise
    except json.JSONDecodeError as exc:
        raise ExactMemoryConfigError(
            f"exact-memory config is not valid JSON: {path}: {exc}"
        ) from exc
    if not isinstance(value, dict):
        raise ExactMemoryConfigError("exact-memory config must be a JSON object")
    expected_bytes = (_canonical_json(value) + "\n").encode("utf-8")
    if raw != expected_bytes:
        raise ExactMemoryConfigError(
            "exact-memory config must use compact canonical JSON plus one newline"
        )
    return value, raw


def _validate_structure(value: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    top = _expect_keys(value, _TOP_LEVEL_KEYS, label="exact-memory config")
    _expect_exact(
        top["artifact"],
        EXACT_MEMORY_CONFIG_ARTIFACT,
        label="exact-memory config artifact",
    )
    _expect_exact(
        top["schema_version"],
        EXACT_MEMORY_CONFIG_SCHEMA_VERSION,
        label="exact-memory config schema_version",
    )
    artifact_sha256 = _expect_sha256(
        top["artifact_sha256"], label="exact-memory config artifact_sha256"
    )
    body = {key: item for key, item in top.items() if key != "artifact_sha256"}
    expected_artifact_sha256 = _sha256_bytes(_canonical_json(body).encode("utf-8"))
    if artifact_sha256 != expected_artifact_sha256:
        raise ExactMemoryConfigError(
            "exact-memory config artifact_sha256 does not match its canonical body"
        )

    bundle = _expect_keys(top["bundle"], _BUNDLE_KEYS, label="bundle binding")
    if not isinstance(bundle["bundle_version"], str) or not bundle["bundle_version"]:
        raise ExactMemoryConfigError("bundle binding bundle_version must be non-empty")
    _expect_sha256(bundle["manifest_sha256"], label="bundle manifest_sha256")
    _expect_sha256(bundle["mlp_ranker_sha256"], label="bundle mlp_ranker_sha256")

    database = _expect_keys(top["database"], _DATABASE_KEYS, label="database binding")
    _expect_nonnegative_int(
        database["candidate_count"], label="database candidate_count"
    )
    _expect_exact(
        database["candidate_limit"],
        EXACT_MEMORY_CANDIDATE_LIMIT,
        label="database candidate_limit",
    )
    _expect_exact(database["conflict_count"], 0, label="database conflict_count")
    _expect_exact(
        database["normalization_version"],
        NORMALIZATION_VERSION,
        label="database normalization_version",
    )
    _expect_positive_int(
        database["observation_count"], label="database observation_count"
    )
    _expect_exact(database["path"], EXACT_MEMORY_DATABASE_NAME, label="database path")
    _expect_positive_int(database["query_count"], label="database query_count")
    _expect_exact(
        database["schema_version"],
        EXACT_MEMORY_SCHEMA_VERSION,
        label="database schema_version",
    )
    _expect_sha256(database["sha256"], label="database sha256")
    _expect_positive_int(database["size"], label="database size")

    policy = _expect_keys(top["policy"], _POLICY_KEYS, label="policy binding")
    _expect_exact(policy["lambda0"], TEMPORAL_V1_POLICY.lambda0, label="policy lambda0")
    _expect_exact(policy["lambda1"], TEMPORAL_V1_POLICY.lambda1, label="policy lambda1")
    _expect_exact(policy["lambda2"], TEMPORAL_V1_POLICY.lambda2, label="policy lambda2")
    _expect_exact(policy["name"], TEMPORAL_V1_POLICY.name, label="policy name")
    _expect_exact(policy["rank_decay"], RANK_DECAY, label="policy rank_decay")
    _expect_exact(
        policy["report_artifact_sha256"],
        TEMPORAL_V1_REPORT_SHA256,
        label="policy report_artifact_sha256",
    )
    return bundle, database


def _resolve_database(config_path: Path, relative: str) -> Path:
    parent = config_path.parent.resolve()
    unresolved = parent / relative
    try:
        database_path = unresolved.resolve(strict=True)
    except OSError as exc:
        raise ExactMemoryConfigError(
            f"exact-memory database not found or inaccessible: {unresolved}: {exc}"
        ) from exc
    try:
        database_path.relative_to(parent)
    except ValueError as exc:
        raise ExactMemoryConfigError(
            f"exact-memory database escapes config directory: {relative!r}"
        ) from exc
    if not database_path.is_file():
        raise ExactMemoryConfigError(
            f"exact-memory database is not a regular file: {database_path}"
        )
    return database_path


def _validate_bundle(binding: dict[str, Any], bundle: ModelBundle) -> None:
    if not isinstance(bundle, ModelBundle):
        raise ExactMemoryConfigError("bundle must be a validated ModelBundle")
    actual_version = bundle.manifest.get("bundle_version")
    if binding["bundle_version"] != actual_version:
        raise ExactMemoryConfigError(
            "exact-memory config bundle version mismatch: "
            f"expected {binding['bundle_version']!r}, found {actual_version!r}"
        )

    manifest_path = bundle.root / "manifest.json"
    try:
        disk_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ExactMemoryConfigError(
            f"cannot read exact-memory model-bundle manifest: {exc}"
        ) from exc
    if disk_manifest != bundle.manifest:
        raise ExactMemoryConfigError(
            "exact-memory supplied bundle manifest differs from its "
            "authenticated on-disk manifest"
        )
    actual_manifest_sha256 = _sha256_file(manifest_path)
    if binding["manifest_sha256"] != actual_manifest_sha256:
        raise ExactMemoryConfigError(
            "exact-memory config model-bundle manifest SHA-256 mismatch"
        )

    try:
        expected_mlp_sha256 = bundle.expected_sha256("mlp_ranker")
        actual_mlp_sha256 = bundle.resource_sha256("mlp_ranker")
    except (ModelBundleError, OSError) as exc:
        raise ExactMemoryConfigError(
            f"cannot validate exact-memory MLP binding: {exc}"
        ) from exc
    configured_mlp_sha256 = binding["mlp_ranker_sha256"]
    if configured_mlp_sha256 != expected_mlp_sha256:
        raise ExactMemoryConfigError(
            "exact-memory config MLP SHA-256 does not match bundle manifest"
        )
    if configured_mlp_sha256 != actual_mlp_sha256:
        raise ExactMemoryConfigError(
            "exact-memory config MLP SHA-256 does not match model bytes"
        )


@dataclass(slots=True)
class LoadedExactMemoryConfig:
    """Validated exact-memory resources owned by one runtime engine."""

    config_path: Path
    database_path: Path
    artifact_sha256: str
    store: ExactMemoryStore
    policy: ExactMemoryPolicy = TEMPORAL_V1_POLICY
    _closed: bool = field(default=False, init=False, repr=False)

    def close(self) -> None:
        if not self._closed:
            self.store.close()
            self._closed = True

    def __enter__(self) -> "LoadedExactMemoryConfig":
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self.close()


def load_exact_memory_config(
    path: str | Path,
    *,
    bundle: ModelBundle,
    exhaustive_database_validation: bool = True,
) -> LoadedExactMemoryConfig:
    """Load and validate one exact-memory runtime artifact.

    The public override path defaults to exhaustive database validation.  The
    packaged default uses the lightweight path only after both the config and
    complete database bytes have matched pinned cryptographic identities.
    """

    if not isinstance(exhaustive_database_validation, bool):
        raise TypeError("exhaustive_database_validation must be a boolean")

    try:
        config_path = Path(path).expanduser().resolve(strict=True)
    except (OSError, TypeError) as exc:
        raise ExactMemoryConfigError(
            f"exact-memory config not found or inaccessible: {path!r}: {exc}"
        ) from exc
    if not config_path.is_file():
        raise ExactMemoryConfigError(
            f"exact-memory config is not a regular file: {config_path}"
        )

    value, _raw = _read_config(config_path)
    bundle_binding, database_binding = _validate_structure(value)
    _validate_bundle(bundle_binding, bundle)
    database_path = _resolve_database(config_path, database_binding["path"])

    try:
        actual_size = database_path.stat().st_size
    except OSError as exc:
        raise ExactMemoryConfigError(
            f"cannot stat exact-memory database {database_path}: {exc}"
        ) from exc
    if actual_size != database_binding["size"]:
        raise ExactMemoryConfigError(
            "exact-memory database size mismatch: "
            f"expected {database_binding['size']}, found {actual_size}"
        )
    actual_database_sha256 = _sha256_file(database_path)
    if actual_database_sha256 != database_binding["sha256"]:
        raise ExactMemoryConfigError("exact-memory database SHA-256 mismatch")

    store: ExactMemoryStore | None = None
    try:
        store = (
            ExactMemoryStore(database_path)
            if exhaustive_database_validation
            else ExactMemoryStore(database_path, validate_contents=False)
        )
        expected_counts = (
            database_binding["query_count"],
            database_binding["observation_count"],
            database_binding["conflict_count"],
            database_binding["candidate_count"],
        )
        actual_counts = (
            store.query_count,
            store.observation_count,
            store.conflict_count,
            store.candidate_count,
        )
        if actual_counts != expected_counts:
            raise ExactMemoryConfigError(
                "exact-memory database counts do not match runtime config: "
                f"expected {expected_counts}, found {actual_counts}"
            )
        return LoadedExactMemoryConfig(
            config_path=config_path,
            database_path=database_path,
            artifact_sha256=value["artifact_sha256"],
            store=store,
        )
    except ExactMemoryConfigError:
        if store is not None:
            store.close()
        raise
    except ExactMemoryError as exc:
        if store is not None:
            store.close()
        raise ExactMemoryConfigError(
            f"invalid exact-memory database {database_path}: {exc}"
        ) from exc
    except BaseException:
        if store is not None:
            store.close()
        raise


def default_exact_memory_config_path(bundle: ModelBundle) -> Path:
    """Return the package-owned default profile path for ``bundle``."""

    if not isinstance(bundle, ModelBundle):
        raise ExactMemoryConfigError("bundle must be a validated ModelBundle")
    path = (
        bundle.root
        / DEFAULT_EXACT_MEMORY_PROFILE_DIRECTORY
        / DEFAULT_EXACT_MEMORY_CONFIG_NAME
    ).resolve()
    try:
        path.relative_to(bundle.root)
    except ValueError as exc:
        raise ExactMemoryConfigError(
            "default exact-memory profile escapes the model-bundle root"
        ) from exc
    return path


def load_default_exact_memory(
    bundle: ModelBundle,
    *,
    exhaustive_database_validation: bool = False,
) -> LoadedExactMemoryConfig:
    """Load the immutable, evaluated exact-memory profile shipped with a bundle."""

    config_path = default_exact_memory_config_path(bundle)
    actual_config_sha256 = _sha256_file(config_path)
    if actual_config_sha256 != DEFAULT_EXACT_MEMORY_CONFIG_SHA256:
        raise ExactMemoryConfigError(
            "default exact-memory config SHA-256 mismatch: "
            f"expected {DEFAULT_EXACT_MEMORY_CONFIG_SHA256}, "
            f"found {actual_config_sha256}"
        )
    loaded = load_exact_memory_config(
        config_path,
        bundle=bundle,
        exhaustive_database_validation=exhaustive_database_validation,
    )
    if loaded.artifact_sha256 != DEFAULT_EXACT_MEMORY_ARTIFACT_SHA256:
        loaded.close()
        raise ExactMemoryConfigError(
            "default exact-memory config artifact identity mismatch"
        )
    return loaded


__all__ = [
    "DEFAULT_EXACT_MEMORY_ARTIFACT_SHA256",
    "DEFAULT_EXACT_MEMORY_CONFIG_SHA256",
    "DEFAULT_EXACT_MEMORY_PROFILE_DIRECTORY",
    "DEFAULT_EXACT_MEMORY_TRANSFER_REPORT_ARTIFACT_SHA256",
    "EXACT_MEMORY_CONFIG_ARTIFACT",
    "EXACT_MEMORY_CONFIG_SCHEMA_VERSION",
    "ExactMemoryConfigError",
    "LoadedExactMemoryConfig",
    "default_exact_memory_config_path",
    "load_default_exact_memory",
    "load_exact_memory_config",
]

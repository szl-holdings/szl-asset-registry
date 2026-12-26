"""Canonical release manifests and fail-closed release admission.

This module is deliberately offline and stdlib-only.  It validates and signs
*metadata*, never downloads assets, reads credentials, or deploys anything.
The cryptographic signer is supplied by the caller (the release workflow uses
cosign); the receipt envelope reuses :mod:`registry_db.receipts` canonical JSON
and hash-chain primitives.  A hash is not represented as a signature.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
import re
from datetime import datetime, timezone

from . import receipts

MANIFEST_SCHEMA = "szl.release-manifest/v2"
EVIDENCE_SCHEMA = "szl.release-evidence-bundle/v1"
SIGNED_SCHEMA = "szl.release-signed-record/v1"
ADMISSION_SCHEMA = "szl.release-admission/v1"
VERIFIER_VERSION = "1.0.0"
RELEASE_IDENTITY_BASIS = "SHA256_SZL_RELEASE_IDENTITY_V1_OVER_STABLE_PUBLICATION_PROJECTION"
MAX_JSON_BYTES = 1024 * 1024

ADMISSION_CHECKS = (
    "source_verified",
    "build_attested",
    "tests_passed",
    "policy_authorized",
    "artifacts_match",
    "deployment_matches",
    "runtime_healthy",
    "evidence_fresh",
)
EVIDENCE_CHECKS = ADMISSION_CHECKS + ("hf_readback",)
HF_REPO_TYPES = frozenset({"model", "dataset", "space", "kernel", "bucket", "collection"})
ENVIRONMENTS = frozenset({"development", "staging", "production"})
CHECK_STATUSES = frozenset({"PASS", "FAIL", "UNKNOWN"})

BUILD_VERIFIED = "BUILD_VERIFIED"
DEPLOYED_VERIFIED = "DEPLOYED_VERIFIED"
PRODUCTION_READY = "PRODUCTION_READY"
HOLD = "HOLD"
DENIED = "DENIED"

_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_RUN_ID = re.compile(r"^[0-9]+$")
_WORKFLOW = re.compile(
    r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/\.github/workflows/"
    r"[A-Za-z0-9_.-]+\.ya?ml@[0-9a-f]{40}$"
)
_PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_VERSION = re.compile(r"^[^\s/]+$")
_WHEEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*\.whl$")
_PATH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+/-]*$")
_VERIFIER = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9._-]+)?$")
_RELEASE_ID = re.compile(r"^[0-9a-f]{64}$")
_TIMESTAMP = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)$"
)
_REASON = re.compile(r"^[A-Z][A-Z0-9_]{0,80}$")

# These keys are never accepted in a public manifest or evidence proof.  The
# authorization *reference* is allowed; credentials and tenant payloads are not.
_SENSITIVE_KEYS = frozenset({
    "token", "tokens", "secret", "secrets", "raw_secret", "raw_secrets",
    "password", "passwd", "credential", "credentials", "api_key", "apikey",
    "private_key", "access_key", "session", "cookie", "cookies", "tenant",
    "tenant_data", "private", "private_record", "private_records",
    "private_data", "authorization_header",
})
_PRIVATE_KEYS = _SENSITIVE_KEYS
_SENSITIVE_KEY_PARTS = frozenset({
    "token", "tokens", "secret", "secrets", "password", "passwords", "passwd", "passwds",
    "credential", "credentials", "cookie", "cookies", "session", "sessions",
    "tenant", "private", "key",
})
_SENSITIVE_KEY_PREFIXES = (
    "secret_", "token_", "password_", "credential_", "tenant_", "private_",
    "key_", "keys_", "api_key_", "api_keys_", "access_key_", "access_keys_",
)
_SENSITIVE_COMPACT_PREFIXES = ("authorizationheader", "authheader")

_PROOF_FIELDS = {
    "source_verified": frozenset({"github_repo", "source_commit", "receipt_sha256", "reason"}),
    "build_attested": frozenset({
        "github_repo", "source_commit", "build_workflow", "build_workflow_run_id",
        "artifact_sha256", "receipt_sha256", "reason",
    }),
    "tests_passed": frozenset({"tests", "receipt_sha256", "reason"}),
    "policy_authorized": frozenset({
        "publisher", "reference", "expires_at", "license", "provenance",
        "receipt_sha256", "reason",
    }),
    "artifacts_match": frozenset({"artifact_sha256", "inventory_sha256", "receipt_sha256", "reason"}),
    "deployment_matches": frozenset({
        "target", "deployed_revision", "environment", "config_sha256",
        "receipt_sha256", "reason",
    }),
    "runtime_healthy": frozenset({"target", "healthy", "observed_at", "receipt_sha256", "reason"}),
    "evidence_fresh": frozenset({"observed_at", "receipt_sha256", "reason"}),
    "hf_readback": frozenset({
        "repos", "inventory_sha256", "receipt_sha256", "reason",
        "observed_hub_revision_before_binding", "observed_hub_revision_after_binding",
        "hub_revision_before", "hub_revision_after", "hub_files", "runtime",
    }),
}

_RECEIPT_FIELDS = (
    "seq", "receipt_id", "prev_hash", "actor", "actor_kind", "action",
    "target", "reason", "payload", "at",
)


class ReleaseError(ValueError):
    """A typed validation/verification failure safe to return to a caller."""

    def __init__(self, code, message=None, path=None):
        self.code = code
        self.path = path
        self.message = message or code
        super().__init__(self.message)

    def as_difference(self):
        return {
            "path": self.path or "",
            "expected": "valid",
            "actual": self.code,
            "reason": self.code,
        }


def _error(code, message=None, path=None):
    raise ReleaseError(code, message, path)


def _json_value(value, path=""):
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            _error("INVALID_JSON", "non-finite numbers are not allowed", path)
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _json_value(item, "%s/%d" % (path, index))
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                _error("INVALID_JSON", "object keys must be strings", path)
            _assert_public_key(key, "%s/%s" % (path, key))
            _json_value(item, "%s/%s" % (path, key))
        return
    _error("INVALID_JSON", "value is not JSON serializable", path)


def _normalize_key(key):
    # Treat camelCase, spaces, dots, and other separators as the same key
    # boundary.  Otherwise a private field can evade both parsing and the
    # public projection by using a spelling such as ``secret.key``.
    key = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", key)
    key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    key = re.sub(r"[^A-Za-z0-9]+", "_", key)
    return key.strip("_").lower()


def _is_sensitive_key(key):
    if not isinstance(key, str) or not key.isascii():
        return True
    normalized = _normalize_key(key)
    if normalized in _SENSITIVE_KEYS:
        return True
    # Match compact forms too: separator-free and all-caps variants such as
    # apikeys, APIKeys, tokenvalue, and DBPasswords must not evade the boundary.
    # This is deliberately conservative for key-like names; release schemas do
    # not use those ambiguous names for public metadata.
    compact = normalized.replace("_", "")
    if compact.startswith(_SENSITIVE_COMPACT_PREFIXES):
        return True
    if any(part in compact for part in _SENSITIVE_KEY_PARTS):
        return True
    return normalized.endswith(("_key", "_keys")) or normalized.startswith(_SENSITIVE_KEY_PREFIXES)


def _assert_public_key(key, path=""):
    if _is_sensitive_key(key):
        _error("SENSITIVE_FIELD", "sensitive fields are forbidden", path)


def _assert_public(value, path=""):
    _json_value(value, path)


def canonical_json(value):
    """Return deterministic ASCII JSON (sorted keys, compact separators)."""
    _assert_public(value)
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ReleaseError("INVALID_JSON", str(exc))


def canonical_bytes(value):
    return canonical_json(value).encode("ascii")


def _pairs_hook(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _error("DUPLICATE_RECORD", "duplicate JSON object field", key)
        result[key] = value
    return result


def _constant(value):
    _error("INVALID_JSON", "non-standard JSON constant: " + value)


def load_json(raw, allow_sensitive=False):
    """Parse one bounded JSON document, rejecting duplicate keys and NaN.

    ``allow_sensitive`` is reserved for the explicit public-projection command;
    normal manifest/evidence parsing always rejects sensitive fields.
    """
    if isinstance(raw, bytes):
        if len(raw) > MAX_JSON_BYTES:
            _error("INPUT_TOO_LARGE")
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            _error("INVALID_JSON", "input is not UTF-8")
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_JSON_BYTES:
        _error("INPUT_TOO_LARGE")
    try:
        value = json.loads(raw, object_pairs_hook=_pairs_hook, parse_constant=_constant)
    except ReleaseError:
        raise
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise ReleaseError("INVALID_JSON", str(exc))
    if not allow_sensitive:
        _assert_public(value)
    return value


def sha256_bytes(value):
    return hashlib.sha256(value).hexdigest()


def sha256_json(value):
    return sha256_bytes(canonical_bytes(value))


def _keys(obj, required, optional=(), path=""):
    if not isinstance(obj, dict):
        _error("INVALID_SCHEMA", "expected an object", path)
    required = set(required)
    optional = set(optional)
    missing = sorted(required - set(obj))
    unknown = sorted(set(obj) - required - optional)
    if missing:
        _error("MISSING_FIELD", "missing fields: " + ",".join(missing), path)
    if unknown:
        _error("UNKNOWN_FIELD", "unknown fields: " + ",".join(unknown), path)


def _string(value, path, pattern=None, allow_none=False):
    if value is None and allow_none:
        return
    if not isinstance(value, str) or not value:
        _error("INVALID_STRING", "expected a non-empty string", path)
    if pattern is not None and not pattern.fullmatch(value):
        _error("INVALID_STRING", "string does not match the schema", path)


def _digest(value, path, allow_none=False):
    if value is None and allow_none:
        return
    if not isinstance(value, str) or not _HEX64.fullmatch(value):
        _error("INVALID_DIGEST", "expected 64 lowercase hexadecimal characters", path)


def _revision(value, path, allow_none=False):
    if value is None and allow_none:
        return
    if not isinstance(value, str) or not _HEX40.fullmatch(value):
        _error("INVALID_REVISION", "expected a full 40-character lowercase commit SHA", path)


def _timestamp(value, path, allow_none=False):
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        _error("INVALID_TIMESTAMP", "expected a UTC ISO-8601 timestamp", path)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _error("INVALID_TIMESTAMP", "invalid calendar timestamp", path)
    if parsed.tzinfo is None or parsed.utcoffset().total_seconds() != 0:
        _error("INVALID_TIMESTAMP", "timestamp must be UTC", path)
    return parsed


def _repo_id(value, path, hub=False):
    """Reject false slugs that the typed declaration and pointer-review layers already refuse."""
    _string(value, path, _REPO)
    owner, slug = value.split("/", 1)
    for part in (owner, slug):
        if part in {".", ".."} or part.startswith("-") or part.endswith((".", "-")):
            _error("INVALID_STRING", "repository slug is not a real Hub or GitHub name", path)
    if hub and (len(slug) > 96 or slug.startswith(".") or "--" in slug or ".." in slug):
        _error("INVALID_STRING", "repository slug is not a real Hub name", path)


def _path_value(value, path):
    _string(value, path, _PATH)
    if value.startswith("/") or "\\" in value or ".." in value.split("/"):
        _error("INVALID_PATH", "artifact paths must be relative POSIX paths", path)


def _validate_artifact(artifact, path, allow_missing_digest=True):
    _keys(artifact, ("path", "sha256"), path=path)
    _path_value(artifact["path"], path + "/path")
    _digest(artifact["sha256"], path + "/sha256", allow_none=allow_missing_digest)
    if artifact["sha256"] == "0" * 64:
        _error("INVALID_DIGEST", "an all-zero digest is a placeholder, not an artifact identity", path + "/sha256")


def _validate_hf_ref(ref, path, require_model=False, with_artifacts=True, allow_role=False):
    required = ["repo_type", "repo_id", "revision"]
    optional = ["lineage_role"] if allow_role else []
    if with_artifacts:
        required.append("artifacts")
    _keys(ref, required, optional, path)
    if allow_role and "lineage_role" in ref and ref["lineage_role"] not in {"asset", "base", "adapter"}:
        _error("WRONG_REPO_TYPE", "unsupported lineage role", path + "/lineage_role")
    if ref["repo_type"] not in HF_REPO_TYPES:
        _error("WRONG_REPO_TYPE", "unsupported Hugging Face repo type", path + "/repo_type")
    if require_model and ref["repo_type"] != "model":
        _error("WRONG_REPO_TYPE", "model lineage requires a model repo", path + "/repo_type")
    _repo_id(ref["repo_id"], path + "/repo_id", hub=True)
    _revision(ref["revision"], path + "/revision", allow_none=True)
    if ref["revision"] == "0" * 40:
        _error("INVALID_REVISION", "an all-zero revision is a placeholder, not a commit identity", path + "/revision")
    if with_artifacts:
        if not isinstance(ref["artifacts"], list):
            _error("INVALID_SCHEMA", "artifacts must be a list", path + "/artifacts")
        seen = set()
        for index, artifact in enumerate(ref["artifacts"]):
            _validate_artifact(artifact, "%s/artifacts/%d" % (path, index))
            key = artifact["path"]
            if key in seen:
                _error("DUPLICATE_RECORD", "duplicate HF artifact path", "%s/artifacts/%d" % (path, index))
            seen.add(key)


def _validate_source(source, path="source"):
    _keys(source, (
        "github_repo", "source_commit", "build_workflow",
        "build_workflow_run_id", "artifact_sha256",
    ), path=path)
    _repo_id(source["github_repo"], path + "/github_repo")
    _revision(source["source_commit"], path + "/source_commit", allow_none=True)
    if source["source_commit"] == "0" * 40:
        _error("INVALID_REVISION", "an all-zero revision is a placeholder, not a commit identity", path + "/source_commit")
    if source["build_workflow"] is not None:
        _string(source["build_workflow"], path + "/build_workflow", _WORKFLOW)
    if source["build_workflow_run_id"] is not None:
        _string(source["build_workflow_run_id"], path + "/build_workflow_run_id", _RUN_ID)
    _digest(source["artifact_sha256"], path + "/artifact_sha256", allow_none=True)


def _validate_pypi(pypi, path="pypi"):
    if pypi is None:
        return
    _keys(pypi, ("project", "version", "wheel_filename", "wheel_sha256"), path=path)
    _string(pypi["project"], path + "/project", _PROJECT)
    _string(pypi["version"], path + "/version", _VERSION)
    _string(pypi["wheel_filename"], path + "/wheel_filename", _WHEEL)
    _digest(pypi["wheel_sha256"], path + "/wheel_sha256")


def _validate_lineage(lineage, path="model_lineage"):
    if lineage is None:
        return
    _keys(lineage, ("base", "adapters"), path=path)
    _validate_hf_ref(lineage["base"], path + "/base", require_model=True, with_artifacts=False)
    if not isinstance(lineage["adapters"], list):
        _error("INVALID_SCHEMA", "adapters must be a list", path + "/adapters")
    seen = set()
    for index, adapter in enumerate(lineage["adapters"]):
        adapter_path = "%s/adapters/%d" % (path, index)
        _validate_hf_ref(adapter, adapter_path, require_model=True, with_artifacts=True)
        identity = (adapter["repo_id"], adapter["revision"])
        if identity in seen:
            _error("DUPLICATE_RECORD", "duplicate adapter lineage", adapter_path)
        seen.add(identity)


def _validate_deployment(deployment, path="deployment"):
    if deployment is None:
        return
    _keys(deployment, ("target", "deployed_revision", "environment", "config_sha256"), path=path)
    _string(deployment["target"], path + "/target")
    _revision(deployment["deployed_revision"], path + "/deployed_revision", allow_none=True)
    if deployment["environment"] not in ENVIRONMENTS:
        _error("INVALID_ENVIRONMENT", "unknown deployment environment", path + "/environment")
    _digest(deployment["config_sha256"], path + "/config_sha256", allow_none=True)


def _validate_evidence(evidence, path="evidence"):
    _keys(evidence, ("tests", "provenance", "license", "authorization"), path=path)
    if evidence["tests"] is not None:
        if not isinstance(evidence["tests"], list):
            _error("INVALID_SCHEMA", "tests must be a list or null", path + "/tests")
        seen = set()
        for index, test in enumerate(evidence["tests"]):
            test_path = "%s/tests/%d" % (path, index)
            _keys(test, ("id", "sha256", "provenance"), path=test_path)
            _string(test["id"], test_path + "/id")
            _digest(test["sha256"], test_path + "/sha256", allow_none=True)
            _string(test["provenance"], test_path + "/provenance")
            if test["id"] in seen:
                _error("DUPLICATE_RECORD", "duplicate test evidence id", test_path)
            seen.add(test["id"])
    for field in ("provenance", "license"):
        if evidence[field] is not None:
            _string(evidence[field], path + "/" + field)
    authorization = evidence["authorization"]
    if authorization is not None:
        _keys(authorization, ("publisher", "reference", "expires_at"), path + "/authorization")
        _string(authorization["publisher"], path + "/authorization/publisher")
        _string(authorization["reference"], path + "/authorization/reference")
        _timestamp(authorization["expires_at"], path + "/authorization/expires_at", allow_none=True)


def _validate_rollback(target, path="rollback_target"):
    if target is None:
        return
    _keys(target, ("release_id", "manifest_sha256", "deployment_target", "deployed_revision"), path=path)
    _string(target["release_id"], path + "/release_id", _RELEASE_ID)
    _digest(target["manifest_sha256"], path + "/manifest_sha256")
    _string(target["deployment_target"], path + "/deployment_target")
    _revision(target["deployed_revision"], path + "/deployed_revision")


def validate_manifest(manifest):
    """Validate the v2 public manifest shape without asserting any evidence."""
    _keys(manifest, (
        "schema", "source", "pypi", "hf_repos", "model_lineage", "deployment",
        "evidence", "issued_at", "expires_at", "verifier_version", "rollback_target",
    ), optional=("release_id", "tag", "release_identity_basis"), path="")
    if manifest["schema"] != MANIFEST_SCHEMA:
        _error("SCHEMA_MISMATCH", "expected " + MANIFEST_SCHEMA, "/schema")
    if "release_id" in manifest:
        _string(manifest["release_id"], "/release_id", _RELEASE_ID)
    if "tag" in manifest:
        _string(manifest["tag"], "/tag")
    if manifest.get("release_identity_basis", RELEASE_IDENTITY_BASIS) != RELEASE_IDENTITY_BASIS:
        _error("IDENTITY_BASIS_MISMATCH", "unsupported release identity basis", "/release_identity_basis")
    _validate_source(manifest["source"])
    _validate_pypi(manifest["pypi"])
    if not isinstance(manifest["hf_repos"], list):
        _error("INVALID_SCHEMA", "hf_repos must be a list", "/hf_repos")
    seen_hf = set()
    for index, ref in enumerate(manifest["hf_repos"]):
        path = "/hf_repos/%d" % index
        _validate_hf_ref(ref, path)
        identity = (ref["repo_type"], ref["repo_id"], ref["revision"])
        if identity in seen_hf:
            _error("DUPLICATE_RECORD", "duplicate HF repository", path)
        seen_hf.add(identity)
    _validate_lineage(manifest["model_lineage"])
    _validate_deployment(manifest["deployment"])
    _validate_evidence(manifest["evidence"])
    issued = _timestamp(manifest["issued_at"], "/issued_at", allow_none=True)
    expires = _timestamp(manifest["expires_at"], "/expires_at", allow_none=True)
    if issued is not None and expires is not None and issued >= expires:
        _error("INVALID_EXPIRY", "expires_at must be after issued_at", "/expires_at")
    if manifest["verifier_version"] is not None:
        _string(manifest["verifier_version"], "/verifier_version", _VERIFIER)
    _validate_rollback(manifest["rollback_target"])
    _assert_public(manifest)
    return manifest


VOLATILE_IDENTITY_FIELDS = frozenset({
    "release_id", "release_identity_basis", "issued_at", "expires_at",
    "observed_hub_revision_before_binding", "observed_hub_revision_after_binding",
    "hub_revision_before", "hub_revision_after",
})
VOLATILE_READOUT_FIELDS = frozenset({
    "observed_hub_revision_before_binding", "observed_hub_revision_after_binding",
    "hub_revision_before", "hub_revision_after", "hub_files", "runtime",
})


def release_identity_payload(publication):
    """Project stable release content, excluding volatile readback metadata.

    This mirrors the Forge release-identity boundary: source, receipt, lineage,
    adapter and runtime identity remain, while Hub parent/file metadata and
    latency/memory measurements do not affect identity.  The function is shared
    by registry verification and readback comparison; it does not publish.
    """
    if not isinstance(publication, dict):
        _error("INVALID_SCHEMA", "publication must be an object")
    identity = copy.deepcopy(publication)
    for field in VOLATILE_IDENTITY_FIELDS:
        identity.pop(field, None)
    hub_files = identity.get("hub_files")
    if isinstance(hub_files, list):
        identity["hub_files"] = [
            entry for entry in hub_files
            if not (isinstance(entry, dict) and entry.get("path") == "publication.json")
        ]
    runtime = identity.get("runtime")
    if isinstance(runtime, dict):
        runtime.pop("observed_at", None)
        inference = runtime.get("inference")
        if isinstance(inference, dict):
            inference.pop("latency_ms", None)
            inference.pop("p50_latency_ms", None)
        memory = runtime.get("memory")
        if isinstance(memory, dict):
            memory.pop("value", None)
        for container in ("inference", "memory"):
            if isinstance(runtime.get(container), dict) and not runtime[container]:
                runtime.pop(container)
        if not runtime:
            identity.pop("runtime", None)
    return identity


def release_identity_bytes(publication):
    # Forge's release identity uses its canonical_json representation: sorted
    # keys, two-space indentation, UTF-8 (not ASCII escaping), and a final LF.
    # This is intentionally separate from compact manifest signature bytes.
    identity = release_identity_payload(publication)
    _assert_public(identity)
    text = json.dumps(
        identity, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False,
    ) + "\n"
    return text.encode("utf-8")


def release_id_for(manifest):
    """Return Forge-compatible SHA256_SZL_RELEASE_IDENTITY_V1 identity."""
    identity = release_identity_bytes(manifest)
    return hashlib.sha256(b"szl.release-identity/v1\0" + identity).hexdigest()


def publication_differences(observed, intended):
    """Field-level existing/intended values for volatile readback differences."""
    if not isinstance(observed, dict) or not isinstance(intended, dict):
        _error("INVALID_SCHEMA", "publication differences require objects")
    return [
        {"field": field, "existing": copy.deepcopy(observed.get(field)),
         "intended": copy.deepcopy(intended.get(field))}
        for field in sorted(set(observed) | set(intended))
        if observed.get(field) != intended.get(field)
    ]


def prepare_manifest(manifest):
    """Copy a manifest, add a derived release ID if needed, and validate it."""
    if not isinstance(manifest, dict):
        _error("INVALID_SCHEMA", "manifest must be an object")
    prepared = copy.deepcopy(manifest)
    _assert_public(prepared)
    prepared.setdefault("release_identity_basis", RELEASE_IDENTITY_BASIS)
    derived = release_id_for(prepared)
    if "release_id" not in prepared:
        prepared["release_id"] = derived
    elif prepared["release_id"] != derived:
        _error("RELEASE_ID_MISMATCH", "release_id does not match immutable release identity", "/release_id")
    validate_manifest(prepared)
    return prepared


def canonical_manifest(manifest):
    return canonical_bytes(prepare_manifest(manifest))


def manifest_digest(manifest):
    return sha256_bytes(canonical_manifest(manifest))


def public_projection(record):
    """Return only public metadata; private records and secret fields are dropped.

    Signing/validation rejects sensitive fields in public records.  This projection
    is also defensive for envelopes assembled by callers: it never returns a
    ``private_records`` member or a credentials/tenant field.
    """
    if not isinstance(record, dict):
        _error("INVALID_SCHEMA", "projection input must be an object")
    # Normalize envelope member names before deciding which member is public.
    # A spelling such as ``private records`` must not prevent unwrapping and
    # leak the sibling private payload into the projection.
    envelope_keys = {}
    for key in record:
        # Never let a non-ASCII or non-string key normalize into an envelope
        # member before the sensitive-key guard has a chance to drop it.
        if not isinstance(key, str) or not key.isascii():
            continue
        normalized = _normalize_key(key)
        if normalized in {"public", "private_records", "record", "signature"}:
            if normalized in envelope_keys:
                _error("DUPLICATE_RECORD", "duplicate normalized envelope field", key)
            envelope_keys[normalized] = key
    if "public" in envelope_keys and "private_records" in envelope_keys:
        record = record[envelope_keys["public"]]
    elif "record" in envelope_keys and "signature" in envelope_keys:
        record = record[envelope_keys["record"]]

    def strip(value):
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                if _is_sensitive_key(key):
                    continue
                result[key] = strip(item)
            return result
        if isinstance(value, list):
            return [strip(item) for item in value]
        return value

    return strip(copy.deepcopy(record))


def _receipt_entry(record_sha256, *, actor, actor_kind, action, target, reason, at, seq, prev_hash):
    receipt_id = "rcpt-" + sha256_json({"record_sha256": record_sha256, "action": action})[:24]
    return {
        "seq": seq,
        "receipt_id": receipt_id,
        "prev_hash": prev_hash,
        "actor": actor,
        "actor_kind": actor_kind,
        "action": action,
        "target": target,
        "reason": reason,
        "payload": {"record_sha256": record_sha256},
        "at": at,
    }


def verify_receipt(receipt, expected_record_sha256=None):
    """Recompute one standalone receipt using the existing receipt primitive."""
    try:
        _keys(receipt, _RECEIPT_FIELDS, optional=("entry_hash",), path="receipt")
        if not isinstance(receipt.get("entry_hash"), str) or not _HEX64.fullmatch(receipt["entry_hash"]):
            _error("INVALID_RECEIPT", "receipt entry_hash is invalid", "/receipt/entry_hash")
        entry = {field: receipt[field] for field in _RECEIPT_FIELDS}
        if not isinstance(entry["seq"], int) or entry["seq"] < 1:
            _error("INVALID_RECEIPT", "receipt seq must be positive", "/receipt/seq")
        if not _HEX64.fullmatch(entry["prev_hash"]):
            _error("INVALID_RECEIPT", "receipt prev_hash is invalid", "/receipt/prev_hash")
        for field in ("receipt_id", "actor", "actor_kind", "action", "target", "reason", "at"):
            _string(entry[field], "/receipt/" + field)
        if not isinstance(entry["payload"], dict):
            _error("INVALID_RECEIPT", "receipt payload must be an object", "/receipt/payload")
        expected_hash = receipts.entry_hash(entry)
        if not hmac.compare_digest(expected_hash, receipt["entry_hash"]):
            _error("INVALID_RECEIPT", "receipt hash mismatch", "/receipt/entry_hash")
        if expected_record_sha256 is not None:
            if entry["payload"].get("record_sha256") != expected_record_sha256:
                _error("RECEIPT_BINDING_MISMATCH", "receipt is bound to another record", "/receipt/payload")
        return True
    except ReleaseError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise ReleaseError("INVALID_RECEIPT", str(exc), "/receipt")


def verify_receipt_chain(items):
    """Verify an iterable of standalone receipts in sequence order."""
    previous = receipts.GENESIS
    seen = set()
    for expected_seq, receipt in enumerate(items, 1):
        if receipt.get("seq") != expected_seq or receipt.get("prev_hash") != previous:
            _error("RECEIPT_CHAIN_MISMATCH", "receipt chain is not contiguous", "/receipts/%d" % expected_seq)
        if receipt.get("receipt_id") in seen:
            _error("DUPLICATE_RECORD", "duplicate receipt id", "/receipts/%d" % expected_seq)
        verify_receipt(receipt)
        seen.add(receipt["receipt_id"])
        previous = receipt["entry_hash"]
    return True


def _signing_payload(record, entry):
    return canonical_bytes({"record": record, "receipt": entry})


def signing_payload_bytes(signed):
    """Reconstruct the exact bytes covered by a signed-record signature."""
    _keys(signed, ("schema", "record", "record_sha256", "signature", "receipt"), path="")
    receipt = signed["receipt"]
    _keys(receipt, _RECEIPT_FIELDS, optional=("entry_hash",), path="receipt")
    entry = {field: receipt[field] for field in _RECEIPT_FIELDS}
    return _signing_payload(signed["record"], entry)


def seal_record(record, signer, *, actor="release-sign", actor_kind="agent",
                action="release.manifest.sign", target=None, reason=None,
                at=None, seq=1, prev_hash=receipts.GENESIS):
    """Sign the canonical ``(record, receipt entry)`` pair.

    The receipt entry is constructed before signing and contains no signature
    hash, avoiding a circular signature.  One signature therefore authenticates
    both the record and every receipt metadata field.
    """
    if not callable(signer):
        _error("SIGNER_REQUIRED", "a cryptographic signer callable is required")
    _assert_public(record)
    canonical = canonical_bytes(record)
    record_sha256 = sha256_bytes(canonical)
    if target is None:
        target = record.get("release_id") or record.get("manifest_sha256") or record_sha256
    if at is None:
        at = record.get("issued_at") or record.get("observed_at") or receipts.utcnow()
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        _error("INVALID_RECEIPT", "receipt seq must be a positive integer", "/receipt/seq")
    _digest(prev_hash, "/receipt/prev_hash")
    reason = reason or "canonical release record signed by " + action
    for field, value in (("actor", actor), ("actor_kind", actor_kind), ("action", action),
                         ("target", target), ("reason", reason)):
        _string(value, "/receipt/" + field)
    if actor_kind not in {"ingest", "agent", "human"}:
        _error("INVALID_RECEIPT", "unsupported receipt actor_kind", "/receipt/actor_kind")
    _timestamp(at, "/receipt/at")
    entry = _receipt_entry(
        record_sha256, actor=actor, actor_kind=actor_kind,
        action=action, target=target, reason=reason, at=at, seq=seq, prev_hash=prev_hash,
    )
    try:
        signature = signer(_signing_payload(record, entry))
    except Exception as exc:
        raise ReleaseError("SIGNING_FAILED", str(exc))
    if isinstance(signature, bytes):
        try:
            signature = signature.decode("ascii")
        except UnicodeDecodeError:
            _error("INVALID_SIGNATURE", "signature must be ASCII")
    if not isinstance(signature, str) or not signature.strip():
        _error("INVALID_SIGNATURE", "signer returned an empty signature")
    signature = signature.strip()
    receipt = dict(entry)
    receipt["entry_hash"] = receipts.entry_hash(entry)
    return {
        "schema": SIGNED_SCHEMA,
        "record": copy.deepcopy(record),
        "record_sha256": record_sha256,
        "signature": signature,
        "receipt": receipt,
    }


def sign_manifest(manifest, signer, **kwargs):
    prepared = prepare_manifest(manifest)
    kwargs.setdefault("action", "release.manifest.sign")
    kwargs.setdefault("target", prepared["release_id"])
    kwargs.setdefault("at", prepared.get("issued_at"))
    return seal_record(prepared, signer, **kwargs)


def open_signed_record(signed, verifier, expected_schema, kind="manifest",
                       expected_action=None, expected_target=None):
    """Verify canonical bytes, receipt binding, and the supplied signature."""
    unsigned_code = "UNSIGNED_EVIDENCE" if kind == "evidence" else "UNSIGNED_MANIFEST"
    try:
        _keys(signed, ("schema", "record", "record_sha256", "signature", "receipt"), path="")
        if signed["schema"] != SIGNED_SCHEMA:
            _error("SIGNED_SCHEMA_MISMATCH", "unexpected signed-record schema", "/schema")
        record = signed["record"]
        if not isinstance(record, dict) or record.get("schema") != expected_schema:
            _error("SCHEMA_MISMATCH", "unexpected record schema", "/record/schema")
        if kind not in {"manifest", "evidence"}:
            _error("INVALID_SCHEMA", "unsupported signed-record kind", "/kind")
        manifest_schemas = {MANIFEST_SCHEMA, "szl.release-manifest/v1"}
        if (record.get("schema") in manifest_schemas) != (kind == "manifest"):
            _error("SCHEMA_MISMATCH", "record schema and signed-record kind disagree", "/record/schema")
        canonical = canonical_bytes(record)
        record_sha256 = sha256_bytes(canonical)
        if not isinstance(signed["record_sha256"], str) or not hmac.compare_digest(
                record_sha256, signed["record_sha256"]):
            _error("DIGEST_MISMATCH", "signed record digest mismatch", "/record_sha256")
        verify_receipt(signed["receipt"], record_sha256)
        receipt = signed["receipt"]
        if expected_action is None:
            expected_action = "release.evidence.sign" if kind == "evidence" else "release.manifest.sign"
        if receipt["action"] != expected_action:
            _error("INVALID_RECEIPT", "receipt action does not match record kind", "/receipt/action")
        if kind == "manifest" and record.get("schema") == MANIFEST_SCHEMA:
            # The stable identity is derived from content, not trusted from an
            # optional field or a caller-supplied override.  This also covers
            # unprepared envelopes whose release_id is absent.
            derived_target = release_id_for(record)
            supplied_target = record.get("release_id")
            if supplied_target is not None and supplied_target != derived_target:
                _error("RELEASE_ID_MISMATCH", "release_id does not match stable content", "/release_id")
            if expected_target is not None and expected_target != derived_target:
                _error("INVALID_RECEIPT", "expected target does not match stable release identity", "/receipt/target")
            expected_target = derived_target
        elif expected_target is None:
            if record.get("schema") == "szl.release-manifest/v1":
                expected_target = record.get("head_sha")
            elif kind == "evidence":
                expected_target = record.get("manifest_sha256")
            else:
                expected_target = record.get("release_id")
        if record.get("schema") == "szl.release-manifest/v1":
            expected_at = record.get("generated_at_utc")
        elif kind == "evidence":
            expected_at = record.get("observed_at")
        else:
            expected_at = record.get("issued_at")
        if expected_target is not None and receipt["target"] != expected_target:
            _error("INVALID_RECEIPT", "receipt target does not match record", "/receipt/target")
        expected_receipt_id = "rcpt-" + sha256_json({
            "record_sha256": record_sha256, "action": receipt["action"],
        })[:24]
        if receipt["receipt_id"] != expected_receipt_id:
            _error("INVALID_RECEIPT", "receipt ID does not match record/action", "/receipt/receipt_id")
        if expected_at is not None and receipt["at"] != expected_at:
            _error("INVALID_RECEIPT", "receipt timestamp does not match record", "/receipt/at")
        signature = signed["signature"]
        if not isinstance(signature, str) or not signature.strip():
            _error(unsigned_code)
        signature = signature.strip()
        payload = signing_payload_bytes(signed)
        if not callable(verifier):
            _error(unsigned_code)
        try:
            valid = verifier(payload, signature)
        except Exception:
            valid = False
        if valid is not True:
            _error("INVALID_SIGNATURE" if signature.strip() else unsigned_code)
        return record
    except ReleaseError as exc:
        if exc.code in ("UNKNOWN_FIELD", "MISSING_FIELD") and kind == "evidence":
            raise ReleaseError("UNSIGNED_EVIDENCE", exc.message, exc.path)
        raise


def open_indexed_receipt(signed, verifier, expected_digest):
    """Open a proof receipt bound to its index digest and self-target.

    Proof receipts are self-targeted by their record digest and must be
    evidence-signed, non-manifest records.  Manifest envelopes are never proof
    receipts, even when a caller tries to self-target one by its record digest.
    """
    _digest(expected_digest, "/receipt_index/digest")
    try:
        expected_schema = signed["record"]["schema"]
        action = signed["receipt"]["action"]
    except (KeyError, TypeError) as exc:
        raise ReleaseError("INVALID_SIGNED_RECORD", "receipt index envelope is malformed") from exc
    if signed.get("record_sha256") != expected_digest:
        _error("DIGEST_MISMATCH", "indexed receipt names a different record", "/record_sha256")
    manifest_schemas = {MANIFEST_SCHEMA, "szl.release-manifest/v1"}
    if expected_schema in manifest_schemas:
        _error("INVALID_RECEIPT", "manifest envelopes cannot be indexed as proof receipts", "/record/schema")
    if action != "release.evidence.sign":
        _error("INVALID_RECEIPT", "indexed proof receipt must use release.evidence.sign", "/receipt/action")
    return open_signed_record(
        signed, verifier, expected_schema, kind="evidence",
        expected_action="release.evidence.sign", expected_target=expected_digest,
    )


def evidence_check(name, status, proof=None):
    """Build one self-hashed evidence check for an evidence bundle."""
    if name not in EVIDENCE_CHECKS:
        _error("UNKNOWN_CHECK", "unknown evidence check", "/checks/name")
    if status not in CHECK_STATUSES:
        _error("INVALID_CHECK_STATUS", "status must be PASS, FAIL, or UNKNOWN", "/checks/status")
    proof = {} if proof is None else copy.deepcopy(proof)
    _assert_public(proof)
    if not isinstance(proof, dict):
        _error("INVALID_SCHEMA", "proof must be an object", "/checks/proof")
    if "receipt_sha256" in proof:
        proof.setdefault("receipt_target", proof["receipt_sha256"])
    if "reason" in proof:
        _string(proof["reason"], "/checks/proof/reason", _REASON)
    return {
        "name": name,
        "status": status,
        "proof": proof,
        "proof_sha256": sha256_json(proof),
    }


def make_evidence_bundle(manifest, checks, observed_at):
    prepared = prepare_manifest(manifest)
    return {
        "schema": EVIDENCE_SCHEMA,
        "manifest_sha256": manifest_digest(prepared),
        "observed_at": observed_at,
        "checks": copy.deepcopy(checks),
    }


def sign_evidence(bundle, signer, **kwargs):
    validate_evidence_bundle(bundle)
    kwargs.setdefault("action", "release.evidence.sign")
    kwargs.setdefault("target", bundle["manifest_sha256"])
    kwargs.setdefault("at", bundle.get("observed_at"))
    return seal_record(bundle, signer, **kwargs)


def _validate_readback_metadata(name, proof, path):
    if name != "hf_readback":
        return
    for field in (
        "observed_hub_revision_before_binding", "observed_hub_revision_after_binding",
        "hub_revision_before", "hub_revision_after",
    ):
        if field in proof:
            _revision(proof[field], path + "/" + field, allow_none=True)
    if "hub_files" in proof:
        files = proof["hub_files"]
        if not isinstance(files, list):
            _error("INVALID_SCHEMA", "hub_files must be a list", path + "/hub_files")
        for index, entry in enumerate(files):
            entry_path = "%s/hub_files/%d" % (path, index)
            _keys(entry, ("path",), ("sha256", "oid", "size_bytes", "revision"), entry_path)
            _path_value(entry["path"], entry_path + "/path")
            for field in ("sha256", "oid"):
                if field in entry:
                    _digest(entry[field], entry_path + "/" + field)
            if "size_bytes" in entry and (
                    not isinstance(entry["size_bytes"], int) or isinstance(entry["size_bytes"], bool)
                    or entry["size_bytes"] < 0):
                _error("INVALID_SCHEMA", "size_bytes must be non-negative", entry_path + "/size_bytes")
            if "revision" in entry:
                _revision(entry["revision"], entry_path + "/revision", allow_none=True)
    if "runtime" not in proof:
        return
    runtime = proof["runtime"]
    if not isinstance(runtime, dict):
        _error("INVALID_SCHEMA", "runtime must be an object", path + "/runtime")
    _keys(runtime, (), ("inference", "memory", "target", "revision", "observed_at", "healthy"), path + "/runtime")
    if "target" in runtime:
        _string(runtime["target"], path + "/runtime/target")
    if "revision" in runtime:
        _revision(runtime["revision"], path + "/runtime/revision", allow_none=True)
    if "observed_at" in runtime:
        _timestamp(runtime["observed_at"], path + "/runtime/observed_at", allow_none=True)
    if "healthy" in runtime and not isinstance(runtime["healthy"], bool):
        _error("INVALID_SCHEMA", "runtime healthy must be boolean", path + "/runtime/healthy")
    inference = runtime.get("inference")
    if inference is not None:
        if not isinstance(inference, dict):
            _error("INVALID_SCHEMA", "runtime inference must be an object", path + "/runtime/inference")
        _keys(inference, (), ("latency_ms", "p50_latency_ms", "healthy", "revision"), path + "/runtime/inference")
        for field in ("latency_ms", "p50_latency_ms"):
            if field in inference and (
                    not isinstance(inference[field], (int, float)) or isinstance(inference[field], bool)
                    or inference[field] < 0):
                _error("INVALID_SCHEMA", "latency must be non-negative", path + "/runtime/inference/" + field)
        if "healthy" in inference and not isinstance(inference["healthy"], bool):
            _error("INVALID_SCHEMA", "inference healthy must be boolean", path + "/runtime/inference/healthy")
        if "revision" in inference:
            _revision(inference["revision"], path + "/runtime/inference/revision", allow_none=True)
    memory = runtime.get("memory")
    if memory is not None:
        if not isinstance(memory, dict):
            _error("INVALID_SCHEMA", "runtime memory must be an object", path + "/runtime/memory")
        _keys(memory, (), ("value", "unit"), path + "/runtime/memory")
        if "value" in memory and not isinstance(memory["value"], (int, float, str)):
            _error("INVALID_SCHEMA", "memory value must be numeric or a unit string", path + "/runtime/memory/value")
        if "unit" in memory:
            _string(memory["unit"], path + "/runtime/memory/unit")


def _validate_proof(name, proof, path):
    if not isinstance(proof, dict):
        _error("INVALID_SCHEMA", "proof must be an object", path)
    _keys(proof, (), _PROOF_FIELDS[name] | {"receipt_target"}, path)
    for key, value in proof.items():
        if key == "receipt_target":
            _digest(value, path + "/" + key)
        elif key == "receipt_sha256" or key in {"artifact_sha256", "inventory_sha256", "config_sha256"}:
            _digest(value, path + "/" + key)
        elif key in {"source_commit", "deployed_revision"}:
            _revision(value, path + "/" + key)
        elif key in {"observed_at", "expires_at"}:
            _timestamp(value, path + "/" + key)
        elif key == "healthy":
            if not isinstance(value, bool):
                _error("INVALID_SCHEMA", "healthy must be boolean", path + "/" + key)
        elif key == "reason":
            _string(value, path + "/" + key, _REASON)
    if name == "tests_passed" and "tests" in proof:
        tests = proof["tests"]
        if not isinstance(tests, list):
            _error("INVALID_SCHEMA", "proof tests must be a list", path + "/tests")
        seen = set()
        for index, test in enumerate(tests):
            test_path = "%s/tests/%d" % (path, index)
            _keys(test, ("id", "sha256", "passed"), path=test_path)
            _string(test["id"], test_path + "/id")
            _digest(test["sha256"], test_path + "/sha256")
            if not isinstance(test["passed"], bool):
                _error("INVALID_SCHEMA", "test passed must be boolean", test_path + "/passed")
            if test["id"] in seen:
                _error("DUPLICATE_RECORD", "duplicate proof test", test_path)
            seen.add(test["id"])
    if name == "hf_readback" and "repos" in proof:
        repos = proof["repos"]
        if not isinstance(repos, list):
            _error("INVALID_SCHEMA", "proof repos must be a list", path + "/repos")
        for index, ref in enumerate(repos):
            _validate_hf_ref(ref, "%s/repos/%d" % (path, index), allow_role=True)
    _validate_readback_metadata(name, proof, path)


def validate_evidence_bundle(bundle):
    _keys(bundle, ("schema", "manifest_sha256", "observed_at", "checks"), path="")
    if bundle["schema"] != EVIDENCE_SCHEMA:
        _error("SCHEMA_MISMATCH", "expected " + EVIDENCE_SCHEMA, "/schema")
    _digest(bundle["manifest_sha256"], "/manifest_sha256")
    _timestamp(bundle["observed_at"], "/observed_at", allow_none=True)
    if not isinstance(bundle["checks"], list):
        _error("INVALID_SCHEMA", "checks must be a list", "/checks")
    seen = set()
    for index, check in enumerate(bundle["checks"]):
        path = "/checks/%d" % index
        _keys(check, ("name", "status", "proof", "proof_sha256"), path=path)
        name = check["name"]
        if name not in EVIDENCE_CHECKS:
            _error("UNKNOWN_CHECK", "unknown evidence check", path + "/name")
        if name in seen:
            _error("DUPLICATE_RECORD", "duplicate evidence check", path + "/name")
        seen.add(name)
        if check["status"] not in CHECK_STATUSES:
            _error("INVALID_CHECK_STATUS", "invalid evidence status", path + "/status")
        _validate_proof(name, check["proof"], path + "/proof")
        _digest(check["proof_sha256"], path + "/proof_sha256")
        if not hmac.compare_digest(check["proof_sha256"], sha256_json(check["proof"])):
            _error("INVALID_DIGEST", "proof digest mismatch", path + "/proof_sha256")
    _assert_public(bundle)
    return bundle


def artifact_inventory(manifest):
    """Canonical, order-independent inventory of all release artifact claims."""
    prepared = prepare_manifest(manifest)
    items = []
    source = prepared["source"]
    if source["artifact_sha256"] is not None:
        items.append({
            "kind": "build", "github_repo": source["github_repo"],
            "source_commit": source["source_commit"],
            "workflow_run_id": source["build_workflow_run_id"],
            "sha256": source["artifact_sha256"],
        })
    pypi = prepared["pypi"]
    if pypi is not None:
        items.append({
            "kind": "pypi_wheel", "project": pypi["project"], "version": pypi["version"],
            "filename": pypi["wheel_filename"], "sha256": pypi["wheel_sha256"],
        })
    for ref in hf_inventory(prepared):
        for artifact in ref["artifacts"]:
            items.append({
                "kind": "hf_artifact", "repo_type": ref["repo_type"], "repo_id": ref["repo_id"],
                "revision": ref["revision"], "path": artifact["path"], "sha256": artifact["sha256"],
                "lineage_role": ref["lineage_role"],
            })
    items.sort(key=canonical_json)
    return items


def hf_inventory(manifest):
    prepared = prepare_manifest(manifest)
    refs = []
    for ref in prepared["hf_repos"]:
        refs.append({
            "repo_type": ref["repo_type"], "repo_id": ref["repo_id"], "revision": ref["revision"],
            "lineage_role": "asset",
            "artifacts": sorted(ref["artifacts"], key=lambda item: (item["path"], item["sha256"] or "")),
        })
    lineage = prepared["model_lineage"]
    if lineage is not None:
        base = lineage["base"]
        refs.append({
            "repo_type": base["repo_type"], "repo_id": base["repo_id"],
            "revision": base["revision"], "lineage_role": "base", "artifacts": [],
        })
        for adapter in lineage["adapters"]:
            refs.append({
                "repo_type": adapter["repo_type"], "repo_id": adapter["repo_id"],
                "revision": adapter["revision"], "lineage_role": "adapter",
                "artifacts": sorted(adapter["artifacts"], key=lambda item: (item["path"], item["sha256"] or "")),
            })
    refs.sort(key=lambda item: (
        item["lineage_role"], item["repo_type"], item["repo_id"], item["revision"] or "",
    ))
    return refs


def hf_inventory_digest(manifest):
    return sha256_json(hf_inventory(manifest))


def release_inventory_complete(manifest):
    """Whether all HF and lineage claims needed for admission are immutable/complete."""
    prepared = prepare_manifest(manifest)
    if any(ref["repo_type"] == "model" for ref in prepared["hf_repos"]) \
            and prepared["model_lineage"] is None:
        return False
    for ref in hf_inventory(prepared):
        if ref["revision"] is None:
            return False
        if ref["lineage_role"] in {"asset", "adapter"} and not ref["artifacts"]:
            return False
        if any(artifact["sha256"] is None for artifact in ref["artifacts"]):
            return False
    return True


def _pointer(parts):
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def exact_differences(expected, actual, path=""):
    """Return deterministic JSON-pointer differences for public values only."""
    differences = []

    def walk(want, got, parts):
        if isinstance(want, dict) and isinstance(got, dict):
            for key in sorted(set(want) | set(got)):
                if key not in want:
                    differences.append({"path": _pointer(parts + [key]), "expected": None,
                                        "actual": got[key], "reason": "UNEXPECTED_EVIDENCE"})
                elif key not in got:
                    differences.append({"path": _pointer(parts + [key]), "expected": want[key],
                                        "actual": None, "reason": "MISSING_EVIDENCE"})
                else:
                    walk(want[key], got[key], parts + [key])
            return
        if isinstance(want, list) and isinstance(got, list):
            for index in range(max(len(want), len(got))):
                if index >= len(want):
                    differences.append({"path": _pointer(parts + [index]), "expected": None,
                                        "actual": got[index], "reason": "UNEXPECTED_EVIDENCE"})
                elif index >= len(got):
                    differences.append({"path": _pointer(parts + [index]), "expected": want[index],
                                        "actual": None, "reason": "MISSING_EVIDENCE"})
                else:
                    walk(want[index], got[index], parts + [index])
            return
        if want != got:
            differences.append({"path": _pointer(parts) if parts else "",
                                "expected": want, "actual": got, "reason": "MISMATCH"})

    parts = [part.replace("~1", "/").replace("~0", "~") for part in path.split("/") if part]
    walk(expected, actual, parts)
    return sorted(differences, key=lambda item: (item["path"], item["reason"]))


def _now(value):
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            _error("INVALID_TIMESTAMP", "now must be timezone-aware")
        return value.astimezone(timezone.utc)
    return _timestamp(value, "/now")


def _safe_manifest_digest(manifest):
    if not isinstance(manifest, dict) or manifest.get("schema") != MANIFEST_SCHEMA:
        return None
    try:
        return manifest_digest(manifest)
    except ReleaseError:
        return None


def _decision(manifest, checks, reasons, differences, *, status, admit=False,
              qualified=False, hf_readback=None, rollback_replay=None,
              failure_latched=False, evaluated_at=None, previous_status=None,
              suppressed_later_status=None, publication_status=None,
              publication_differences=None, release_identity_readback=None,
              exact_byte_readback=None):
    public_checks = {name: ("UNKNOWN" if checks.get(name) is None else checks[name])
                     for name in ADMISSION_CHECKS}
    if publication_status is None:
        publication_status = "EXACT" if hf_readback is True else "UNKNOWN"
    if release_identity_readback is None and publication_status == "PUBLICATION_LAG":
        release_identity_readback = True
    if exact_byte_readback is None:
        if publication_status == "EXACT":
            exact_byte_readback = True
        elif publication_status == "PUBLICATION_LAG":
            exact_byte_readback = False
    result = {
        "schema": ADMISSION_SCHEMA,
        "release_id": manifest.get("release_id") if isinstance(manifest, dict) else None,
        "manifest_sha256": _safe_manifest_digest(manifest),
        "verifier_version": VERIFIER_VERSION,
        "evaluated_at": evaluated_at or receipts.utcnow(),
        "checks": public_checks,
        "hf_readback": "UNKNOWN" if hf_readback is None else hf_readback,
        "publication_status": publication_status,
        "publication_differences": copy.deepcopy(publication_differences or []),
        "release_identity_readback_verified": (
            "UNKNOWN" if release_identity_readback is None else release_identity_readback
        ),
        "exact_byte_readback_verified": (
            "UNKNOWN" if exact_byte_readback is None else exact_byte_readback
        ),
        "rollback_replay": "UNKNOWN" if rollback_replay is None else rollback_replay,
        "admit": bool(admit),
        "qualified": bool(qualified),
        "status": status,
        "failure_latched": bool(failure_latched),
        "reasons": sorted(set(reasons)),
        "differences": sorted(differences, key=lambda item: (item["path"], item["reason"])),
    }
    if previous_status is not None:
        result["previous_status"] = previous_status
    if suppressed_later_status is not None:
        result["suppressed_later_status"] = suppressed_later_status
    result["decision_sha256"] = sha256_json(result)
    return result


def _error_decision(exc, manifest=None, evaluated_at=None, previous=None):
    checks = {name: None for name in ADMISSION_CHECKS}
    failure = exc.code not in {"MISSING_FIELD", "MISSING_EVIDENCE"}
    status = DENIED if failure else HOLD
    result = _decision(
        manifest, checks, [exc.code], [exc.as_difference()], status=status,
        hf_readback=None, rollback_replay=None, failure_latched=failure,
        evaluated_at=evaluated_at,
    )
    if previous is not None:
        previous_failed = previous.get("failure_latched") or previous.get("status") == DENIED
        same_release = manifest is not None and previous.get("release_id") == result.get("release_id")
        if previous_failed and not same_release:
            # An early parse/signature error has no trustworthy new release ID
            # or successful state; retain the known failure byte-for-byte.
            return copy.deepcopy(previous)
        if same_release:
            return merge_decisions(previous, result)
    return result


def _compare(proof, expected, path, reasons, differences, code="MISMATCH"):
    if proof.get(path.rsplit("/", 1)[-1]) != expected:
        key = path.rsplit("/", 1)[-1]
        differences.append({"path": path, "expected": expected,
                            "actual": proof.get(key), "reason": code})
        reasons.append(code)
        return False
    return True


def _require_proof_receipt(proof, name, reasons):
    if not proof.get("receipt_sha256"):
        reasons.append("MISSING_" + name.upper() + "_RECEIPT")
        return False
    return True


def _resolve_proof_receipt(proof, name, receipt_verifier, reasons):
    digest = proof.get("receipt_sha256")
    if not digest:
        reasons.append("MISSING_" + name.upper() + "_RECEIPT")
        return False
    if proof.get("receipt_target") != digest:
        reasons.append("RECEIPT_TARGET_MISMATCH")
        return False
    if not callable(receipt_verifier):
        reasons.append("RECEIPT_RESOLUTION_UNKNOWN")
        return None
    try:
        result = receipt_verifier(digest, name, copy.deepcopy(proof))
    except Exception:
        result = False
    if result is True:
        return True
    if result is None:
        reasons.append("RECEIPT_RESOLUTION_UNKNOWN")
        return None
    reasons.append("INVALID_RECEIPT_REFERENCE")
    return False


def _pass_check(name, proof, manifest, now, authorized_publishers, reasons, differences,
                receipt_verifier=None):
    """Return True, False, or None for one PASS evidence record."""
    receipt_result = _resolve_proof_receipt(proof, name, receipt_verifier, reasons)
    if receipt_result is not True:
        return receipt_result
    source = manifest["source"]
    if name == "source_verified":
        if source["source_commit"] is None:
            reasons.append("SOURCE_REVISION_UNKNOWN")
            return None
        if not _require_proof_receipt(proof, name, reasons):
            return False
        ok = True
        ok &= _compare(proof, source["github_repo"], "/source/github_repo", reasons, differences, "SOURCE_REPO_MISMATCH")
        ok &= _compare(proof, source["source_commit"], "/source/source_commit", reasons, differences, "MISMATCHED_REVISION")
        return True if ok else False

    if name == "build_attested":
        required = (source["source_commit"], source["build_workflow"],
                    source["build_workflow_run_id"], source["artifact_sha256"])
        if any(value is None for value in required):
            reasons.append("BUILD_EVIDENCE_UNKNOWN")
            return None
        if not _require_proof_receipt(proof, name, reasons):
            return False
        ok = True
        for key, expected, code in (
            ("github_repo", source["github_repo"], "SOURCE_REPO_MISMATCH"),
            ("source_commit", source["source_commit"], "MISMATCHED_REVISION"),
            ("build_workflow", source["build_workflow"], "BUILD_WORKFLOW_MISMATCH"),
            ("build_workflow_run_id", source["build_workflow_run_id"], "BUILD_RUN_MISMATCH"),
            ("artifact_sha256", source["artifact_sha256"], "ARTIFACT_DIGEST_MISMATCH"),
        ):
            ok &= _compare(proof, expected, "/source/" + key, reasons, differences, code)
        return True if ok else False

    if name == "tests_passed":
        expected_tests = manifest["evidence"]["tests"]
        if not expected_tests or any(test["sha256"] is None for test in expected_tests):
            reasons.append("TEST_EVIDENCE_UNKNOWN")
            return None
        if not _require_proof_receipt(proof, name, reasons) or not isinstance(proof.get("tests"), list):
            reasons.append("INVALID_TEST_EVIDENCE")
            return False
        expected = {test["id"]: test["sha256"] for test in expected_tests}
        actual = {test["id"]: test for test in proof["tests"]}
        if set(expected) != set(actual):
            differences.extend(exact_differences(
                [{"id": key, "sha256": value} for key, value in sorted(expected.items())],
                [{"id": key, "sha256": value["sha256"]} for key, value in sorted(actual.items())],
                "/evidence/tests",
            ))
            reasons.append("TEST_EVIDENCE_MISMATCH")
            return False
        for test_id, digest in sorted(expected.items()):
            if actual[test_id]["sha256"] != digest or actual[test_id]["passed"] is not True:
                differences.append({"path": "/evidence/tests/" + test_id,
                                    "expected": {"sha256": digest, "passed": True},
                                    "actual": actual[test_id], "reason": "TEST_EVIDENCE_MISMATCH"})
                reasons.append("TEST_EVIDENCE_MISMATCH")
                return False
        return True

    if name == "policy_authorized":
        authorization = manifest["evidence"]["authorization"]
        if authorization is None or authorization["publisher"] is None:
            reasons.append("AUTHORIZATION_UNKNOWN")
            return None
        if authorization["expires_at"] is None:
            reasons.append("AUTHORIZATION_EXPIRY_UNKNOWN")
            return None
        if manifest["evidence"]["provenance"] is None or manifest["evidence"]["license"] is None:
            reasons.append("PROVENANCE_OR_LICENSE_UNKNOWN")
            return None
        if not _require_proof_receipt(proof, name, reasons):
            return False
        ok = True
        for key, expected, code in (
            ("publisher", authorization["publisher"], "PUBLISHER_MISMATCH"),
            ("reference", authorization["reference"], "AUTHORIZATION_REFERENCE_MISMATCH"),
            ("expires_at", authorization["expires_at"], "AUTHORIZATION_EXPIRY_MISMATCH"),
            ("license", manifest["evidence"]["license"], "LICENSE_MISMATCH"),
            ("provenance", manifest["evidence"]["provenance"], "PROVENANCE_MISMATCH"),
        ):
            ok &= _compare(proof, expected, "/evidence/authorization/" + key if key in authorization else "/evidence/" + key,
                           reasons, differences, code)
        if not ok:
            return False
        if authorized_publishers is None:
            reasons.append("AUTHORIZATION_ALLOWLIST_UNKNOWN")
            return None
        if proof["publisher"] not in authorized_publishers:
            reasons.append("UNAUTHORIZED_PUBLISHER")
            return False
        expires = _timestamp(authorization["expires_at"], "/evidence/authorization/expires_at")
        if expires is None or expires <= now:
            reasons.append("EXPIRED_AUTHORIZATION")
            return False
        return True

    if name == "artifacts_match":
        if source["artifact_sha256"] is None:
            reasons.append("ARTIFACT_DIGEST_UNKNOWN")
            return None
        if not _require_proof_receipt(proof, name, reasons):
            return False
        ok = _compare(proof, source["artifact_sha256"], "/source/artifact_sha256",
                      reasons, differences, "ARTIFACT_DIGEST_MISMATCH")
        expected_inventory = sha256_json(artifact_inventory(manifest))
        ok &= _compare(proof, expected_inventory, "/artifacts/inventory_sha256",
                       reasons, differences, "ARTIFACT_INVENTORY_MISMATCH")
        return True if ok else False

    if name == "deployment_matches":
        deployment = manifest["deployment"]
        if deployment is None or any(deployment.get(key) is None for key in
                                     ("deployed_revision", "config_sha256")):
            reasons.append("DEPLOYMENT_EVIDENCE_UNKNOWN")
            return None
        if not _require_proof_receipt(proof, name, reasons):
            return False
        ok = True
        for key in ("target", "deployed_revision", "environment", "config_sha256"):
            ok &= _compare(proof, deployment[key], "/deployment/" + key,
                           reasons, differences, "DEPLOYMENT_MISMATCH")
        return True if ok else False

    if name == "runtime_healthy":
        deployment = manifest["deployment"]
        if deployment is None:
            reasons.append("RUNTIME_TARGET_UNKNOWN")
            return None
        if not _require_proof_receipt(proof, name, reasons):
            return False
        if proof.get("healthy") is not True:
            reasons.append("RUNTIME_UNAVAILABLE")
            return False
        if not _compare(proof, deployment["target"], "/deployment/target",
                        reasons, differences, "RUNTIME_TARGET_MISMATCH"):
            return False
        if proof.get("observed_at") is None:
            reasons.append("RUNTIME_OBSERVATION_UNKNOWN")
            return None
        _timestamp(proof["observed_at"], "/runtime/observed_at")
        return True

    if name == "evidence_fresh":
        if not _require_proof_receipt(proof, name, reasons):
            return False
        if proof.get("observed_at") is None:
            reasons.append("EVIDENCE_OBSERVATION_UNKNOWN")
            return None
        _timestamp(proof["observed_at"], "/evidence/observed_at")
        return True

    _error("UNKNOWN_CHECK", "unknown check", "/checks/name")


def _readback_view(refs, source):
    view = {"hf_repos": copy.deepcopy(refs)}
    for field in VOLATILE_READOUT_FIELDS:
        if field in source:
            view[field] = copy.deepcopy(source[field])
    # Keep absent and empty volatile containers equivalent for stable comparison.
    view.setdefault("hub_files", [])
    view.setdefault("runtime", {})
    return view


def _evaluate_hf_readback(record, manifest, reasons, differences, meta, receipt_verifier=None):
    # Lineage-only releases also require readback; an empty hf_repos list is
    # not an exemption when model_lineage is present.
    refs = hf_inventory(manifest)
    if not release_inventory_complete(manifest):
        if record is not None and record["status"] == "FAIL":
            reasons.append(record["proof"].get("reason", "HF_READBACK_FAILED"))
            meta.update({"status": "HF_READBACK_FAILED", "identity": False, "exact": False})
            return False
        reasons.append("INCOMPLETE_HF_INVENTORY")
        meta.update({"status": "UNKNOWN", "identity": None, "exact": None})
        return None
    if record is None or record["status"] == "UNKNOWN":
        if refs:
            reasons.append("HF_READBACK_UNKNOWN")
            meta["status"] = "UNKNOWN"
            return None
        meta.update({"status": "EXACT", "identity": True, "exact": True})
        return True
    if record["status"] == "FAIL":
        reasons.append(record["proof"].get("reason", "HF_READBACK_FAILED"))
        meta.update({"status": "HF_READBACK_FAILED", "identity": False, "exact": False})
        return False
    proof = record["proof"]
    receipt_result = _resolve_proof_receipt(proof, "hf_readback", receipt_verifier, reasons)
    if receipt_result is not True:
        if receipt_result is None:
            meta.update({"status": "UNKNOWN", "identity": None, "exact": None})
            return None
        meta.update({"status": "INVALID_EVIDENCE", "identity": False, "exact": False})
        return False
    if "repos" not in proof:
        reasons.append("HF_READBACK_REPOS_MISSING")
        meta.update({"status": "INVALID_EVIDENCE", "identity": False, "exact": False})
        return False
    expected_digest = hf_inventory_digest(manifest)
    if not _compare(proof, expected_digest, "/hf_repos/inventory_sha256",
                    reasons, differences, "HF_READBACK_DIGEST_MISMATCH"):
        meta.update({"status": "STABLE_CONTENT_CONFLICT", "identity": False, "exact": False})
        return False

    intended = _readback_view(hf_inventory(manifest), manifest)
    observed = _readback_view(proof["repos"], proof)
    intended_stable = release_identity_payload(intended)
    observed_stable = release_identity_payload(observed)
    if intended_stable != observed_stable:
        differences.extend(exact_differences(intended_stable, observed_stable))
        meta["differences"] = publication_differences(observed, intended)
        reasons.extend(["STABLE_CONTENT_CONFLICT", "HF_READBACK_MISMATCH"])
        meta.update({"status": "STABLE_CONTENT_CONFLICT", "identity": False, "exact": False})
        return False

    volatile = publication_differences(observed, intended)
    if volatile:
        meta.update({
            "status": "PUBLICATION_LAG", "identity": True, "exact": False,
            "differences": volatile,
        })
        reasons.append("PUBLICATION_LAG")
        for item in volatile:
            differences.append({
                "path": "/" + item["field"], "expected": item["intended"],
                "actual": item["existing"], "reason": "PUBLICATION_LAG",
            })
        # Volatile lag is a transient HOLD, not a stable-content failure.  A
        # later exact readback may qualify; stable mismatches return False above.
        return None
    meta.update({
        "status": "EXACT", "identity": True, "exact": True, "differences": [],
    })
    return True


def merge_decisions(earlier, later):
    """Merge observations without allowing a later success to erase a failure.

    Explicit failures are sticky for the same release.  Successful states are
    monotonic (BUILD_VERIFIED -> DEPLOYED_VERIFIED -> PRODUCTION_READY), while
    an UNKNOWN/HOLD observation may be superseded by stronger evidence.
    """
    if earlier.get("release_id") != later.get("release_id"):
        _error("RELEASE_ID_MISMATCH", "cannot merge decisions for different releases")
    if earlier.get("manifest_sha256") != later.get("manifest_sha256"):
        # Volatile retries have the same stable release ID but different exact
        # bytes.  Never return the old digest's decision.  Preserve a prior
        # failure on the new decision while keeping its current evidence/digest.
        if earlier.get("failure_latched") or earlier.get("status") == DENIED:
            merged = copy.deepcopy(later)
            merged["status"] = earlier.get("status")
            merged["failure_latched"] = True
            merged["admit"] = admission_formula(merged.get("checks", {}))
            merged["qualified"] = False
            if later.get("status") in {BUILD_VERIFIED, DEPLOYED_VERIFIED, PRODUCTION_READY}:
                merged["suppressed_later_status"] = later.get("status")
            merged["reasons"] = sorted(set(
                earlier.get("reasons", []) + later.get("reasons", [])
                + (["LATER_SUCCESS_SUPPRESSED"] if later.get("status") in {
                    BUILD_VERIFIED, DEPLOYED_VERIFIED, PRODUCTION_READY,
                } else [])
            ))
            merged["decision_sha256"] = sha256_json({k: v for k, v in merged.items() if k != "decision_sha256"})
            return merged
        return copy.deepcopy(later)
    if earlier.get("failure_latched") or earlier.get("status") == DENIED:
        # Repeated failures/UNKNOWN observations are idempotent.  Only a later
        # successful state adds suppression metadata; it still cannot remove
        # the earlier failure or qualify the release.
        if later.get("status") not in {BUILD_VERIFIED, DEPLOYED_VERIFIED, PRODUCTION_READY}:
            return copy.deepcopy(earlier)
        merged = copy.deepcopy(earlier)
        merged["admit"] = admission_formula(merged.get("checks", {}))
        merged["qualified"] = False
        merged["suppressed_later_status"] = later.get("status")
        merged["reasons"] = sorted(set(merged.get("reasons", []) + ["LATER_SUCCESS_SUPPRESSED"]))
        merged["decision_sha256"] = sha256_json({k: v for k, v in merged.items() if k != "decision_sha256"})
        return merged
    if later.get("failure_latched") or later.get("status") == DENIED:
        return copy.deepcopy(later)
    if later.get("publication_status") in {"PUBLICATION_LAG", "UNKNOWN"} \
            or any(value == "UNKNOWN" for value in later.get("checks", {}).values()) \
            or later.get("hf_readback") == "UNKNOWN" or later.get("rollback_replay") == "UNKNOWN":
        # Never hide a later incomplete/lagging observation behind an earlier
        # approval.  A complete successful observation can supersede this HOLD.
        return copy.deepcopy(later)
    rank = {HOLD: 0, BUILD_VERIFIED: 1, DEPLOYED_VERIFIED: 2, PRODUCTION_READY: 3}
    if rank.get(earlier.get("status"), 0) >= rank.get(later.get("status"), 0):
        return copy.deepcopy(earlier)
    return copy.deepcopy(later)


def admission_formula(checks):
    """The exact eight-conjunct admission formula; UNKNOWN never qualifies."""
    return all(checks.get(name) is True for name in ADMISSION_CHECKS)


def _rollback_result(manifest, rollback_validator, approved_rollback_targets, reasons):
    target = manifest["rollback_target"]
    if target is None:
        reasons.append("ROLLBACK_TARGET_UNKNOWN")
        return None

    # Evaluate the allowlist first.  A caller-supplied validator is an
    # additional check, never a way to bypass a mismatched deployment binding.
    binding_result = None
    binding_present = approved_rollback_targets is not None
    mismatch = False
    if binding_present:
        key = (target["release_id"], target["manifest_sha256"])
        pair_only = False
        for entry in approved_rollback_targets:
            if not isinstance(entry, (tuple, list)) or len(entry) < 2 or tuple(entry[:2]) != key:
                continue
            if len(entry) < 4:
                pair_only = True
                continue
            if entry[2] == target["deployment_target"] and entry[3] == target["deployed_revision"]:
                binding_result = True
                break
            mismatch = True
        if binding_result is not True:
            binding_result = False if mismatch else (None if pair_only else False)
            if binding_result is None:
                reasons.append("ROLLBACK_DEPLOYMENT_BINDING_UNKNOWN")
            elif mismatch:
                reasons.append("ROLLBACK_TARGET_MISMATCH")

    validator_present = callable(rollback_validator)
    if not binding_present:
        # A callback is not an authenticated approval record.  Without the
        # four-part allowlist there is no basis for PRODUCTION_READY, even if
        # the callback returns True.
        reasons.append(
            "ROLLBACK_APPROVAL_UNKNOWN" if validator_present else "ROLLBACK_VALIDATOR_UNKNOWN"
        )
        return None

    validator_result = None
    invalid_verdict = False
    if validator_present:
        try:
            verdict = rollback_validator(copy.deepcopy(target))
        except Exception:
            verdict = False
        if verdict is True or verdict is False or verdict is None:
            validator_result = verdict
        else:
            invalid_verdict = True

    if not validator_present:
        result = binding_result
    elif binding_result is False or validator_result is False:
        result = False
    elif binding_result is True and validator_result is True:
        result = True
    else:
        # In particular, pair-only approval stays UNKNOWN even when a
        # validator returns True; UNKNOWN never satisfies admission.
        result = None

    if invalid_verdict:
        reasons.append("INVALID_ROLLBACK_VERDICT")
        return False
    if result is True:
        return True
    if result is False:
        if "ROLLBACK_TARGET_MISMATCH" not in reasons:
            reasons.append("ROLLBACK_NOT_APPROVED")
        return False
    if result is None:
        if "ROLLBACK_DEPLOYMENT_BINDING_UNKNOWN" not in reasons:
            reasons.append("ROLLBACK_APPROVAL_UNKNOWN")
        return None
    # Defensive fail-closed fallback for an unexpected callback result.
    reasons.append("INVALID_ROLLBACK_VERDICT")
    return False


def verify_admission(signed_manifest, signed_evidence, *, signature_verifier=None,
                     evidence_signature_verifier=None, authorized_publishers=None,
                     now=None, evidence_ttl_seconds=300, rollback_validator=None,
                     approved_rollback_targets=None, previous=None, receipt_verifier=None):
    """Verify signed metadata and return a deterministic, fail-closed decision.

    External source/build/HF/runtime adapters are intentionally not invoked.
    They must supply signed evidence bundles; this function checks their
    binding, digests, freshness, policy, and exact differences offline.
    """
    evaluated = _now(now)
    evaluated_text = evaluated.isoformat(timespec="seconds").replace("+00:00", "Z")
    try:
        if isinstance(evidence_ttl_seconds, bool) or not isinstance(evidence_ttl_seconds, (int, float)) \
                or not math.isfinite(evidence_ttl_seconds) or evidence_ttl_seconds < 0:
            _error("INVALID_TTL", "evidence TTL must be finite and non-negative")
        manifest = open_signed_record(
            signed_manifest, signature_verifier, MANIFEST_SCHEMA, kind="manifest",
        )
        manifest = prepare_manifest(manifest)
    except ReleaseError as exc:
        return _error_decision(exc, evaluated_at=evaluated_text, previous=previous)

    try:
        verifier = evidence_signature_verifier or signature_verifier
        bundle = open_signed_record(
            signed_evidence, verifier, EVIDENCE_SCHEMA, kind="evidence",
        )
        validate_evidence_bundle(bundle)
    except ReleaseError as exc:
        return _error_decision(exc, manifest=manifest, evaluated_at=evaluated_text, previous=previous)

    reasons = []
    differences = []
    checks = {name: None for name in ADMISSION_CHECKS}
    if bundle["manifest_sha256"] != manifest_digest(manifest):
        reasons.append("EVIDENCE_MANIFEST_MISMATCH")
        differences.append({"path": "/manifest_sha256", "expected": manifest_digest(manifest),
                            "actual": bundle["manifest_sha256"], "reason": "EVIDENCE_MANIFEST_MISMATCH"})
        result = _decision(manifest, checks, reasons, differences, status=DENIED,
                           failure_latched=True, evaluated_at=evaluated_text,
                           previous_status=previous and previous.get("status"))
        return merge_decisions(previous, result) if previous is not None else result

    records = {check["name"]: check for check in bundle["checks"]}
    observed_at = _timestamp(bundle["observed_at"], "/observed_at", allow_none=True)
    issued_at = _timestamp(manifest["issued_at"], "/issued_at", allow_none=True)
    expires_at = _timestamp(manifest["expires_at"], "/expires_at", allow_none=True)
    manifest_fresh = True
    if issued_at is None or expires_at is None:
        manifest_fresh = None
        reasons.append("MANIFEST_TIMESTAMP_UNKNOWN")
    elif evaluated < issued_at or evaluated >= expires_at:
        manifest_fresh = False
        reasons.append("STALE_MANIFEST")
    evidence_age = None
    if observed_at is None:
        evidence_age = None
    else:
        evidence_age = (evaluated - observed_at).total_seconds()
    bundle_fresh = evidence_age is not None and 0 <= evidence_age <= evidence_ttl_seconds

    for name in ADMISSION_CHECKS:
        record = records.get(name)
        if record is None:
            reasons.append("MISSING_" + name.upper())
            checks[name] = None
            continue
        if record["status"] == "UNKNOWN":
            reasons.append(name.upper() + "_UNKNOWN")
            checks[name] = None
            continue
        if record["status"] == "FAIL":
            checks[name] = False
            reasons.append(record["proof"].get("reason", name.upper() + "_FAILED"))
            continue
        try:
            checks[name] = _pass_check(name, record["proof"], manifest, evaluated,
                                       authorized_publishers, reasons, differences,
                                       receipt_verifier=receipt_verifier)
        except ReleaseError as exc:
            checks[name] = False
            reasons.append(exc.code)
            differences.append(exc.as_difference())

    runtime_record = records.get("runtime_healthy")
    if runtime_record is not None and runtime_record["status"] == "PASS":
        runtime_time = runtime_record["proof"].get("observed_at")
        if runtime_time is not None:
            if observed_at is None:
                checks["runtime_healthy"] = None
                reasons.append("RUNTIME_OBSERVATION_UNKNOWN")
            elif runtime_time != bundle["observed_at"]:
                checks["runtime_healthy"] = False
                reasons.append("RUNTIME_TIMESTAMP_MISMATCH")
                differences.append({"path": "/runtime/observed_at", "expected": bundle["observed_at"],
                                    "actual": runtime_time, "reason": "RUNTIME_TIMESTAMP_MISMATCH"})
            elif not bundle_fresh:
                checks["runtime_healthy"] = False
                reasons.append("STALE_RUNTIME")

    readback_meta = {
        "status": "UNKNOWN", "identity": None, "exact": None, "differences": [],
    }
    hf_readback = _evaluate_hf_readback(
        records.get("hf_readback"), manifest, reasons, differences, readback_meta,
        receipt_verifier=receipt_verifier,
    )
    if hf_readback is not True and checks["artifacts_match"] is True:
        checks["artifacts_match"] = False if hf_readback is False else None
        if hf_readback is None:
            reasons.append("ARTIFACTS_MATCH_UNKNOWN_WITHOUT_HF_READBACK")
    if not release_inventory_complete(manifest) and checks["artifacts_match"] is True:
        checks["artifacts_match"] = None
        reasons.append("INCOMPLETE_ARTIFACT_INVENTORY")

    fresh_record = records.get("evidence_fresh")
    if fresh_record is not None and fresh_record["status"] == "PASS":
        proof_time = fresh_record["proof"].get("observed_at")
        if proof_time is not None and observed_at is not None and proof_time != bundle["observed_at"]:
            checks["evidence_fresh"] = False
            reasons.append("EVIDENCE_TIMESTAMP_MISMATCH")
            differences.append({"path": "/observed_at", "expected": bundle["observed_at"],
                                "actual": proof_time, "reason": "EVIDENCE_TIMESTAMP_MISMATCH"})
    if manifest_fresh is False or bundle_fresh is False:
        checks["evidence_fresh"] = False
        if not bundle_fresh:
            reasons.append("STALE_EVIDENCE")
    elif manifest_fresh is None or observed_at is None:
        if checks["evidence_fresh"] is True:
            checks["evidence_fresh"] = None
            reasons.append("EVIDENCE_FRESHNESS_UNKNOWN")
    elif checks["evidence_fresh"] is True and not bundle_fresh:
        checks["evidence_fresh"] = False

    rollback_replay = _rollback_result(manifest, rollback_validator,
                                       approved_rollback_targets, reasons)

    explicit_failure = any(value is False for value in checks.values()) or hf_readback is False or rollback_replay is False
    all_admit = admission_formula(checks)
    build_ok = all(checks[name] is True for name in (
        "source_verified", "build_attested", "tests_passed", "artifacts_match",
    ))
    deployed_ok = build_ok and all(checks[name] is True for name in (
        "policy_authorized", "deployment_matches", "runtime_healthy",
    ))
    if explicit_failure:
        status = DENIED
    elif all_admit and hf_readback is True and rollback_replay is True \
            and manifest["deployment"] is not None \
            and manifest["deployment"]["environment"] == "production":
        status = PRODUCTION_READY
    elif deployed_ok:
        status = DEPLOYED_VERIFIED
    elif build_ok:
        status = BUILD_VERIFIED
    elif any(value is None for value in checks.values()) or hf_readback is None or rollback_replay is None:
        status = HOLD
    else:
        status = DENIED

    # Keep the public admit value exactly the required eight-conjunct formula.
    # Rollback/HF failures still latch DENIED and prevent qualification, but do
    # not silently redefine the documented admit calculation.
    admit = all_admit
    qualified = status == PRODUCTION_READY and admit and not explicit_failure
    result = _decision(
        manifest, checks, reasons, differences, status=status, admit=admit,
        qualified=qualified, hf_readback=hf_readback, rollback_replay=rollback_replay,
        failure_latched=explicit_failure, evaluated_at=evaluated_text,
        previous_status=previous and previous.get("status"),
        publication_status=readback_meta["status"],
        publication_differences=readback_meta["differences"],
        release_identity_readback=readback_meta["identity"],
        exact_byte_readback=readback_meta["exact"],
    )
    if previous is not None:
        result = merge_decisions(previous, result)
    return result


# A descriptive alias for callers that prefer the noun used in the CLI docs.
verify_release_admission = verify_admission

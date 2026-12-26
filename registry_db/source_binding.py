"""Parse source-binding declarations without confusing typed pins with producer proof.

A verified_pin in this module is only an admissible source revision identity
for comparison. It does not verify the referenced artifact bytes, publisher,
rights, training, evaluation, or runtime.
"""
import re

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
SLUG = re.compile(r"^[A-Za-z0-9_.-]+$")
CARD = "szl.hf-card-source-binding/v1"
PUBLICATION = "szl.github-to-huggingface-source/v1"
KNOWN = frozenset({CARD, PUBLICATION})
KINDS = frozenset({"model", "dataset", "space", "kernel"})


def nonzero_hex(value, pattern):
    return isinstance(value, str) and bool(pattern.fullmatch(value)) and any(c != "0" for c in value)


def exact_slug(value):
    return isinstance(value, str) and value not in (".", "..") and bool(SLUG.fullmatch(value))


def github_asset_id(repository):
    """Reject rather than silently map a foreign/malformed repository by basename."""
    if not isinstance(repository, str):
        return None
    parts = repository.split("/")
    if len(parts) != 2 or parts[0] != "szl-holdings" or not exact_slug(parts[1]):
        return None
    return f"github_repo:{repository}"


def typed_hf_id(kind, repo_id):
    if not isinstance(kind, str) or kind not in KINDS or not isinstance(repo_id, str):
        return None
    parts = repo_id.split("/")
    if len(parts) != 2 or parts[0] != "SZLHOLDINGS" or not exact_slug(parts[1]):
        return None
    return f"hf_{kind}:{repo_id}"


def exact_digest_map(digests):
    return (
        isinstance(digests, dict) and bool(digests)
        and all(isinstance(path, str) and path and nonzero_hex(value, HEX64)
                for path, value in digests.items())
    )


def admissible_pin(schema, repository, revision, target, target_type, digests,
                   expected_kind, expected_repo_id):
    expected = typed_hf_id(expected_kind, expected_repo_id)
    return bool(
        isinstance(schema, str) and schema in KNOWN
        and github_asset_id(repository) is not None
        and nonzero_hex(revision, HEX40)
        and expected is not None
        and typed_hf_id(target_type, target) == expected
        and exact_digest_map(digests)
    )


def parse(doc, *, expected_kind=None, expected_repo_id=None):
    """Return a declared pin or a strictly typed source-comparison pin.

    Missing context, unknown schemas and unverifiable target/digest claims
    cannot be verified. Invalid/foreign sources are never mapped by basename.
    """
    if not isinstance(doc, dict):
        return None
    schema = doc.get("schema")
    schema = schema if isinstance(schema, str) else None
    src = doc.get("source")
    if not isinstance(src, dict):
        return None
    repository = src.get("repository")
    if github_asset_id(repository) is None:
        return None
    revision = src.get("revision")
    revision = revision if isinstance(revision, str) and revision else None
    # Field names are schema-specific. Do not merge an unrelated target
    # with the recognized schema or silently accept conflicting aliases.
    if schema == CARD:
        target_fields = doc.get("target")
        files = src.get("assets")
        id_key, type_key = "repo_id", "repo_type"
        conflicting = "destination" in doc or "managedFiles" in doc
    elif schema == PUBLICATION:
        target_fields = doc.get("destination")
        files = doc.get("managedFiles")
        id_key, type_key = "repoId", "repoType"
        conflicting = "target" in doc or "assets" in src
    else:
        target_fields = files = None
        id_key, type_key = "repo_id", "repo_type"
        conflicting = True
    target_fields = target_fields if isinstance(target_fields, dict) else {}
    target = target_fields.get(id_key)
    target_type = target_fields.get(type_key)
    target = target if isinstance(target, str) else None
    target_type = target_type if isinstance(target_type, str) else None
    conflicting |= any(key in target_fields for key in (
        "repoId" if id_key == "repo_id" else "repo_id",
        "repoType" if type_key == "repo_type" else "repo_type",
    ))
    digests = {path: meta.get("sha256") if isinstance(meta, dict) else None
               for path, meta in files.items()} if isinstance(files, dict) else {}
    digests = digests if exact_digest_map(digests) and not conflicting else None
    verified = admissible_pin(schema, repository, revision, target, target_type,
                              digests, expected_kind, expected_repo_id)
    return {
        "schema": schema,
        "schema_recognised": schema in KNOWN,
        "pin_repository": repository,
        "pin_revision": revision,
        "pin_asset_digests": digests,
        "pin_target": target,
        "pin_target_type": target_type,
        "upstream_repo": repository.split("/", 1)[1],
        "grade": "verified_pin" if verified else "declared",
        "binding_kind": "source_binding_json",
        "pinned_ref": revision,
    }


def snapshot_binding_grade(binding):
    """Recheck the typed identity at the loader boundary, including old snapshots.

    None means no safe source/target association. Legacy snapshots without
    schema/type evidence are declarations only until re-ingested.
    """
    upstream = github_asset_id(binding.get("pin_repository"))
    if upstream is None or upstream != binding.get("upstream_asset_id"):
        return None
    aid = binding.get("asset_id")
    if not isinstance(aid, str) or ":" not in aid:
        return None
    kind, hid = aid.split(":", 1)
    kind = kind.removeprefix("hf_")
    if typed_hf_id(kind, hid) != aid:
        return None
    valid = (
        binding.get("pinned_ref") == binding.get("pin_revision")
        and admissible_pin(binding.get("pin_schema"), binding.get("pin_repository"),
                           binding.get("pin_revision"), binding.get("pin_target"),
                           binding.get("pin_target_type"), binding.get("pin_asset_digests"),
                           kind, hid)
    )
    return "verified_pin" if valid and binding.get("grade") == "verified_pin" else "declared"

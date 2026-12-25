"""Offline structural validator for owner-supplied pointer review plans.

This is not source/rights verification, a publisher, or an archive executor.
Only aggregate review counts are printed; no record identities are emitted.
"""
import argparse
import collections
import datetime
import json
import re

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 10000
SHA = re.compile(r"[0-9a-f]{40}")
GH = re.compile(r"szl-holdings/[A-Za-z0-9_.-]+")
HF = re.compile(r"SZLHOLDINGS/[A-Za-z0-9_.-]+")
PLAN_FIELDS = {"schema", "audience", "as_of", "scope", "counts", "count", "records"}
ROW_FIELDS = {"github_id", "github_repo", "head", "visibility", "archived", "README_role",
              "tree_sha", "file_count", "role_counts", "tree_audit_state",
              "historical_decision_same_readme", "recommendation", "target", "mutation_allowed"}
TARGET_FIELDS = {"type", "id", "revision", "revision_20261224", "visibility_20261224",
                 "current_visibility_20261225", "artifact_filename_class_20261225",
                 "candidate_match_basis", "producer_source_hint_legacy", "producer_verified",
                 "operational_readiness", "public_projection_eligible"}
FILE_ROLES = {"artifact", "container", "documentation", "source", "test", "text", "workflow"}
POINTER_ACTIONS = {
    "REVIEW_MODEL_POINTER_FIRST": "model",
    "REVIEW_DATASET_POINTER_SECOND": "dataset",
}
OTHER_ACTIONS = {
    "PRESERVE_ARCHIVE", "HOLD_UNRESOLVED_POINTER",
    "HOLD_PYPI_COMPATIBILITY", "KEEP_APP_UNTIL_RUNTIME_AND_WRITER_PARITY",
    "HOLD_SCOPE_OR_SOURCE", "KEEP_DISTINCT", "KEEP_SHARE_CONTRACT_ONLY",
    "REVIEW_REDIRECT_NOT_ARCHIVE", "HOLD_PRIOR_SCOPE_OR_EVIDENCE",
    "KEEP_SOURCE_PENDING_DEPENDENCY_REVIEW",
}

SOURCE_ACTIONS = {"KEEP_DISTINCT", "KEEP_SHARE_CONTRACT_ONLY", "REVIEW_REDIRECT_NOT_ARCHIVE",
                  "HOLD_PRIOR_SCOPE_OR_EVIDENCE", "KEEP_SOURCE_PENDING_DEPENDENCY_REVIEW"}
ROLE_ACTIONS = {
    "HF_MIRROR_DECLARED": set(POINTER_ACTIONS) | {"HOLD_UNRESOLVED_POINTER"},
    "PYPI_MIRROR_DECLARED": {"HOLD_PYPI_COMPATIBILITY"},
    "APP_SPACE_DECLARED": {"KEEP_APP_UNTIL_RUNTIME_AND_WRITER_PARITY"},
    "STATIC_SPACE_DECLARED": {"KEEP_APP_UNTIL_RUNTIME_AND_WRITER_PARITY"},
    "SCAFFOLD_DECLARED": {"HOLD_SCOPE_OR_SOURCE"},
    "README_UNAVAILABLE": {"HOLD_SCOPE_OR_SOURCE"},
    "OTHER_SOURCE_REVIEW": SOURCE_ACTIONS,
}


class InvalidPlan(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise InvalidPlan(code)


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def valid_sha(value):
    return matches(SHA, value) and value != "0" * 40


def valid_repo(pattern, value):
    if not matches(pattern, value):
        return False
    slug = value.split("/")[1]
    if slug in {".", ".."} or slug.startswith("-") or slug.endswith((".", "-")):
        return False
    if pattern is HF:
        return len(slug) <= 96 and not slug.startswith(".") and "--" not in slug and ".." not in slug
    return len(slug) <= 100


def optional_strings(record, fields):
    return all(k not in record or record[k] is None or isinstance(record[k], str) for k in fields)


def optional_enum(record, name, allowed):
    return name not in record or record[name] is None or (
        isinstance(record[name], str) and record[name] in allowed
    )


def valid_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def validate(plan):
    require(isinstance(plan, dict) and set(plan) <= PLAN_FIELDS, "PLAN_FIELDS")
    require("as_of" not in plan or valid_date(plan["as_of"]), "PLAN_METADATA")
    if "scope" in plan:
        require(isinstance(plan["scope"], dict)
                and all(isinstance(k, str) and isinstance(v, str) for k, v in plan["scope"].items()), "SCOPE_METADATA")
    require(("count" in plan) != ("counts" in plan), "COUNT_FORM")
    require(plan.get("schema") == "szl.pointer-consolidation-review/v1", "SCHEMA")
    require(plan.get("audience") == "OWNER_ONLY_CONTAINS_PRIVATE_METADATA", "AUDIENCE")
    rows = plan.get("records")
    require(isinstance(rows, list) and 0 < len(rows) <= MAX_ROWS, "ROWS")
    ids, names, targets = set(), set(), set()
    counts = collections.Counter()
    for row in rows:
        require(isinstance(row, dict) and set(row) <= ROW_FIELDS, "ROW_FIELDS")
        require(optional_enum(row, "visibility", {"public", "private", "internal", "UNKNOWN"})
                and optional_enum(row, "tree_audit_state", {"PASS", "WARN", "FAIL", "UNKNOWN"})
                and optional_strings(row, {"historical_decision_same_readme"}), "ROW_METADATA")
        rid, repo = row.get("github_id"), row.get("github_repo")
        require(isinstance(rid, str) and rid.isascii() and rid.isdigit()
                and 0 < len(rid) <= 20 and int(rid) > 0 and str(int(rid)) == rid, "GITHUB_ID")
        require(valid_repo(GH, repo), "GITHUB_REPO")
        require(rid not in ids and repo.casefold() not in names, "DUPLICATE_GITHUB")
        ids.add(rid)
        names.add(repo.casefold())
        require(valid_sha(row.get("head")) and valid_sha(row.get("tree_sha")), "GITHUB_PIN")
        require(row.get("mutation_allowed") is False, "MUTATION_AUTHORITY")
        require(type(row.get("archived")) is bool, "ARCHIVED_TYPE")
        action = row.get("recommendation")
        require(isinstance(action, str) and action in set(POINTER_ACTIONS) | OTHER_ACTIONS, "ACTION")
        require((action == "PRESERVE_ARCHIVE") == row["archived"], "ARCHIVE_STATE")
        role = row.get("README_role")
        require(isinstance(role, str) and role in ROLE_ACTIONS, "ROW_ROLE")
        require(row["archived"] or action in ROLE_ACTIONS[role], "ROLE_ACTION")
        files = row.get("file_count")
        role_counts = row.get("role_counts")
        require(type(files) is int and files >= 0 and isinstance(role_counts, dict)
                and set(role_counts) <= FILE_ROLES
                and all(type(v) is int and v > 0 for v in role_counts.values())
                and sum(role_counts.values()) == files, "FILE_ROLE_COUNTS")
        if role == "HF_MIRROR_DECLARED":
            require(files == 1 and role_counts == {"documentation": 1}, "NOT_DOCUMENTATION_ONLY")
        target = row.get("target")
        if action in POINTER_ACTIONS:
            require(not row["archived"] and role == "HF_MIRROR_DECLARED", "POINTER_ROLE")
            require(type(row.get("file_count")) is int and row["file_count"] == 1
                    and row.get("role_counts") == {"documentation": 1}
                    and type(row["role_counts"]["documentation"]) is int, "NOT_DOCUMENTATION_ONLY")
            require(isinstance(target, dict) and set(target) <= TARGET_FIELDS, "TARGET_FIELDS")
            require(optional_enum(target, "visibility_20261224", {"public", "private", "UNKNOWN"})
                    and optional_enum(target, "current_visibility_20261225", {"public", "private_side_observed", "RECHECK_REQUIRED"})
                    and optional_strings(target, {"artifact_filename_class_20261225", "candidate_match_basis", "producer_source_hint_legacy"}), "TARGET_METADATA")
            typed_id = target.get("id")
            require(target.get("type") == POINTER_ACTIONS[action] and valid_repo(HF, typed_id), "TYPED_TARGET")
            require(repo.split("/")[1] == typed_id.split("/")[1], "NAME_MISMATCH")
            pins = [target[k] for k in ("revision", "revision_20261224") if k in target]
            require(len(pins) == 1 and valid_sha(pins[0]), "HF_PIN")
            key = (target["type"], typed_id.casefold())
            require(key not in targets, "DUPLICATE_TARGET")
            targets.add(key)
            require(target.get("producer_verified") is False
                    and target.get("operational_readiness") == "UNKNOWN"
                    and target.get("public_projection_eligible") is False, "UNPROVEN_PROMOTION")
        else:
            require(target is None, "UNEXPECTED_TARGET")
            if role == "HF_MIRROR_DECLARED" and not row["archived"]:
                require(action == "HOLD_UNRESOLVED_POINTER", "POINTER_NOT_CLASSIFIED")
        counts[action] += 1
    # Both full and selected model-only snapshots are review inputs. Recompute counts.
    if "counts" in plan:
        require(isinstance(plan["counts"], dict)
                and all(type(v) is int for v in plan["counts"].values())
                and plan["counts"] == dict(counts), "COUNTS_MISMATCH")
    elif "count" in plan:
        require(type(plan["count"]) is int and plan["count"] == len(rows), "COUNT_MISMATCH")
    else:
        raise InvalidPlan("COUNTS_MISSING")
    return {
        "schema": "szl.pointer-consolidation-structural-result/v1",
        "scope": "REVIEW_ONLY_OWNER_INPUT",
        "rows": len(rows),
        "counts": dict(sorted(counts.items())),
        "archive_authority": False,
        "public_projection_authority": False,
        "producer_or_runtime_verified": False,
    }


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def reject_constant(_value):
    raise InvalidPlan("NONFINITE_JSON")


def bounded_int(value):
    require(len(value.lstrip("-")) <= 12, "JSON_INTEGER_LIMIT")
    return int(value)


def load_plan(path):
    with open(path, "rb") as file:
        data = file.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES, "JSON_SIZE_LIMIT")
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_constant=reject_constant, parse_float=reject_constant,
                      parse_int=bounded_int)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review_plan")
    args = parser.parse_args()
    try:
        result = validate(load_plan(args.review_plan))
    except (ValueError, OSError, UnicodeError, RecursionError):
        # Do not leak private record values or file paths through error output.
        print("INVALID_REVIEW_PLAN")
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

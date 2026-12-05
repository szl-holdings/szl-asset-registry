"""Validate asset_map.json structure and typed identity conformance.

This standalone structural gate remains active under Python optimization.
Legacy source hints are not producer provenance; the independent coverage
and provenance gates remain mandatory for their respective claims.
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

ID_SEGMENT = r"[A-Za-z0-9][A-Za-z0-9._-]*"
PIN_KEY_RE = re.compile(
    r"(models|datasets|spaces)/(" + ID_SEGMENT + "/" + ID_SEGMENT + r")"
)
KINDS = ("models", "datasets", "spaces")
METHODS = ("name", "card", "override", "unmapped")
FAMS = {
    "laptop-lora-training",
    "candidate-eval-20261104",
    "run-artifact-store",
    "corpus-benchmark",
    "marketing-surface",
    "other",
}


class ValidationError(ValueError):
    """Input is invalid; the structural gate must fail closed."""


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON object key")
        result[key] = value
    return result


def check_counts(actual, expected, field):
    require(isinstance(actual, dict), field + " must be an object")
    require(set(actual) == set(expected), field + " keys mismatch")
    for key, count in expected.items():
        require(
            type(actual[key]) is int and actual[key] == count,
            field + "." + key + " mismatch",
        )


def validate_map(document):
    """Return derived counts; raise ValidationError for invalid input."""
    require(isinstance(document, dict), "asset map must be an object")
    assets = document.get("assets")
    require(isinstance(assets, list), "assets must be a list")
    require(isinstance(document.get("generated"), str), "generated must be a string")

    seen = set()
    stats = Counter()
    families = Counter()
    for index, row in enumerate(assets):
        where = "assets[%d]" % index
        require(isinstance(row, dict), where + " must be an object")
        kind = row.get("type")
        asset_id = row.get("id")
        family = row.get("family")
        method = row.get("method")
        require(kind in KINDS, where + ".type invalid")
        require(
            isinstance(asset_id, str)
            and PIN_KEY_RE.fullmatch("%s/%s" % (kind, asset_id)) is not None,
            where + " composite identity grammar invalid",
        )
        require(
            isinstance(family, str) and family in FAMS, where + ".family invalid"
        )
        require(method in METHODS, where + ".method invalid")
        require(type(row.get("private")) is bool, where + ".private invalid")
        require("source_repo" in row, where + ".source_repo missing")
        identity = (kind, asset_id)
        require(identity not in seen, where + " duplicate typed identity")
        seen.add(identity)
        source = row["source_repo"]
        if method == "unmapped":
            require(source is None, where + " unmapped source must be null")
            families[family] += 1
        else:
            require(
                isinstance(source, str) and bool(source.strip()),
                where + " mapped source must be a nonempty string",
            )
        stats[method] += 1

    unmapped = stats["unmapped"]
    mapped = len(assets) - unmapped
    coverage = {"total": len(assets), "mapped": mapped, "unmapped": unmapped}
    check_counts(document.get("coverage"), coverage, "coverage")
    check_counts(document.get("stats"), {m: stats[m] for m in METHODS}, "stats")
    check_counts(document.get("unmapped_family_counts"), dict(families), "unmapped_family_counts")
    return coverage


def main():
    try:
        with Path("asset_map.json").open(encoding="utf-8") as handle:
            document = json.load(handle, object_pairs_hook=unique_object)
        counts = validate_map(document)
    except (OSError, ValueError, RecursionError) as exc:
        # Avoid echoing asset rows, private identities or filesystem paths.
        reason = str(exc) if isinstance(exc, ValidationError) else type(exc).__name__
        print("VALIDATE HOLD: " + reason, file=sys.stderr)
        return 1
    print(
        "VALIDATE OK assets=%d mapped=%d unmapped=%d unique_identities=%d grammar_misses=0"
        % (counts["total"], counts["mapped"], counts["unmapped"], counts["total"])
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

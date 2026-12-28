"""Compare the reviewed P2 catalog to anonymous Hub metadata. Never publish."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import http.client
import json
import sys
import time

if __package__:
    from . import observe_anonymous_hub as hub
    from .browse_public_catalog import Catalog
else:
    import observe_anonymous_hub as hub
    from browse_public_catalog import Catalog


KINDS = {"hf_model": "models", "hf_dataset": "datasets",
         "hf_space": "spaces", "hf_kernel": "kernels"}
MODES = ("--listings", "--confirm-revisions")
HOLD = {"schema": "szl.p2-hub-delta/v1", "status": "HOLD",
        "publication_authority": False, "mutation_allowed": False,
        "availability": "NOT_ATTESTED", "identifier_output": "DISABLED"}


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def compare(catalog, listing, gates):
    """Return counts only. Preserve provider case, kind and unknown revisions."""
    recorded = {kind: {} for kind in hub.KINDS}
    excluded = Counter()
    for row in catalog.rows:
        kind = KINDS.get(row["kind"])
        if kind is None:
            hub.require(row["kind"] in ("github_repo", "hf_bucket"), "UNKNOWN_KIND")
            excluded[row["kind"]] += 1
            continue
        hub.require(row["name"] not in recorded[kind], "DUPLICATE_TYPED_ID")
        recorded[kind][row["name"]] = row["revision"]

    hub.require(listing.keys() == gates.keys(), "INCOMPLETE_GATING")
    counts = {}
    for kind, pins in recorded.items():
        live = {name: value[0] for (k, name), value in listing.items() if k == kind}
        common = pins.keys() & live.keys()
        equal = {n for n in common if pins[n] == live[n]}
        unknown = sum(pins[n] == "UNKNOWN" for n in common)
        restrictions = Counter(
            "unknown" if gates[kind, n] is None else
            "ungated" if gates[kind, n] is False else "gated" for n in equal)
        counts[kind] = {
            "catalog": len(pins), "listed": len(live),
            "catalog_only_unconfirmed": len(pins.keys() - live.keys()),
            "listing_only": len(live.keys() - pins.keys()),
            "revision_differs": len(common) - len(equal) - unknown,
            "catalog_revision_unknown": unknown, "revision_equal": len(equal),
            "equal_by_gate": {key: restrictions[key]
                              for key in ("ungated", "gated", "unknown")},
        }
    hub.require(sum(c["listed"] for c in counts.values()) == len(listing),
                "UNKNOWN_KIND")
    return {"catalog_sha256": catalog.digest, "catalog_rows": len(catalog.rows),
            "excluded": dict(excluded), "by_kind": counts}


def observe(mode, *, catalog_factory=Catalog, get=hub.anonymous_get,
            clock=time.monotonic, now=utc_now, wait=time.sleep):
    """An inconsistent or incomplete read produces no reusable partial counts."""
    phase = "ARGUMENT"
    try:
        hub.require(mode in MODES, "INVALID_MODE")
        phase = "CATALOG"
        catalog = catalog_factory()
        begin = now()
        deadline = clock() + hub.MAX_WINDOW

        def read_gates(rows):
            if mode == "--listings":
                return {key: value[1] for key, value in rows.items()}
            return {key: hub.confirm_row(get, key, value, deadline, clock)
                    for key, value in sorted(rows.items())}

        phase = "FIRST_LISTING"
        first = hub.one_listing(get, hub.PAGE_SIZES[0], deadline, clock)
        phase = "FIRST_READBACK"
        gates = read_gates(first)
        if mode == "--confirm-revisions":
            # Keep the second batch out of the first five-minute API window.
            # Other clients may share the quota. Never retry or change identity.
            phase = "RATE_WINDOW"
            hub.require(clock() + 301 < deadline, "WINDOW_EXPIRED")
            wait(301)
        phase = "SECOND_LISTING"
        second = hub.one_listing(get, hub.PAGE_SIZES[1], deadline, clock)
        phase = "LISTING_AGREEMENT"
        hub.require(first == second, "LISTINGS_DIFFER")
        phase = "SECOND_READBACK"
        check = read_gates(second)
        phase = "GATE_AGREEMENT"
        hub.require(gates == check, "GATING_DIFFERS")
        phase = "COMPARISON"
        report = compare(catalog, first, gates)
        end = now()
        phase = "WINDOW"
        hub.require(begin <= end and (end - begin).total_seconds() <= hub.MAX_WINDOW
                    and clock() <= deadline, "INVALID_WINDOW")
        return {**HOLD, **report, "result": "COMPARED",
                "listing_passes": 2,
                "pinned_readback_passes": 2 if mode == "--confirm-revisions" else 0,
                "started_at": begin.isoformat(), "finished_at": end.isoformat()}
    except hub.ObservationError as error:
        if error.args == ("RATE_LIMITED",):
            return {**HOLD, "result": "INDETERMINATE", "phase": phase,
                    "reason": "RATE_LIMITED"}
        return {**HOLD, "result": "INDETERMINATE", "phase": phase}
    except (OSError, TypeError, ValueError, RecursionError, http.client.HTTPException):
        return {**HOLD, "result": "INDETERMINATE", "phase": phase}


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args == ["--help"]:
        print("Usage: python -m tools.p2_hub_delta (--listings | --confirm-revisions)")
        return 0
    report = observe(args[0] if len(args) == 1 else None)
    print(json.dumps(report, sort_keys=True))
    if report["result"] != "COMPARED":
        return 2
    for row in report["by_kind"].values():
        if row["catalog"] != row["listed"] or row["catalog"] != row["revision_equal"]:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

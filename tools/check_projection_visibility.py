"""Revalidate current typed claims whenever a public projection is edited.

Only public, anonymous Hub metadata is used. A missing observation blocks
publication but cannot establish why an asset is absent. No automatic
redaction, inventory mutation, credentials, or identifier logging.
"""
import json
from pathlib import Path
import secrets
import subprocess
import sys
from urllib.request import Request, build_opener

if __package__:
    from .check_new_hub_visibility import NoRedirect, check_one, index, _ID_RE
else:
    from check_new_hub_visibility import NoRedirect, check_one, index, _ID_RE


MAP = "asset_map.json"
CATALOG = "registry/p2/catalog.public.jsonl"
KINDS = {"hf_model": "models", "hf_dataset": "datasets", "hf_space": "spaces",
         "hf_kernel": "kernels", "hf_bucket": "buckets"}
LISTS = ("models", "datasets", "spaces", "kernels")


def public_keys(opener):
    keys = set()
    for kind in LISTS:
        url = (f"https://huggingface.co/api/{kind}?author=SZLHOLDINGS"
               f"&limit=1000&expand=private&ts={secrets.token_hex(12)}")
        request = Request(url, headers={"Accept": "application/json",
                                       "Cache-Control": "no-cache, no-store"})
        with opener.open(request, timeout=15) as response:
            if (response.status != 200 or response.geturl() != url
                    or response.headers.get("Link")):
                raise ValueError("incomplete listing")
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("oversized listing")
            rows = json.loads(raw)
        if not isinstance(rows, list) or len(rows) >= 1000:
            raise ValueError("unverified listing")
        for row in rows:
            if not isinstance(row, dict) or row.get("private") is not False:
                raise ValueError("invalid public row")
            ident = row.get("id")
            if not isinstance(ident, str) or not _ID_RE.fullmatch(ident) or (kind, ident) in keys:
                raise ValueError("invalid public identifier")
            keys.add((kind, ident))
    # The reserved org card is omitted from Space listings.
    card = ("spaces", "SZLHOLDINGS/README")
    if card not in keys and check_one(card, opener) == "confirmed":
        keys.add(card)
    return keys


def allowed_counts(rows, visible):
    public_names = {ident for _, ident in visible}
    # Shared names may retain a private typed twin only while another type
    # with that exact id remains anonymously visible.
    return {
        "typed_public_unconfirmed": sum(not private and key not in visible
                                        for key, private in rows.items()),
        "unconfirmed_shared_names": len({key[1] for key, private in rows.items()
                                         if private and key[1] not in public_names}),
    }


def catalog_index(rows):
    entries = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("visibility") != "public":
            raise ValueError("invalid catalog row")
        kind, name = row.get("asset_kind"), row.get("name")
        if not isinstance(name, str) or row.get("asset_id") != f"{kind}:{name}":
            raise ValueError("invalid typed identity")
        if kind == "github_repo" and name.startswith("szl-holdings/"):
            continue
        if (kind not in KINDS or not _ID_RE.fullmatch(name) or ".." in name
                or "--" in name or name.endswith((".", "-", ".git"))):
            raise ValueError("invalid Hub identifier")
        key = KINDS[kind], name
        if key in entries:
            raise ValueError("duplicate Hub row")
        entries[key] = False
    return entries


def verify(paths, opener):
    targets = {}
    if MAP in paths:
        targets["asset_map"] = index(json.loads(Path(MAP).read_bytes())["assets"])
    if CATALOG in paths:
        lines = Path(CATALOG).read_text(encoding="utf-8").splitlines()
        targets["catalog"] = catalog_index(json.loads(line) for line in lines if line.strip())
    if not targets:
        return {}
    if not all(targets.values()):
        raise ValueError("empty projection")
    visible = public_keys(opener)
    for key in targets.get("catalog", {}):
        if key[0] == "buckets" and check_one(key, opener) == "confirmed":
            visible.add(key)
    return {name: allowed_counts(rows, visible) for name, rows in targets.items()}


def main():
    import re
    if len(sys.argv) != 2 or not re.fullmatch("[0-9a-f]{40}", sys.argv[1]):
        return 2
    try:
        changes = subprocess.check_output(
            ["git", "diff", "--no-renames", "--name-only", sys.argv[1], "HEAD", "--", MAP, CATALOG],
            stderr=subprocess.DEVNULL, text=True).splitlines()
        report = verify(changes, build_opener(NoRedirect()))
    except (KeyError, TypeError, ValueError, OSError, RecursionError, subprocess.CalledProcessError):
        print("Projection or anonymous evidence unavailable. Review required.")
        return 2
    print(json.dumps(report, sort_keys=True))
    return int(any(sum(counts.values()) for counts in report.values()))


if __name__ == "__main__":
    raise SystemExit(main())

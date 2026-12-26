#!/usr/bin/env python3
"""Project the public rows of the P2 v2 catalog and redact private identifiers.

Redaction rules for every string in a public row or public summary:
  * SZLHOLDINGS/<id> whose id is private under every observed Hub type -> SZLHOLDINGS/REDACTED_PRIVATE_HF_ID
  * szl-holdings/<repo> private GitHub repo (full name) -> szl-holdings/REDACTED_PRIVATE_GITHUB_REPO
  * a bare string equal to a private GitHub repo short name (legacy hint fields) -> REDACTED_PRIVATE_GITHUB_REPO
Rows themselves are never dropped: all 766 public rows are kept.
"""
import json, re, os, copy, hashlib, collections

OUT = "/var/tmp/des-p2-v2-20261226"
rows = [json.loads(l) for l in open(os.path.join(OUT, "catalog.jsonl"))]
priv_gh_full = {r["name"] for r in rows if r["asset_kind"] == "github_repo" and r["visibility"] != "public"}
priv_gh_short = {n.split("/", 1)[1] for n in priv_gh_full}
byname = collections.defaultdict(set)
for r in rows:
    if r["asset_kind"].startswith("hf_"):
        byname[r["name"].split("/", 1)[1]].add(r["visibility"])
fully_priv_hf = {n for n, v in byname.items() if v == {"private"}}
deny = set(json.load(open("/var/tmp/des-p2-publish-20261226/szl-asset-registry/data/public_projection_deny_hashes_20261226.json"))["denied_id_sha256"])

HF_TOK = re.compile(r"SZLHOLDINGS/([A-Za-z0-9._-]+)")
GH_TOK = re.compile(r"szl-holdings/([A-Za-z0-9._-]+)")
counts = collections.Counter()

def red_str(s):
    def hf(m):
        tok = m.group(1)
        base = tok.rstrip(".")
        if base in fully_priv_hf or hashlib.sha256(("SZLHOLDINGS/" + base).encode()).hexdigest() in deny:
            counts["hf_private_id_redacted"] += 1
            return "SZLHOLDINGS/REDACTED_PRIVATE_HF_ID" + tok[len(base):]
        return m.group(0)
    def gh(m):
        tok = m.group(1)
        base = tok.rstrip(".")
        if base in priv_gh_short:
            counts["gh_private_full_redacted"] += 1
            return "szl-holdings/REDACTED_PRIVATE_GITHUB_REPO" + tok[len(base):]
        return m.group(0)
    s2 = HF_TOK.sub(hf, s)
    s2 = GH_TOK.sub(gh, s2)
    if s2 in priv_gh_short:
        counts["gh_private_short_redacted"] += 1
        s2 = "REDACTED_PRIVATE_GITHUB_REPO"
    return s2

def red(o):
    if isinstance(o, dict):
        return {k: red(v) for k, v in o.items()}
    if isinstance(o, list):
        return [red(v) for v in o]
    if isinstance(o, str):
        return red_str(o)
    return o

pub = [red(r) for r in rows if r["visibility"] == "public"]
with open(os.path.join(OUT, "catalog.public.jsonl"), "w") as fh:
    for r in pub:
        fh.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")

# leak scan
leaks = collections.Counter()
for r in pub:
    s = json.dumps(r, ensure_ascii=False)
    for m in HF_TOK.finditer(s):
        b = m.group(1).rstrip(".")
        if b in fully_priv_hf or hashlib.sha256(("SZLHOLDINGS/" + b).encode()).hexdigest() in deny:
            leaks["hf"] += 1
    for m in GH_TOK.finditer(s):
        if m.group(1).rstrip(".") in priv_gh_short:
            leaks["gh_full"] += 1
    def walk(o):
        if isinstance(o, dict):
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
        elif isinstance(o, str) and o in priv_gh_short:
            leaks["gh_short"] += 1
    walk(r)
    if r["visibility"] != "public":
        leaks["nonpublic_row"] += 1
print("public rows", len(pub), "redactions", dict(counts), "leaks", dict(leaks))
json.dump({"public_rows": len(pub), "redactions": dict(counts), "leaks_after_redaction": dict(leaks),
           "private_github_repos_withheld": len(priv_gh_full), "fully_private_hf_ids_in_deny_scope": len(fully_priv_hf)},
          open(os.path.join(OUT, "public_projection_privacy_check.json"), "w"), indent=1, sort_keys=True)

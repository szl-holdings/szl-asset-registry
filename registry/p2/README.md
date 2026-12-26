# P2 estate asset catalog (public projection)

Authoritative P2 catalog design: one generated row per estate asset, instead of independently maintained README stubs.

This directory is the **public projection** of the 2026-12-26 P2 catalog. The repository is public. The Dec 26 privacy gate withholds Hugging Face ids that are private under every observed Hub type. Private GitHub repositories and private Hugging Face rows are withheld here as well. The full 1,029-row catalog is not committed.

| File | Contents |
|---|---|
| `catalog.public.jsonl` | 766 rows with recorded visibility `public` |
| `schema.json` | Row schema `szl.p2-estate-catalog-row/v1` |
| `build_catalog.py` | Offline builder used for the staged catalog. It reads local `raw/` snapshots, which are not published because they include private inventory. |
| `summary.json` | Coverage counts, plus public-projection counts |
| `P2_AUDIT_REPORT.md` | Audit report with private Hugging Face ids redacted |
| `license_resolution.public.json` | SPDX classification of LICENSE files that previously had an unknown id |
| `source_binding_verification.public.json` | Which Hugging Face rows contain `szl-source-binding.json`, and whether the binding names the hosting asset |
| `failing_checks.public.json` | Default-branch check failures recorded for public repositories, plus withheld private-repository count |
| `SHA256SUMS` | Digests of the files in this directory |

Counts:

- Full staged catalog: 1,029 rows = 404 GitHub + 615 Hugging Face git repos + 10 buckets.
- Public rows published here: 766 (352 GitHub, 148 models, 165 datasets, 86 Spaces, 14 kernels, 1 bucket).
- Withheld non-public rows: 263. Ids are not listed.
- Six public rows keep their identity; nested inbound legacy hints that named a fully private Hugging Face id are replaced with `REDACTED_PRIVATE_HF_ID`.

Metadata presence is not evidence of training, evaluation, serving, or operation. Unknown remains `UNKNOWN`. Published ids and historical artifacts are preserved. Nothing here retires an asset.

Legacy `asset_map.json` hints are discovery metadata, not verified producing-source identities.

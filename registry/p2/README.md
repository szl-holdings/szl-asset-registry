# P2 estate asset catalog (public projection)

Authoritative P2 catalog design: one generated row per estate asset, instead of independently maintained README stubs.

This directory is the **public projection** of the 2026-12-26 P2 catalog, now at **v2**. The repository is public. The Dec 26 privacy gate withholds Hugging Face ids that are private under every observed Hub type. Private GitHub repositories and private Hugging Face rows are withheld here as well. The full 1,029-row catalog is not committed.

| File | Contents |
|---|---|
| `catalog.public.jsonl` | 766 rows with recorded visibility `public`, schema v2 |
| `schema.json` | Row schema `szl.p2-estate-catalog-row/v2` (v1 fields plus `source_binding_evidence`, `artifact_manifest`, `consolidation_review`, `catalog_version`, license `resolution`) |
| `build_catalog.py` | v1 offline builder. It reads local `raw/` snapshots, which are not published because they include private inventory. |
| `build_catalog_v2.py` | v2 offline enrichment builder. Reads the local v1 catalog, enrichment files and owner-only attachments; not runnable from this repository alone. |
| `project_public_v2.py` | Builds the public projection and redacts private Hugging Face ids and private GitHub repo names (full and bare legacy-hint forms). |
| `summary.json` | Coverage counts for the full local catalog and the public projection |
| `P2_AUDIT_REPORT.md` | v1 audit report with private Hugging Face ids redacted |
| `P2_V2_REPORT.md` | v2 enrichment, baseline reconciliation and consolidation-input report (aggregate / public only) |
| `license_resolution.public.json` | SPDX classification of public LICENSE files that previously had an unknown id |
| `source_binding_verification.public.json` | Public `szl-source-binding.json` files, declared source pins, and byte verification of claimed files |
| `baseline_diff.public.json` | ID-level reconciliation of the 401 GitHub / 425 public HF baselines against the live catalog (aggregate for private rows) |
| `consolidation_inputs.public.json` | Hash index of the 33 attached consolidation payloads and aggregate processing counts |
| `failing_checks.public.json` | Default-branch check failures recorded for public repositories, plus withheld private-repository count |
| `SHA256SUMS` | Digests of the files in this directory |

Counts:

- Full staged catalog: 1,029 rows = 404 GitHub + 615 Hugging Face git repos + 10 buckets.
- Public rows published here: 766 (352 GitHub, 148 models, 165 datasets, 86 Spaces, 14 kernels, 1 bucket).
- Withheld non-public rows: 263. Ids are not listed.
- Nested references inside public rows that named a fully private Hugging Face id are replaced with `SZLHOLDINGS/REDACTED_PRIVATE_HF_ID`. Legacy source hints that named a private GitHub repository are replaced with `REDACTED_PRIVATE_GITHUB_REPO`. The public rows themselves are kept.

Metadata presence is not evidence of training, evaluation, serving, or operation. Unknown remains `UNKNOWN`. Published ids and historical artifacts are preserved. Nothing here retires an asset. Consolidation review recommendations are recorded as metadata only (`mutation_allowed: false`).

Legacy `asset_map.json` hints are discovery metadata, not verified producing-source identities.

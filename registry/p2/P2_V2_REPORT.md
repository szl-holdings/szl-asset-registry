# P2 v2 catalog enrichment — 2026-12-26

Prepared by DES. Public projection only. Private GitHub repository names and private Hugging Face ids are withheld. Times are ET.

## What v2 adds

v2 starts from the v1 catalog published by #70 (`8d2423f815a996117c09fe705649e96df821447e`) and folds in verified enrichment. It does not re-enumerate providers, except one read-only runtime re-read of `SZLHOLDINGS/receiptagent-v3-gguf-demo`.

| Area | Full local catalog (1,029 rows) | Public projection (766 rows) |
|---|---:|---:|
| LICENSE files reclassified from `FILE_PRESENT_ID_UNKNOWN` | 158 (156 Apache-2.0, 1 MIT, 1 CC-BY-4.0) | 128 |
| Rows with license evidence present | 869 / 1,029 | 642 / 766 |
| Rows with a known SPDX id | 867 / 1,029 | 640 / 766 |
| Rows still `FILE_PRESENT_ID_UNKNOWN` | 0 | 0 |
| Rows with `szl-source-binding.json` evidence | 10 (8 host bindings, 2 name a different asset) | 9 |
| `producing_source` promoted from a binding | 0 | 0 |
| Artifact files with SHA-256 | 6,364 / 106,888 (v1: 4,416 / 106,199) | 3,077 / 84,113 |
| Rows with at least one file SHA-256 | 1,019 / 1,029 (v1: 440) | 765 / 766 |
| Rows with an artifact manifest digest | 1,019 / 1,029 | 765 / 766 |
| GitHub default-branch root tree SHA-1 recorded | 404 / 404 | 352 / 352 |
| Spaces runtime | 92 RUNNING, 5 SLEEPING, 0 BUILD_ERROR | 84 RUNNING, 2 SLEEPING |
| Retirement: proven replacement | 0 | 0 |
| Retirement: dependency review completed | 0 (all NOT_REVIEWED) | 0 |
| P2 phase | 1,029 CATALOGED_METADATA_ONLY | 766 CATALOGED_METADATA_ONLY |
| P0, P1, P3, P4, P5, P6 | UNKNOWN on every row | UNKNOWN on every row |

The file count grew from 106,199 to 106,888 because v2 adds GitHub default-branch `README.md` and `LICENSE` blob entries (689 files) that v1 did not list.

## Licenses

The 158 rows whose `LICENSE` file had no SPDX id were classified earlier from file content (154 fetched and git-blob-oid matched, plus 3 private model files matched by content address to the same 627-byte Apache-2.0 blob). v2 sets `license_evidence.spdx` and `status: DETECTED`, and records the method and LICENSE SHA-256 under `license_evidence.resolution`.

## Source bindings

Each of the 10 binding files was re-read at the catalogued Hub revision and every file it claims was fetched and hashed.

- 8 host bindings (6 card bindings, 2 Space publication bindings) declare a `szl-holdings` source repository and 40-hex revision, but not every claimed file matches the bytes at the catalogued revision. In each card binding the banner matches and `README.md` differs. For `SZLHOLDINGS/szl-constellation`, 55 of 56 managed files match and `README.md` differs. For `SZLHOLDINGS/szl-constellation-staging`, 17 of 19 match; `README.md` and `requirements.txt` differ. Grade: `HOST_BINDING_PARTIAL_BYTE_MATCH_DECLARED_SOURCE_PIN_ONLY`.
- 2 binding files name a different target asset than the repository that hosts them. Grade: `NOT_A_HOST_BINDING_TARGET_NAMES_DIFFERENT_ASSET`.
- Card bindings cover `README.md` and the banner only and record `authority.weights: false`.

`producing_source` stays `UNKNOWN` for every Hugging Face row. A binding is promoted only if it targets the hosting asset, every claimed file byte-matches, and it covers the asset rather than card files only. No binding met that rule.

The Registry Typed Source Binding patch (sha256 `91486c54…7b6c`) does not apply to current main because #64 already changed its target files. It was not applied. Its rules were used as the grading reference.

## Runtime

`SZLHOLDINGS/receiptagent-v3-gguf-demo`: runtime `RUNNING`, `cpu-basic`, sha `1cfd5bdf4ae6f9d39f9f9f2be1663ebef4be10e9` (read-only runtime API, about 3:56 PM ET). The row revision is updated to that sha; the previous `BUILD_ERROR` observation at `ff28dec8…` is kept under `previous_observation`. The artifact listing still describes the earlier snapshot revision.

## Artifact digests

- Per-file SHA-256 values are SHA-256 of file content, accepted only when the fetched bytes reproduce the listed git blob SHA-1 (or LFS SHA-256).
- `artifact_manifest` for Hugging Face rows is the SHA-256 of the canonical tree listing (path, type, git blob oid, size, LFS oid) at the snapshot revision.
- `artifact_manifest` for GitHub rows records the default-branch root tree SHA-1 at the catalogued commit, plus a SHA-256 of the string `git-tree-sha1:<oid>`. That digest identifies the tree; it is not a SHA-256 of file contents.
- Git blob and tree oids are SHA-1 identifiers and are kept separate from SHA-256 fields.
- Buckets (10) have no tree listing; their manifest stays `UNKNOWN`.

## Baseline reconciliation

GitHub baseline ID list: attachment `04_fa1e0d061995.json` (401 records) and `06_e58f7fa07556.csv` (401 rows), identical id sets.

- 401 baseline ids, all present live. 0 renamed. 0 absent.
- 3 ids added live, all private restricted security-advisory repositories (names withheld here). 401 + 3 = 404.
- The baseline list records 371 non-archived and 30 archived. The cited "249 active" does not match this list; no separate ID list for 249 active was found.
- Live: 252 non-archived, 152 archived. 122 baseline repos were archived after the baseline. 16 baseline-public repos are private now. 100 heads moved.

HF baseline: the 627-row Dec 26 CSV census, carried in the `csv_*` columns of an owner-only inventory. Its `csv_private=false` rows are exactly 425: 161 model-type, 165 dataset, 85 Space, 14 kernel.

- All 14 kernel ids are also among the 161 model-type rows, so the baseline has 147 public models excluding kernels.
- Live public, disjoint types: 413 = 148 models + 165 datasets + 86 Spaces + 14 kernels.
- No baseline public id is missing. The 14 baseline public model-type rows that are not live `hf_model` rows are the 14 kernels, present as `hf_kernel` rows.
- 2 live public assets are not in the baseline CSV: `SZLHOLDINGS/ReceiptAgent-Qwen35-0.8B-v3-GGUF` (model) and `SZLHOLDINGS/receiptagent-v3-gguf-demo` (Space).
- 147 + 1 = 148 public models. The expected "161 -> 148" drop is a typing difference, not missing models.

## Consolidation inputs

All 33 files in the attachments folder were hashed and indexed (`consolidation_inputs.public.json`). Structured inputs joined to catalog rows:

- 401-repo pointer review: 401 / 401 GitHub rows matched by GitHub id. Recommendations are stored as review metadata with `mutation_allowed: false`.
- 49 model-pointer queue: 49 rows flagged.
- 401 census CSV: 401 matched. 283 inventory CSV: 280 matched by numeric id (3 restricted rows have no numeric id). 280 role worklist: 280 matched.
- 514-row HF worklist: 471 matched by typed id, 13 model-typed rows matched to kernel-typed rows, 30 not in the live catalog.

No archive, retirement, deletion or visibility change was made.

## Evidence Factory P0–P6

Dec 26 bot folders under `/var/tmp/` were checked for machine-readable per-asset receipts for P0, P1, P3, P4, P5 and P6. The P3 validation files found are validator outputs keyed by local record ids, include synthetic fixtures, and do not carry catalog asset ids and revisions. They were not wired. P0, P1 and P3–P6 stay `UNKNOWN` on every row.

## Privacy

Automated scan of every file in `registry/p2/`: 0 private GitHub repository names (full or bare legacy-hint form) and 0 fully private Hugging Face ids. 24 private HF references and 62 private GitHub legacy-hint references inside public rows are replaced with redaction markers.

## Guardrails

No mass delete. Published ids and historical artifacts preserved. No retirement. Unknown remains `UNKNOWN`. Metadata is not evidence of training or operation.

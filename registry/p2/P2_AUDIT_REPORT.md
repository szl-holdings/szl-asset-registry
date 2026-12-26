# Public projection note (2026-12-26)

This file is the public projection of the staged P2 audit. `szl-asset-registry` is public, and its Dec 26 privacy gate withholds Hugging Face ids that are private under every observed Hub type. Private GitHub repositories and private Hugging Face assets are also withheld from this public tree.

- Full staged catalog: 1,029 rows (766 public, 263 private). The full file stays off this public repository.
- Published here: `catalog.public.jsonl`, 766 rows whose recorded visibility is `public`.
- Six public GitHub rows had inbound legacy-hint dependents naming a fully private Hugging Face id. Those nested ids are replaced with `REDACTED_PRIVATE_HF_ID`. The public rows themselves are preserved.
- Withheld private rows: 263. Their ids are not listed here. Counts only.
- Metadata is not evidence of training or operation. Unknown remains UNKNOWN.
- No asset was deleted, retired, or changed in visibility.

# SZL Estate Registry P2 — Authoritative Asset Catalog Audit

- Prepared by: DES
- Observed: 2026-12-26. GitHub list 12:57 PM ET, GitHub detail about 1:01 PM ET, HF detail about 1:02 PM ET.
- Mode: read-only on GitHub, Hugging Face and the workstation. Nothing was pushed, published, merged, deleted, or changed in visibility. All output is staged here.
- Non-claim: metadata counts and catalog rows are **not** evidence of training, evaluation, serving or operation.

## 1. Desktop Commander

| Check | Result |
|---|---|
| First list_devices (about 12:55 PM ET) | 1 device: **betterwithage**, ID 123470fe-8d8e-4475-b543-d8195b2ce3e7, **Offline**, last seen 10 min earlier, app 0.3.9 |
| Second list_devices (about 1:02 PM ET) | Same device **Online**, last seen 1 min earlier |
| Read-only checks | Listed C:\Users, C:\Users\steph, C:\Users\steph\SZL_PROD_1226\work (a11oy, platform, szl-frontier), C:\Users\steph\.szl, .szl\estate-orchestration (Dec 9 inventory/census files), .szl\ci-estate-watch (Dec 1-2 catalogs). Filename searches for *asset-registry* and *vnext* ended after 3 s with 0 matches and were marked incomplete, so they prove nothing. |

No files were read or written on the workstation, and no processes were started. No Dec 26 P2 registry or Evidence Factory vNext definition was found there by listing. Token and key files under .szl were not opened.

## 2. Live counts vs cited baseline

| Population | Cited baseline | Live 2026-12-26 | Delta |
|---|---|---|---|
| GitHub szl-holdings repos (GraphQL totalCount; REST type=all agrees, identical name sets) | 401 | **404** (352 public, 52 private) | +3 |
| GitHub active (not archived) | 249 | **252** | +3 |
| GitHub archived | — | 152 | — |
| HF public models, kernels excluded | 161 | **148** | -13 |
| HF public models endpoint, kernels included | — | 162 (org overview numModels = 162) | — |
| HF public datasets | 165 | **165** | 0 |
| HF public Spaces, anonymous list endpoint | 85 | **85** | 0 |
| HF public Spaces by private:false | 85 | **86** | +1 |
| HF public kernels | 14 | **14** | 0 |
| HF public total, disjoint typed (148 + 165 + 86 + 14) | 425 | **413** | -12 |
| HF public total, anonymous-list basis (148 + 165 + 85 + 14) | 425 | **412** | -13 |

Notes:
- All 14 kernels are also returned by the models endpoint, so they are typed hf_kernel once and not double-counted as models.
- SZLHOLDINGS/README is a Space with private:false and is readable anonymously by direct API call, but the anonymous Spaces list omits it. The org overview reports numSpaces = 86. That explains 85 vs 86.
- The baseline's 161 public models matches neither live figure (148 excluding kernels, 162 including kernels). No baseline ID list was found on the box, so the -13 cannot be attributed to specific repos. Per registry rules, a missing public asset is a COVERAGE_GAP candidate, never inferred ABSENT.
- Private HF (token-visible): 140 models, 51 datasets, 11 Spaces, 0 kernels. All HF git repos including private: 288 models + 14 kernels + 216 datasets + 97 Spaces = 615, plus 10 buckets (1 public, 9 private). Ayni's ledger cited 614 at 12:00 PM ET with 96 Spaces; live now shows 97 Spaces.
- Three datasets moved revision between the list call and the detail call: REDACTED_PRIVATE_HF_ID, SZLHOLDINGS/killinchu-osint-corpus, SZLHOLDINGS/wink-observatory-data. The catalog pins the detail-call revision, and the tree was fetched at that revision.

## 3. Authoritative catalog design

One row per asset in catalog.jsonl, validated against schema.json (szl.p2-estate-catalog-row/v1). This replaces per-repo README stubs: consumers read one generated file instead of hundreds of hand-maintained cards.

- Stable IDs reuse the szl-asset-registry convention (registry_db/DESIGN.md): github_repo:szl-holdings/<name>, and hf_model:, hf_dataset:, hf_space:, hf_kernel:, hf_bucket: followed by SZLHOLDINGS/<name>.
- source_owner.provider_owner is the namespace owner. producing_source is the repo itself for GitHub rows. For HF rows it stays UNKNOWN, because no verified source binding was checked. The legacy asset_map.json hint (generated 2026-11-27, sha256 018000f4...) is kept separately as legacy_source_hint with grade legacy_hint_not_producer_proof.
- immutable_github_sha: default-branch HEAD commit SHA for GitHub rows (404/404). UNKNOWN for HF rows.
- typed_hub_id_revision: <kind>:SZLHOLDINGS/<id>@<40-hex sha> for 615/615 HF git repos. UNKNOWN for GitHub rows and buckets (buckets have no git revision).
- license_evidence: GitHub licenseInfo SPDX plus license-file presence at HEAD. HF cardData.license, then license: tag, then LICENSE file presence (file not parsed, so ID stays UNKNOWN).
- artifacts_and_sha256: HF file tree at the pinned revision. sha256 is recorded only for LFS files (LFS oid). Non-LFS files carry the git blob SHA-1 as git_oid and sha256 UNKNOWN, because their SHA-256 was not computed (about 3.2 GB of non-LFS content). GitHub rows list release assets from the 5 most recent releases with GitHub-reported sha256 digests. Otherwise UNKNOWN.
- build_test_results: GitHub statusCheckRollup on the default-branch HEAD, with check names, conclusions and workflow run IDs. The REST Actions API returned 403 (rate limit), so GraphQL was used. HF rows are UNKNOWN.
- runtime_state: HF Spaces runtime API stage and hardware. Everything else is UNKNOWN.
- retirement_dependency_map: see section 5.
- evidence_factory_vnext: P0-P6 per row, see section 4.
- Rebuild: python3 build_catalog.py (offline, from raw/). Refresh snapshots with raw/enumerate.py and raw/fetch_details.py (read-only GETs).

Rows: **1,029** = 404 GitHub + 288 HF models + 14 kernels + 216 datasets + 97 Spaces + 10 buckets. Schema validation: 1,029/1,029 pass, 0 errors, no duplicate IDs.

## 4. Evidence Factory vNext P0-P6

Definitions come from /var/tmp/ayni-release-admission-vnext-20261226/LEDGER.md (Ayni program ledger, 12:52 PM ET). No other definition of P0-P6 was found.

| Phase | Scope (ledger) | Per-asset status in this catalog | Gap |
|---|---|---|---|
| P0 | A11oy governed operator lifecycle & execution evidence | UNKNOWN on 1,029/1,029 | No per-asset execution or receipt evidence collected |
| P1 | Release train, merge groups & release barrier | UNKNOWN on 1,029/1,029 | Release admission not evaluated. Org rulesets stay off per Stephen |
| P2 | Estate Registry (authoritative GH + HF catalog) | CATALOGED_METADATA_ONLY on 1,029/1,029 | Staged only, not published to szl-asset-registry. Producer bindings unverified |
| P3 | Model/Data/Kernel Factory (pinned lineage, frozen evals, kernel ABI/perf gates) | UNKNOWN on 1,029/1,029 | Revisions and LFS digests pinned, but lineage, frozen evals and kernel gates not verified |
| P4 | Typed API, PG migrations/outbox/fenced jobs, UI states + E2E | UNKNOWN on 1,029/1,029 | Catalog not wired into any API or DB |
| P5 | Cloudflare ingress/canary/settlement + PyPI PEP 740 | UNKNOWN on 1,029/1,029 | Out of P2 collection scope |
| P6 | Frontier Research Loop | UNKNOWN on 1,029/1,029 | Out of P2 collection scope |

The estate is **not** operational on this evidence. P2 is staged as metadata only.

## 5. Retirement dependency map

- Every row has a retirement map. preserve_published_id is true on all 1,029 rows. proven_replacement is null on all rows. dependency_review_status is NOT_REVIEWED.
- retirement_gate on every row: retirement requires a proven replacement, a reviewed dependency map, preserved published ID and historical artifacts, and Stephen's named approval. No mass delete.
- Lifecycle: 877 PRESENT, 152 ARCHIVED (GitHub archived repos, still present and preserved).
- Inbound dependents are known only as legacy hints for 78 GitHub repos. Outbound legacy hints exist for 360 HF rows. All other dependency entries are UNKNOWN. Legacy hints are not verified dependencies.

## 6. Field coverage

| Field | GitHub (404) | HF models (288) | Kernels (14) | Datasets (216) | Spaces (97) | Buckets (10) | All (1,029) |
|---|---|---|---|---|---|---|---|
| Immutable GitHub SHA | 404 | 0 | 0 | 0 | 0 | 0 | 404 |
| Typed Hub ID@revision | 0 | 288 | 14 | 216 | 97 | 0 | 615 |
| License evidence present (any non-UNKNOWN status) | 286 | 282 | 14 | 191 | 96 | 0 | 869 |
| License ID detected/declared | 284 SPDX + 2 NOASSERTION | 264 detected, 15 other | 14 | 27 detected, 8 other, 1 multiple; 155 LICENSE file only | 95 detected, 1 other | 0 | 684 detected |
| Artifacts listed | 203 (release assets) | 288 | 14 | 216 | 97 | 0 | 818 |
| Rows with at least one SHA-256 | 203 | 184 | 14 | 27 | 12 | 0 | 440 |
| Artifact files with SHA-256 / total | 823 / 823 | 2,936 / 23,316 | 15 / 177 | 605 / 74,557 | 37 / 7,326 | — | 4,416 / 106,199 |
| Build/test known | 257 (240 SUCCESS, 14 FAILURE, 3 PENDING; 147 no checks) | 0 | 0 | 0 | 0 | 0 | 257 |
| Runtime known | 0 | 0 | 0 | 0 | 97 (91 RUNNING, 5 SLEEPING, 1 BUILD_ERROR) | 0 | 97 |
| Retirement map present | 404 | 288 | 14 | 216 | 97 | 10 | 1,029 |

"License evidence present" counts LICENSE-file-only rows whose license ID is still UNKNOWN (158 rows, mostly datasets).

## 7. Next steps and approvals needed

1. Compute SHA-256 for non-LFS HF files (about 3.2 GB) and GitHub source trees, so artifact digests are complete. Read-only, but heavy.
2. Verify producing-source bindings for HF assets (szl-source-binding.json pins, PEP 740 attestations) before filling producing_source or immutable_github_sha on HF rows.
3. Reconcile the baseline 161 public models against live 148 with an ID-level diff once the baseline list is located. Classify each difference as private, renamed, gated or coverage gap.
4. Build the dependency review for retirement candidates. Nothing is retired without a proven replacement.
5. Get per-asset evidence from the P0, P1, P3, P4, P5 and P6 owners to replace UNKNOWN phase statuses.
6. **Needs Stephen's named yes:** publishing this catalog into szl-holdings/szl-asset-registry as the canonical catalog, wiring a CI generator, any visibility change, and any retirement or deletion.

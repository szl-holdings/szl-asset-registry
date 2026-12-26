# szl-asset-registry

Machine-readable **legacy source-hint** map for Hugging Face assets in the SZLHOLDINGS org. A matching repo name, shared README URL, or curated override is discovery metadata; it does **not** independently establish the GitHub checkout that produced an asset's model weights, dataset, or deployed Space. Source binding requires independently verified immutable revisions and artifact digests. The separate [producer-evidence audit](docs/PRODUCER_PROVENANCE_VS_CARD_LINKS.md) preserves that distinction before any production claim.

## Scope and data boundary

This repository is a machine-readable legacy source-hint map for Hugging Face assets in the SZLHOLDINGS org. The excerpt does not state whether it is non-clinical, not for clinical use, or synthetic-only, and states no patient-data or PHI policy; those properties are UNKNOWN. Repository-name matches, shared README URLs, and curated overrides are discovery metadata only.

## Status (committed asset_map.json snapshot, refreshed 2026-12-26 from the live authenticated Hub census)

- 423 HF assets in the public projection (164 models, 166 datasets, 93 spaces; census snapshot data/hf_census_20261127.json, refreshed to the same public projection). This is the public projection of the live authenticated Hub census of 2026-12-26 (~19:36 UTC): 302 models, 216 datasets, 97 spaces and 14 kernels (629 typed rows). The 14 kernels share their ids with model repos and are already represented by those model rows; the map schema has no kernel type. 192 typed rows whose HF id is private under every observed Hub type are withheld from this public repository under the 2026-12-26 redaction rule (423 + 192 + 14 = 629). 56 public-projection rows were added to the previous 367, and 63 rows previously labeled private are now public on the Hub and are labeled public. On 2026-12-26, 30 rows naming HF assets that were private on the morning Dec 26 authenticated census were removed from this public repository. The original 2026-11-27 snapshot counted 397 assets (134 models, 183 datasets, 80 spaces; included private).
- 349 with **legacy repository-link mappings**, not verified producing-source identities (68 by repo-name match, 147 by GitHub link/card, 134 by override). Of these, 109 point to the `estate-cards` card generator and require producer-specific review.
- 74 UNMAPPED - declared honestly, never guessed; reasons in data/asset_map_unmapped_reasons_20261120.json (the unresolved queue in data/unresolved_assets.json still lists the earlier 35)
- Historical 2026-11-20 evidence sweep: 73 backlog assets re-audited against their README cards; 63 case-cards carry an explicit canonical generator URL (github.com/szl-holdings/estate-cards weaver v0.1.0) and were mapped via evidence-cited overrides; 10 remain fail-closed (no unique canonical source URL).
- 2026-11-27 OUROBOROS pass-1 rebuild: fresh org census (397 assets; 280 repos retired since 2026-11-20 are no longer censused), 149 evidence-cited overrides (75 new), 66 census-gap models wired to canonical source repos; reasons ledger refreshed fail-closed; 2 stale receipts retired with their deleted repos.

**Evidence scope:** These are the counts of the committed metadata file `asset_map.json` (SHA-256 `7f13622313b4127a5fbf9b501f896258e6c85d9e81ca9f72f91654bd8a0afee5`), not a live authenticated Hugging Face census. Legacy repository links are **not** verified producer lineage. The historical November 20 sweep describes a past intake, not the current unmapped denominator.

## Source-binding evidence qualification (2026-11-20)

The current map has 349 legacy repository hints across 423 typed assets. The source-binding audit classifies 51 card-method links to `estate-cards` as `SHOWCASE_LINK_NOT_PRODUCER_PROOF`. Its 58 override-method links to the same repository are included separately in the producer-evidence audit. Neither class verifies a producer. The [current unsigned shadow receipt](receipts/source-binding-shadow-7f13622313b4.json) binds every classification to the exact map bytes. The [previous receipt](receipts/source-binding-shadow-20261120.json) remains available for its own input digest. The November 20 baseline had 648 hints among 666 assets and 428 card-method links to `estate-cards`.

```bash
python tools/source_binding_audit.py --input asset_map.json --output source-binding-replay.json
```

The output is exclusive-create and should be retained with the source map commit. `coverage.mapped` is a historical count of hints, not a release gate, trained-model count, or operational-source-bound count.

## Legacy mapping heuristic (not producer provenance)

1. Name match: normalized asset name == normalized repo name (with version-suffix stripping).
2. Card evidence: the asset's own README.md on the Hub is fetched and scanned for github.com/szl-holdings/ links; a link to an existing repo is accepted.
3. Otherwise the asset is recorded UNMAPPED with a family tag. This prevents unsupported hint generation; it does not certify a found link as the actual producer.

## Historical unmapped gap ledger (129, prior sweep; superseded by the 74-row current unmapped count)

| Family | Count | Meaning |
| --- | --- | --- |
| other | 60 | assorted models/spaces needing individual study |
| candidate-eval-20261104 | 26 | enterprise candidate evaluation outputs (Nov 4 run) |
| laptop-lora-training | 20 | LoRA adapters trained on the estate laptop |
| corpus-benchmark | 12 | corpus/benchmark datasets |
| run-artifact-store | 7 | run/eval artifact stores |
| marketing-surface | 4 | marketing surfaces |

Closing each bucket means either mapping it to the producing repo once that repo exists, or creating the missing source repo. Buckets are the build queue for the alignment loop.

## Files

- `asset_map.json` — the map (generated, committed; regenerate with tools/build_asset_map.py)
- `tools/build_asset_map.py` — generator (takes org_audit.json + hf_census.json as inputs)
- `tools/validate.py` — CI validator (schema + count consistency)
- `tools/audit_producer_provenance.py` — offline fail-closed audit of producer evidence versus legacy link coverage; does not mutate `asset_map.json`
- `docs/RELEASE_ADMISSION.md` — canonical v2 release manifests, signed evidence, fail-closed admission, privacy projection, and rollback replay; `tools/release_manifest.py` and `tools/verify_release.py` implement the offline interfaces

## Regenerate

```bash
python tools/build_asset_map.py --audit org_audit.json --census hf_census.json --out asset_map.json
```

Then commit. CI validates on every push.

## Public model namespace hygiene — November 19, 2026

The [frozen 184-row public model triage snapshot](data/hf_public_model_hygiene_20261119.json) preserves observed Hub commit SHA, weight-file count, flags and receipt-file count for every listed repository. This snapshot is not a release list.

A read-only, timestamped public Hub model census is available with:
`python tools/audit_model_hygiene.py --live --output hf-model-hygiene-$(date -u +%Y%m%dT%H%M%SZ).json`.
For offline replay, pass `--snapshot <full-models-response.json>` instead of `--live`.
A supplied snapshot is labeled `SUPPLIED_SNAPSHOT_ORIGIN_UNVERIFIED`, even if it contains private rows: its declared visibility flags do not establish authenticated provenance or complete coverage. The report separately counts declared private, public, and unspecified-visibility rows. If a supposedly public API input contains private rows, the tool reports `PROVENANCE_CONFLICT` rather than a public coverage certificate. **Keep authenticated private snapshots on authorized private storage; do not commit them to this public repository.**
The output path is exclusive-create; the tool never changes Hub repository content or visibility.

The additive `file_observation` block separates returned file families from unchanged `provider_classification_tags`. A row's `kind`, `repo`, and reported `sha` identify the model-namespace observation; missing or malformed commit SHAs are marked `UNPINNED`. NumPy `.npz`/`.npy` containers, source-like files, documentation-like files, legacy recognized tensor-like suffixes, and other filenames are distinct observations. Counts may overlap across model rows. A returned listing is not proof of a complete immutable tree, and a missing listing is still rejected; an explicitly empty returned list is not proof of an empty repo. Reported Git blob IDs, LFS SHA-256 values, and sizes are unverified provider metadata, not independently computed digests. No payloads or loaders are run. The legacy weight-count fields retain their original filename-only meaning.

Two public source-card examples are [MiniEmbed-Nano](https://github.com/szl-holdings/szl-khipu/blob/0287737a526df48f5182f8e8a5f5e4bb2fbaea27/hf/MiniEmbed-Nano/README.md), reported as a deterministic 64×12 lookup-table fixture, and [ReceiptAgent-Nano](https://github.com/szl-holdings/szl-khipu/blob/0287737a526df48f5182f8e8a5f5e4bb2fbaea27/hf/ReceiptAgent-Nano/README.md), reported as a synthetic advisory policy-head fixture. Both may carry a card-only provider tag alongside NumPy containers; neither tag nor file family verifies reported role, training, quality, loader, or release admission.

At **2026-11-19T14:46:49Z**, the independent public API read returned **184 models**.
Of these, **41 lacked recognized tensor-weight filenames**, **nine were explicitly tagged software,
kernel or fixture without such files**, **20 were laptop-LoRA variants**, and **69 had candidate/research
markers**. These classifications overlap; none is an automatic deletion order or an assertion that
a non-tensor statistical model is untrained. Private/inaccessible coverage is unavailable.

**Card metadata census, additive only.** The same source-owned read-only
tool now flags missing standard `README.md` model cards and missing declared
`license:` Hub tags separately from checkpoint/adapter hygiene. It records
`model_card_readme_present` and
`license_metadata_present_not_rights_verified` as observations—not claims that
a card is accurate, a license grants training rights, or a model has passed
quality/release gates. Offline tests check both missing and present metadata.
Use a fresh `--live` observation before acting on historical snapshots;
never mass-delete or auto-publish cards from filename heuristics alone.

**Critical distinction:** model names ending in `-trained`, checkpoint-looking filenames,
eval JSON, and repository-bound battery receipts do **not** establish independently verified
training, exact checkpoint identity, released quality, or runtime admission. The tool forces
`training_verified=false`, `quality_verified=false` and `promotion_authorized=false`
until an external governed, weight-hash-bound train/eval/readback process supplies evidence.
Do not auto-delete, rename, change visibility, retrain, or publish from this census.

## Doctrine

- Fail-closed honesty: UNMAPPED stays UNMAPPED until evidence exists.
- Receipts chain canonical: mappings carry the method that produced them.
- This registry is metadata only; it never duplicates asset content.
## Durable source pins (drift gate v2)

`tools/drift_gate.py` is an offline gate that binds every mapped asset to a
pinned GitHub source and a measured Hub README hash.

**Identity model.** Hub identity is `(id, type)`; the real map contains legal
cross-type twins (same id, different type), so pin keys are composite with the
exact grammar `^(models|datasets|spaces)/[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$`
(one type prefix, one owner/name id). A bare-id pins file cannot even hold both
twins (JSON key collision), so composite keys are structural, not stylistic.

**Accounting.** Every asset must appear exactly once: as a pin, or as a
declared backlog entry with one of the reason tokens `no_hub_readme`,
`card_method_deferred`, `override_method_deferred`, `unmapped_method_deferred`,
`source_moved_during_measurement`. An asset that is neither pinned nor in the
backlog is a `missing_backlog_entry` defect. An absent pins file is a reported
unseeded input error (`missing_pins_file`, exit 2). Initialization is not an
admitted state: create a valid pins document before enforcing CI; there is no
missing-file exception or green zero-pin shortcut.

**Defect tokens** (machine-stable, byte-stable output): `composite_pin_key_malformed`,
`pin_key_type_prefix_invalid`, `pin_key_bare_id`, `pin_asset_unknown`,
`pin_asset_unmapped`, `pin_asset_unmapped_method`, `duplicate_pin_key`,
`pin_not_object`, `missing_required_field`, `source_repo_mismatch`,
`revision_sha_mutable_ref`, `revision_sha_invalid`, `readme_sha256_invalid`,
`evidence_quote_empty`, `pinned_utc_invalid`, `backlog_key_invalid`,
`backlog_asset_unknown`, `backlog_reason_invalid`, `backlog_entry_conflicts_pin`,
`missing_backlog_entry`, `duplicate_id_type_pair`, `missing_pins_file`.

**Pin fields.** `source_repo` (equal to the map row), `revision_sha` (40 lowercase
hex; mutable refs such as HEAD/main/master rejected), `readme_sha256` (64 hex
over the Hub README.md bytes), `evidence_quote` (non-empty), `pinned_utc`
(UTC, `...Z`). The seeder measures everything live and verifies after read: a
source that moved during measurement defers to `source_moved_during_measurement`,
never a mixed pin.

**Exit codes.** 0 = valid, 1 = defects, 2 = input error
(missing pins, unreadable, malformed JSON, non-standard constants, duplicate asset_map keys,
oversized input, excessive nesting). Verdicts are single-line sorted JSON on
stdout with full backlog accounting.

Design consults are recorded in wave-logs (Kimi v480 `e3f63149...`,
Mistral v480 `c12bd881...`).



## What this is NOT

- Legacy repository links are not verified producer lineage and do not independently establish the GitHub checkout that produced an asset's model weights, dataset, or deployed Space.
- Source binding is not established without independently verified immutable revisions and artifact digests.
- The reported counts are not a live authenticated Hugging Face census; they describe the committed `asset_map.json` snapshot.
- `coverage.mapped` is not a release gate, trained-model count, or operational-source-bound count.
- The 41 unmapped assets in the current snapshot are not guessed mappings; their reasons are queued in `data/unresolved_assets.json`.

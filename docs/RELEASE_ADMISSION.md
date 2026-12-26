# Canonical release manifest and admission

Status: source-only implementation and tests. This is not a release approval,
deployment, remote migration, or production qualification.

## Scope and trust boundary

The implementation extends `registry_db` and the existing `release-sign` /
receipt tooling in this repository. It does not create another registry or
repository. The offline verifier never fetches GitHub, Hugging Face, PyPI, a
runtime, or D1. External adapters must provide signed evidence bundles; a
caller-supplied `PASS` without a valid signature and subject binding is not
accepted.

The release-sign workflow signs the exact canonical `(record, receipt entry)`
pair with the existing keyless cosign step. `registry_db.receipts` supplies the
existing canonical-JSON/hash-chain receipt primitives. A SHA-256 receipt hash
is an integrity value, **not** a cryptographic signature. The envelope signature
covers both the record and every receipt metadata field, so rehashed receipt
metadata cannot be substituted without invalidating the signature. The workflow
always uploads `release-manifest.json` together with its signature, certificate,
and receipt using `--clobber`; it never uploads only an append-mode signature
set that could leave different stored and signed bytes.

## Public manifest v2

`registry_db/release.py` is the Python schema and validator;
`docs/release-manifest.schema.json` is the corresponding JSON Schema. Manifest
signature bytes are UTF-8/ASCII JSON with sorted keys and compact separators,
with no NaN/Infinity or duplicate object fields. `prepare_manifest` adds a
deterministic `release_id` when one is absent. The ID is the full
64-lowercase-hex SHA-256 of the `szl.release-identity/v1` domain separator, a
NUL byte, and Forge's sorted, two-space-indented UTF-8 stable projection with a
trailing LF, aligned with Forge PR #924 (`szl-forge#924`). Identity encoding is
therefore distinct from compact manifest signature bytes. The stable projection retains
source, receipt, lineage, adapter, deployment and runtime identity, while
excluding `release_id`, issue/expiry metadata, Hub parent/revision observations,
`publication.json` file metadata, and runtime latency/memory measurements.
Changing stable content receives a new identity; volatile-only retries retain
the identity and are handled as lag, never as an overwrite. The manifest also
carries `release_identity_basis=SHA256_SZL_RELEASE_IDENTITY_V1_OVER_STABLE_PUBLICATION_PROJECTION`;
that metadata is excluded from the projection. A supplied ID or basis that does
not match is rejected.

The public fields are:

| Field | Meaning |
| --- | --- |
| `source` | GitHub `owner/repo`, full source commit, commit-pinned build workflow, workflow-run ID, build artifact SHA-256 |
| `pypi` | Optional project/version/wheel filename and wheel SHA-256 |
| `hf_repos` | HF repo type, owner/name, full immutable revision, and artifact paths/SHA-256 digests |
| `model_lineage` | Optional model base revision and adapter lineage; lineage repos must be models |
| `deployment` | Optional target, deployed revision, environment, and config SHA-256 |
| `evidence` | Test references, provenance, license, and publisher authorization reference/expiry |
| `issued_at`, `expires_at`, `verifier_version` | Freshness and verifier contract |
| `rollback_target` | Approved prior `release_id` + exact manifest SHA-256 + deployment binding |

Unknown values are explicit `null` where the schema permits them. They are not
zero, false, or successful evidence. Mutable revisions such as `main` and
`master` are rejected. The tag workflow emits a v2 manifest with unknown build,
artifact, deployment, and authorization fields null; it therefore cannot by
itself qualify a release. Existing v1 release assets can still be canonicalized
and receipt-bound, but are never promoted to v2 admission.

## Signed records and evidence

`sign_manifest` and `sign_evidence` construct a receipt entry containing the
record digest, actor, action, target, timestamp, previous hash, and entry hash,
then sign the canonical `(record, receipt entry)` pair. `open_signed_record`
reconstructs those exact bytes, recomputes the record and receipt hashes, checks
receipt ID/action/target/timestamp bindings, and calls the supplied cryptographic
verifier. Record kind and schema must agree. For a v2 manifest, the verifier
always derives the same stable ID used by `prepare_manifest` before checking the
receipt target, including when a caller supplies an expected target or the
manifest has no `release_id`; an unprepared envelope cannot skip that binding.
Missing signatures, invalid
signatures, receipt tampering, and
record/digest mismatches fail closed. Proof `receipt_sha256` values additionally
require an explicit `receipt_verifier` callback; an unresolvable reference is
UNKNOWN and a negative resolution fails closed. Indexed proof receipts are
opened through the same verifier with a self-target equal to their indexed
record digest, an allowlisted action/schema pairing, and receipt ID/target
checks; manifest-signed envelopes cannot be indexed as proof receipts at all,
including self-targeted or unprepared v2 envelopes.

An evidence bundle contains `manifest_sha256`, `observed_at`, and named checks.
Each check has `PASS`, `FAIL`, or `UNKNOWN`, a public proof object, and a
self-hashed `proof_sha256`. Source/build checks require receipt references and
exact source/workflow/run/artifact bindings. Test, policy, deployment, runtime,
and freshness proofs are checked against the manifest. `hf_readback` binds the
complete HF repo-type/revision/artifact inventory, including model base and
adapter lineage, and is mandatory whenever HF assets or model lineage are
present, including lineage-only inventories. Null or empty
required revisions/artifacts and missing model lineage make the affected gates
UNKNOWN; duplicate artifact paths are rejected. It may also carry
Forge-compatible volatile observations
(`observed_hub_revision_before_binding`, `hub_files`, and runtime latency/memory
metadata). Exact matches set both readback flags true. Volatile-only differences
set `publication_status=PUBLICATION_LAG`, identity-readback true, exact-byte
readback false, and return field-level `existing`/`intended` differences with a
non-qualifying HOLD. Stable repo/revision/artifact or non-publication file
changes instead return `STABLE_CONTENT_CONFLICT` and fail closed. The registry
does not implement Forge's upload/publisher path.

Private records are not part of a public manifest or evidence bundle. Use a
separate caller-controlled private store for them. `public_projection` removes
private-record envelopes and sensitive fields after normalizing camelCase,
spaces, dots, and other key separators (including envelope member names).
Complete normalized components, prefixes, and compact forms also cover
plural, prefixed, separator-free, and all-caps variants such as `apiKeys`,
`apikeys`, `APIKeys`, `tokenValue`, `tokenvalue`, `DBPasswords`, and compact
`authorizationheader`/`AUTHORIZATIONHEADER` forms; public validation rejects
tokens, credentials, tenant data, raw secrets, and key-like fields under those
spellings. Non-ASCII envelope keys are excluded before unwrapping so they cannot
be normalized into a public member. Test fixtures use only
synthetic signatures and `.invalid` references, not real evidence.

## Admission and statuses

The eight admission inputs are:

```text
source_verified
build_attested
tests_passed
policy_authorized
artifacts_match
deployment_matches
runtime_healthy
evidence_fresh
```

`admit` is exactly `all(...)` over those inputs, with only literal `True`
qualifying. A missing input is `UNKNOWN`, never a pass. `artifacts_match`
also requires HF readback when HF assets or model lineage are present. Policy admission requires
an explicit publisher allowlist; an expired authorization fails. Evidence and
manifest timestamps are checked against the evaluation time and a finite,
non-negative TTL. The separate rollback gate can make the status DENIED and
`qualified` false without changing this eight-input `admit` value; explicit
failures remain latched. Rollback approval requires the release ID, exact manifest
digest, deployment target, and deployed revision; pair-only references are
UNKNOWN and deployment mismatches fail closed. When a rollback validator is
also supplied, its result is conjunctive with the four-part allowlist binding:
it cannot override a mismatch, and pair-only approval remains UNKNOWN even if
the validator returns true. A validator by itself is not an approval record:
with no four-part allowlist entry, rollback replay remains UNKNOWN and the
release cannot be PRODUCTION_READY.

Statuses are deliberately separate:

- `BUILD_VERIFIED`: source, build, tests, and artifact evidence pass.
- `DEPLOYED_VERIFIED`: build evidence plus policy, deployment, and runtime pass.
- `PRODUCTION_READY`: all eight inputs pass, HF readback passes, the target is
  production, and the rollback target is explicitly approved. `qualified` is
  true only for this state.
- `HOLD`: evidence is incomplete/unknown and no explicit failure has latched.
- `DENIED`: an explicit failure or invalid signature/digest/binding exists.

`merge_decisions` keeps explicit failures sticky for the same release. A later
success is marked `LATER_SUCCESS_SUPPRESSED` and cannot erase an earlier
failure. Merged decisions recompute `admit` from their retained checks, so the
exact eight-input formula remains true even when a rollback-only failure keeps
the status DENIED and `qualified` false. Complete successful states are
monotonic. A later incomplete or
UNKNOWN observation is current and non-qualifying rather than being hidden by
an older approval. `PUBLICATION_LAG` remains a non-qualifying HOLD and is not
hidden by an older approval, but a later exact readback can supersede it.
Decisions from
volatile retries always carry the new manifest digest, never the old bytes'
digest.

The decision includes deterministic JSON-pointer `differences` for mismatches,
for example `/source/source_commit` or `/hf_repos/0/repo_type`, with expected
and actual public values. Duplicate checks/records and invalid proof digests
are reported rather than silently deduplicated.

## Database and rollback replay

Migration `0005_release_admission.sql` is additive to the existing guarded
SQLite/D1 chain. It adds release manifest, append-only decision, and rollback
records without changing existing registry or receipt tables. No remote D1
migration is performed by this PR.

`registry_db/release_store.py` provides the single-writer local adapter:

- `record_release` authenticates the manifest, derives the decision through the
  verifier, and stores it idempotently by release ID + manifest digest. Exact
  identical retries are no-ops. Same-identity volatile-only byte differences
  return `PUBLICATION_LAG` with field-level existing/intended values and no
  overwrite; stable-content mismatch under one identity raises
  `STABLE_CONTENT_CONFLICT`. A stable content change receives a new release ID
  and never overwrites the old row. Decisions are append-only and hash-linked.
- `get_approved_manifest` returns a record only when its latest decision
  qualifies and its row key, row/JSON fields, and signature authenticate. The
  row key must equal the signed prepared release identity. Manifest, decision,
  and rollback tables have append-only triggers; `verify_database` recomputes
  decision hashes/links, cross-binds every decision's `manifest_sha256` to its
  referenced manifest row, rejects orphan decisions (including null-digest
  rows), validates the eight-check `admit` formula and all qualification
  invariants (including readback/publication state), and can authenticate every
  signed record. Rehashed rows cannot forge an approved decision.
- `replay_rollback` verifies the current and target signed records, the exact
  approved target digest/deployment binding, the original registry receipt
  chain, migration guard, and decision chain. With supplied signed evidence it
  also re-runs admission for the target. It records a replay observation only;
  it never deploys or rewrites history and does not commit a caller transaction.
- `public_release` returns a public projection of the prepared, decision-bound
  manifest only after authentication (including row-key and decision binding
  checks); without a verifier it returns no release bytes and marks the result
  unverified.

Private records are not stored in these public release tables.

## Commands and tests

Canonicalization and envelope creation are offline:

```bash
python tools/release_manifest.py canonicalize manifest.json manifest.canonical.json
python tools/release_manifest.py signing-payload manifest.canonical.json signing.json
python tools/release_manifest.py seal manifest.canonical.json manifest.sig signed.json
python tools/release_manifest.py public signed.json public.json
```

The admission API is `release.verify_admission` / `verify_release_admission`.
`tools/verify_release.py` emits one deterministic JSON decision. Real cosign
verification is opt-in with `--cosign-certificate` and `--cosign-identity`; it
does not disable certificate or transparency-log checks. The signature must be
over `signing-payload` bytes with the same actor/timestamp/sequence options.
`--receipt-index` maps proof receipt digests to signed receipt envelopes for
cosign-verified resolution. `--approved-rollback` requires
`RELEASE_ID=SHA256,TARGET,REVISION` (semicolon-separate multiple entries).
Without signature and receipt verification, the command cannot qualify a release.

Source-only tests:

```bash
python -B -m unittest tests.test_release_admission -v
python -B -m unittest tests.test_verify_receipt -v
```

`tests/test_release_admission_integration.py` is staged only and skipped unless
`SZL_RELEASE_INTEGRATION=1` is explicitly set in an authorized environment. It
requires operator-supplied signed artifacts, expected decisions, a signed
receipt index, full rollback bindings, and (for the D1 case) an export. It was
not run for this change. No scanner, branch-protection,
or review requirement is waived.

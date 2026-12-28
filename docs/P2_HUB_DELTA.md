# Compare the public catalog with Hub metadata

Run from a reviewed checkout with Python 3.11 or later. This optional
diagnostic reads the same dated P2 snapshot as the
[local catalog browser](PUBLIC_CATALOG_BROWSER.md). It never edits the
catalog, starts a service or grants publication approval.

```sh
python -B -m tools.p2_hub_delta --listings
python -B -m tools.p2_hub_delta --confirm-revisions
```

Choose one mode. Both make two anonymous listings with different page
sizes. Only the second command also reads each listed revision twice,
once after each listing. It waits 301 seconds between batches to respect
the observed five-minute API window. Other clients may share the quota.
A rejected request ends the comparison without retry. The underlying
observer checks a 900-second elapsed budget and socket timeouts. A
blocking system call can still outlast this budget.

## Interpret the JSON

The catalog digest covers the committed JSONL bytes. GitHub repositories
and Hub buckets are counted separately under `excluded`. For each of
models, datasets, Spaces and kernels, match the exact type and case-sensitive
identifier. A similarly named dataset cannot qualify a model.

- `catalog_only_unconfirmed` counts rows absent from both listings. A
  listing omission, including a reserved organization profile, gives no
  evidence of deletion, visibility or motive. Recheck the target with its owner.
- `listing_only` counts identities outside this dated projection. Review
  rights, provenance and publication policy before considering inclusion.
- `revision_differs` requires a known catalog pin. Establish lineage before
  inferring which revision is newer. `catalog_revision_unknown` counts
  shared identities lacking a valid pin in the catalog.
- `revision_equal` is partitioned by reported gating. Space listings may
  omit gating. An unknown gate remains unknown until confirmed.
  Matching metadata cannot demonstrate file access, file content, license
  rights, producer identity, training quality or runtime availability.

Catalog total equals the two shared revision counts plus unknown catalog
pins and catalog-only rows. Listing total uses listing-only rows instead.
The observations are time bounded. A pair of listings can share the same
omission or reflect cached responses.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Typed identities and revision pins agree within the observed scope, even if access is gated or unknown |
| 1 | A comparison completed with a membership difference, a different revision, or an unknown catalog pin |
| 2 | Invalid arguments, invalid snapshot, failed requests, elapsed window, or observations disagreeing between passes |

All reports remain **HOLD**. A failed comparison returns a fixed phase and
no asset counts. Use the existing projection visibility checks and release
process separately. No identifier, raw error, provider payload, cookie or
token is included in the output.

Offline tests use synthetic records and a simulated clock.

```sh
python -B -m unittest discover -s tests -p 'test_p2_hub_delta.py'
python -B -O -m unittest discover -s tests -p 'test_p2_hub_delta.py'
```

See the Hub documentation on [revisions](https://huggingface.co/docs/huggingface_hub/en/guides/download),
[gated access](https://huggingface.co/docs/hub/en/models-gated)
and [request limits](https://huggingface.co/docs/hub/en/rate-limits).

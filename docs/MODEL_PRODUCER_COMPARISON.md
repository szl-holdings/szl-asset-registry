# Compare model workorders with source declarations

Run this offline from the repository root on an authorized owner system. No network client or provider login is used. Keep all inputs and the aggregate report in the owner environment.

```sh
python -m tools.reconcile_model_producers \
  --orders "$WORKORDERS" "$WORKORDERS_SHA256" \
  --private "$PRIVATE_AUDIT" "$PRIVATE_AUDIT_SHA256" \
  --public "$PUBLIC_AUDIT" "$PUBLIC_AUDIT_SHA256"
```

Use the expected SHA-256 of each original file, including its line endings. The three files are a v1 Dojo model qualification worklist and the corresponding private and public model source-declaration audits. The two audit partitions must be disjoint and cover the same immutable model revisions as the worklist. Each row must retain the metadata-only review boundary. The tool emits counts, never asset names or source hints. Any invalid input returns a generic HOLD and exit 2.

## Compare evidence for individual artifacts

Optionally supply both `--declarations PATH SHA256` and `--observations PATH SHA256` from separate sources. Use independent raw-byte observations. Never copy a declaration into the observations file. The tool compares the supplied values and cannot attest how either file was collected.

Each document contains `schema`, `owner_only: true` and a nonempty `rows` array. Use `szl.producer-declarations/v1` and `szl.producer-observations/v1` respectively. The pair fixture in [the tests](../tests/test_reconcile_model_producers.py) gives a complete synthetic example. An evidence subset is valid only if the records on its two sides correspond exactly.

- Identify the model and revision, visibility, source visibility, repository slug, positive numeric GitHub repository ID and executed commit.
- Record one role per receipt. The roles are training, evaluation, derivative, publication and reference. Bind form, path and artifact SHA-256 separately from the receipt content SHA-256 and its Git blob ID.
- Training and evaluation require a corpus digest. Evaluation also needs a scorer digest. Derivatives and adapter, merged or quantized training and evaluation need an executed base revision. Use JSON null for inapplicable pins.
- Declarations must retain HOLD. Observations carry UTC observation time, integrity, signer, rights and independent review status. The 24-hour comparison window applies to the observation, regardless of when the historical run occurred.

Matching records never establish producer authority, an evaluation pass or permission to train, serve or publish. Legacy catalog hints remain unchanged. No output feeds a public projection automatically.

# Pointer consolidation review

Use the existing asset registry as the typed catalog, not a new GitHub source repository for every model or dataset. A pointer-only repository is not a producing checkout. Keep its history and existing references until a separately approved, dependency-checked migration. No model or dataset is deleted by this process.

The offline structural review gate consumes an owner-supplied JSON review plan with schema szl.pointer-consolidation-review/v1. It checks unique stable repository IDs, typed target identities, nonzero immutable SHA syntax, exact-case typed target names, strict declared file-role counts and recommendation-role compatibility, archive state, non-promotion flags, and one recomputed count form. Unknown schema fields, duplicate JSON keys and nonfinite JSON constants are rejected. It does not prove that input assertions are true. A valid plan is a review queue, never an archive approval. No network, provider API, credentials, database mutations, output identifiers, or publication authority are used.

Run the tool with an owner-controlled local plan (never commit that input to this public repository):

    python tools/validate_pointer_review.py /path/to/private-review.json
    python -m unittest discover -s tests -p test_pointer_review.py
    python -O -m unittest discover -s tests -p test_pointer_review.py

The result contains only aggregate review counts; keep even that result owner-only unless separately reviewed for disclosure. The date-specific revision_20261224 key is accepted for the existing v1 review snapshot; new plans should use revision, never both. Reject absent/ambiguous target evidence. Future migration must independently verify provider revision and public rights; exact Git tree, heads, refs, releases, issues, dependencies, publishers, citations, live consumers, and source authority; then owner approval and rollback. Keep typed source bindings and public/private projections in the existing registry. Model files and evaluation/serving evidence remain independent qualification gates.

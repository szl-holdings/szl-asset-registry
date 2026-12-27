# Estate launch workorders (owner-private)

The launch planner adapts Google SRE release and launch coordination, Google's ML Test Score, GitHub artifact attestations, Hugging Face model/dataset cards, and Hub kernel requirements. It is a source-only work scheduler, not a release verifier, scoring dashboard, or credentialed provider client. Every asset remains HOLD until the existing independently verified release authority accepts exact evidence. Use the canonical registry/release-manifest verifier for admission, not this generator.

Common gate: typed identity + immutable source, rights/owner, dependency security, independent review. Kind-specific gates are enumerated in code. Archived pointers are preservation/producer-review workorders, not new apps. An omitted revision or unknown visibility prioritizes resolution, does not authorize training or publication. A filename candidate is not trained weights or readiness.

The planner consumes a bounded owner-private inventory CSV with typed rows; stdout is aggregate only. The optional row output is explicitly named, never overwritten and only enabled on qualified Linux local filesystems. It requires a directly owner-controlled directory mode 0700, no symlink traversal, no extended access/default ACLs, and verified 0600 file ownership before writing. It publishes a complete file via an exclusive same-directory hard link; errors and unverified ACL or filesystem semantics refuse row export rather than claim privacy. On Windows or unsupported storage, omit `--owner-private-out` for aggregate-only execution; use a separately reviewed Windows ACL export implementation rather than a permission guess. Never commit owner-private workorders or share them with external model providers. Public export requires a separate allowlist and review.

References:
- https://sre.google/sre-book/launch-checklist/
- https://sre.google/sre-book/release-engineering/
- https://research.google/pubs/the-ml-test-score-a-rubric-for-ml-production-readiness-and-technical-debt-reduction/
- https://docs.github.com/en/actions/concepts/security/artifact-attestations
- https://huggingface.co/docs/hub/model-cards
- https://huggingface.co/docs/hub/datasets-cards
- https://huggingface.co/docs/kernels/kernel-requirements
- https://huggingface.co/docs/hub/spaces-overview

Example (Linux; create a dedicated new owner-only directory):

```sh
mkdir -m 700 owner-private-output
python -I -B tools/build_estate_launch_workorders.py owner-private-inventory.csv --owner-private-out owner-private-output/launch-workorders.csv
```

Choose an owner-private location outside shared folders and version control. No raw paths or inventory values are printed on refusal. Output status is independent of release authority: `COMMITTED` means a complete owner-only file was linked and its directory synced. After a successful link, a failed temp-link cleanup reports `COMMITTED_CLEANUP_REQUIRED`, and a failed directory sync reports `COMMITTED_DURABILITY_UNVERIFIED` (or `COMMITTED_CLEANUP_AND_DURABILITY_REQUIRED` if both fail). These are not refusals: the final file exists, and remaining temp links stay owner-only. A prepublication failure that leaves a temp file reports `REFUSED_CLEANUP_REQUIRED`; an unverifiable link outcome reports `PUBLICATION_UNKNOWN_CLEANUP_REQUIRED`, preserving the owner-only temp. No error is treated as permission to retry or overwrite. Inspect the named owner-private directory separately; do not run another export to the same path. `REFUSED_OR_UNAVAILABLE` is a prepublication refusal with no newly committed result.
Exit 2 is expected: this tool cannot authorize releases, even with a complete inventory.

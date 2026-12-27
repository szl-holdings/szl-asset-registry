# Estate launch workorders (owner-private)

The launch planner adapts Google SRE release and launch coordination, Google's ML Test Score, GitHub artifact attestations, Hugging Face model/dataset cards, and Hub kernel requirements. It is a source-only work scheduler, not a release verifier, scoring dashboard, or credentialed provider client. Every asset remains HOLD until the existing independently verified release authority accepts exact evidence. Use the canonical registry/release-manifest verifier for admission, not this generator.

Common gate: typed identity + immutable source, rights/owner, dependency security, independent review. Kind-specific gates are enumerated in code. Archived pointers are preservation/producer-review workorders, not new apps. An omitted revision or unknown visibility prioritizes resolution, does not authorize training or publication. A filename candidate is not trained weights or readiness.

The planner consumes a bounded owner-private inventory CSV with typed rows; stdout is aggregate only. The optional output is owner-private, explicitly named, never overwritten. Never commit owner-private workorders or share them with external model providers. Public export requires a separate allowlist and review.

References:
- https://sre.google/sre-book/launch-checklist/
- https://sre.google/sre-book/release-engineering/
- https://research.google/pubs/the-ml-test-score-a-rubric-for-ml-production-readiness-and-technical-debt-reduction/
- https://docs.github.com/en/actions/concepts/security/artifact-attestations
- https://huggingface.co/docs/hub/model-cards
- https://huggingface.co/docs/hub/datasets-cards
- https://huggingface.co/docs/kernels/kernel-requirements
- https://huggingface.co/docs/hub/spaces-overview

Example: python -I -B tools/build_estate_launch_workorders.py owner-private-inventory.csv --owner-private-out launch-workorders.csv
Exit 2 is expected: this tool cannot authorize releases, even with a complete inventory.

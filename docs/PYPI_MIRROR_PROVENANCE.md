# Archived PyPI mirror evidence triage

The 12 declared archived PyPI pointers remain pointers, not executable package producers. Run the offline classifier on a separately acquired public PyPI Integrity/JSON API observation. It always reports HOLD for release and ownership, even when every file's metadata identifies a consistent candidate producer. It never fetches or installs a distribution, archives a repository, or modifies provider state.

Inputs use szl.pypi-mirror-observation/v1: exact 12 normalized project rows, observation timestamp, explicit HTTP response, repository claims, latest version, complete artifact inventory, SHA-256, yanked status, per-file provenance status, publisher metadata and subject digest match. Cryptographic verification is explicitly false; use the official PyPI attestation verifier and independently reviewed source/publisher evidence separately. Foreign repository claims, missing publisher identity or partial coverage never qualify. Every declared wheel/sdist filename must parse with the official Python Packaging parser and match the normalized project, exact normalized PEP 440 version and declared distribution type. Unsupported historical filenames, malformed versions and missing parser fail closed.

This offline audit tool requires Python >=3.10 and `packaging==26.4`; install in an isolated environment with the official wheel hash pinned in `.github/workflows/validate.yml`. No package is installed by the audit itself; no network is used by the classifier.

For example:
python -I -B tools/audit_pypi_mirror_provenance.py observed.json
Exit 2 is expected; review candidates and HOLD reasons. Do not reset historical inventories or archive/delete new projects from this output.

Public references: https://docs.pypi.org/api/integrity/ ; https://docs.pypi.org/attestations/consuming-attestations/ ; https://packaging.python.org/en/latest/specifications/name-normalization/

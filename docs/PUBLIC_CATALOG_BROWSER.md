# Public P2 catalog browser

This is a local Python frontend and read-only JSON API over the committed
[public P2 projection](../registry/p2/README.md). It requires Python 3.11+
and the repository checkout. It has no dependencies outside the standard
library.

```sh
python -B tools/browse_public_catalog.py --port 8765
```

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/). Filter by typed asset
kind, recorded build status, or asset name. The table and JSON API share
the same query implementation. Revisions, build and runtime observations,
license metadata and binding evidence are dated observations; they may be
stale. The digest in the UI binds the input file bytes.

## JSON query

```sh
curl 'http://127.0.0.1:8765/api/catalog/v1?kind=hf_space&limit=25&page=1'
```

The envelope identifies the catalog scope and SHA-256, the total committed
public row count, counts by typed kind, filtered row count, page, limit and
the current page of asset observations. Filters are optional. Limits
range from 1 to 100, pages from 1 to 100000, and the search term is limited
to 120 printable characters. Unknown fields, duplicate parameter names and
invalid values return 400. Requests may use GET or HEAD. There is no write
API. A filter returns a zero-row result when no rows match.

## Boundaries and usage

- The application binds only to IPv4 loopback and accepts its own local
  Host header. It is a local review surface. A deployed authenticated
  service needs its own operational and access-control design.
- The loader checks the catalog bytes against the adjacent SHA256SUMS file,
  refuses malformed or duplicate typed rows and denies nonpublic or denied
  identities. The checksum verifies consistency within the reviewed
  checkout; it does not authenticate an independent publisher.
- The application projects only the fields listed in the JSON envelope.
  It does not serve nested raw catalog objects or read private
  inventories, SQLite, the registry proposal outbox or provider APIs.
- The server bounds the input catalog at 32 MB and refuses an oversized
  or damaged file. It logs no submitted query values.
- No current visibility, trained model, operational service, license rights,
  producer provenance, source-binding promotion or release authorization is
  asserted. No consolidation action or mutation is permitted.

## Verification

```sh
python -B -m unittest discover -s tests -p test_public_catalog_browser.py -v
python -B -O -m unittest discover -s tests -p test_public_catalog_browser.py -v
```

The tests create disposable synthetic input files and exercise the HTTP
contract on an ephemeral loopback port. No cloud account, signing key,
provider API or remote database is required.

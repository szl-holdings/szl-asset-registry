#!/usr/bin/env python3
"""Loopback-only browser and JSON API for the committed public P2 catalog.

The public projection is a dated, committed observation. This server performs
no provider reads, authenticates no producer, uses no SQLite or credentials,
and has no write methods. The adjacent manifest checks catalog byte integrity,
not publisher identity or present-day visibility.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import hashlib
from html import escape
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlencode
from wsgiref.simple_server import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[1]
KINDS = ("github_repo", "hf_model", "hf_dataset", "hf_space", "hf_kernel", "hf_bucket")
HUB_TYPES = {kind: kind.removeprefix("hf_") for kind in KINDS[1:]}
BUILD = {"SUCCESS", "FAILURE", "PENDING", "UNKNOWN"}
RUNTIME = {"RUNNING", "BUILDING", "RUNNING_APP_STARTING", "PAUSED", "STOPPED",
           "SLEEPING", "RUNTIME_ERROR", "BUILD_ERROR", "CONFIG_ERROR",
           "NO_APP_FILE", "DELETING", "UNKNOWN"}
LICENSE = {"DETECTED", "DETECTED_NOASSERTION", "DECLARED_OTHER", "DECLARED_MULTIPLE",
           "FILE_PRESENT_ID_UNKNOWN", "UNKNOWN"}
BINDING = {"NONE_FOUND", "NOT_APPLICABLE_GITHUB_REPO",
           "NOT_A_HOST_BINDING_TARGET_NAMES_DIFFERENT_ASSET",
           "HOST_BINDING_ALL_CLAIMED_FILES_BYTE_MATCH",
           "HOST_BINDING_PARTIAL_BYTE_MATCH_DECLARED_SOURCE_PIN_ONLY"}
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
MAX_BYTES = 32_000_000
SCOPE = "COMMITTED_PUBLIC_PROJECTION"


class CatalogError(ValueError):
    """Safe fixed messages for invalid snapshot or request."""


def require(ok, message):
    if not ok:
        raise CatalogError(message)


def unique_object(items):
    result = dict(items)
    require(len(result) == len(items), "duplicate JSON key")
    return result


def nonfinite(_value):
    raise CatalogError("nonfinite JSON number")


def decode(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                          parse_constant=nonfinite)
    except (UnicodeError, ValueError):
        raise CatalogError("invalid catalog JSON") from None


def bounded_bytes(path, limit):
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    require(0 < len(raw) <= limit, "invalid catalog input size")
    return raw


def known(value, allowed):
    return value if isinstance(value, str) and value in allowed else "UNKNOWN"


def revision(value):
    if isinstance(value, str) and SHA40.fullmatch(value) and value != "0" * 40:
        return value
    return "UNKNOWN"


def observed_at(value):
    if isinstance(value, str) and len(value) <= 40:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if dt.utcoffset() is not None:
                return dt.isoformat()
        except ValueError:
            pass
    return "UNKNOWN"


def public_row(row, denied):
    """Keep only narrowly typed display fields; never return the original document."""
    require(type(row) is dict and row.get("visibility") == "public" and
            row.get("catalog_version") == "p2-v2", "nonpublic or unsupported catalog row")
    kind, name, ident = row.get("asset_kind"), row.get("name"), row.get("asset_id")
    require(isinstance(kind, str) and kind in KINDS and isinstance(name, str),
            "invalid typed asset identity")
    owner, sep, short = name.partition("/")
    require(sep and owner == ("szl-holdings" if kind == "github_repo" else "SZLHOLDINGS")
            and NAME.fullmatch(short) and short not in (".", "..")
            and ident == kind + ":" + name, "invalid typed asset identity")
    require(hashlib.sha256(name.encode()).hexdigest() not in denied,
            "denied public asset identity")
    if kind == "github_repo":
        pin = revision(row.get("immutable_github_sha"))
    else:
        expected = HUB_TYPES[kind] + ":" + name + "@"
        value = row.get("typed_hub_id_revision")
        pin = revision(value[len(expected):]) if isinstance(value, str) and value.startswith(expected) else "UNKNOWN"
    build = row.get("build_test_results")
    runtime = row.get("runtime_state")
    license_info = row.get("license_evidence")
    binding = row.get("source_binding_evidence")
    return {
        "asset_id": ident, "kind": kind, "name": name, "revision": pin,
        "observed_at": observed_at(row.get("observed_at")),
        "build_observation": known(build.get("status"), BUILD) if isinstance(build, dict) else "UNKNOWN",
        "runtime_observation": known(runtime.get("state"), RUNTIME) if isinstance(runtime, dict) else "UNKNOWN",
        "license_metadata": known(license_info.get("status"), LICENSE) if isinstance(license_info, dict) else "UNKNOWN",
        "binding_observation": known(binding.get("grade") if isinstance(binding, dict) else binding, BINDING),
    }


class Catalog:
    def __init__(self, root=ROOT):
        root = Path(root)
        directory = root / "registry" / "p2"
        manifest = bounded_bytes(directory / "SHA256SUMS", 64_000)
        try:
            lines = manifest.decode("ascii").splitlines()
        except UnicodeError:
            raise CatalogError("invalid catalog digest manifest") from None
        pins = [line.split() for line in lines if line.endswith("  catalog.public.jsonl")]
        require(len(pins) == 1 and len(pins[0]) == 2 and SHA256.fullmatch(pins[0][0]),
                "missing or ambiguous catalog digest")
        raw = bounded_bytes(directory / "catalog.public.jsonl", MAX_BYTES)
        self.digest = hashlib.sha256(raw).hexdigest()
        require(self.digest == pins[0][0], "catalog digest mismatch")
        deny = decode(bounded_bytes(root / "data" / "public_projection_deny_hashes_20261226.json", 1_000_000))
        require(type(deny) is dict and deny.get("schema") == "szl.public-projection-deny-hashes/v1",
                "invalid projection deny list")
        hashes = deny.get("denied_id_sha256")
        require(type(hashes) is list and all(isinstance(x, str) and SHA256.fullmatch(x) for x in hashes)
                and len(set(hashes)) == len(hashes), "invalid projection deny list")
        self.rows = []
        seen = set()
        denied = set(hashes)
        for line in raw.splitlines():
            if not line.strip():
                continue
            row = public_row(decode(line), denied)
            identity = (row["kind"], row["name"].casefold() if row["kind"] == "github_repo" else row["name"])
            require(identity not in seen, "duplicate typed catalog identity")
            seen.add(identity)
            self.rows.append(row)
        require(self.rows, "empty public catalog")
        self.rows.sort(key=lambda row: row["asset_id"])
        self.counts = dict(sorted(Counter(row["kind"] for row in self.rows).items()))

    def browse(self, params):
        q, kind, state, page, limit = params
        rows = [row for row in self.rows
                if (not q or q.casefold() in row["name"].casefold())
                and (not kind or row["kind"] == kind)
                and (not state or row["build_observation"] == state)]
        offset = (page - 1) * limit
        return {
            "schema": "szl.public-catalog-browser/v1", "scope": SCOPE,
            "catalog_sha256": self.digest,
            "visibility": "recorded_public", "live_observation": False,
            "production_authorization": False, "mutation_allowed": False,
            "snapshot_count": len(self.rows), "counts_by_kind": self.counts,
            "filtered_count": len(rows), "page": page, "limit": limit,
            "items": rows[offset:offset + limit],
        }


def query_params(raw):
    require(len(raw) <= 1500 and re.search(r"%(?![0-9a-fA-F]{2})", raw) is None,
            "invalid query")
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                          max_num_fields=5, encoding="utf-8", errors="strict")
    except (UnicodeError, ValueError):
        raise CatalogError("invalid query") from None
    values = dict(pairs)
    require(len(pairs) == len(values) and set(values) <= {"q", "kind", "state", "page", "limit"},
            "invalid query")
    q, kind, state = (values.get(key, "") for key in ("q", "kind", "state"))
    require(len(q) <= 120 and all(c.isprintable() for c in q), "invalid search")
    require(not kind or kind in KINDS, "invalid kind")
    require(not state or state in BUILD, "invalid build observation")
    def number(key, default, maximum):
        raw_value = values.get(key, str(default))
        require(re.fullmatch(r"[1-9][0-9]{0,5}", raw_value), "invalid page or limit")
        value = int(raw_value)
        require(1 <= value <= maximum, "invalid page or limit")
        return value
    return q, kind, state, number("page", 1, 100_000), number("limit", 25, 100)


STYLE = """*{box-sizing:border-box} body{margin:0;background:#f4f6f8;color:#162330;font:16px/1.45 system-ui,sans-serif}
header{background:#172f40;color:white;padding:1.6rem max(calc((100vw - 1160px)/2),1rem)}
main{max-width:1160px;margin:auto;padding:1.4rem 1rem}h1{font-size:1.85rem;margin:.2rem 0}
p{margin:.55rem 0}.muted{color:#42576a}.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(134px,1fr));gap:.6rem;margin-bottom:1.25rem}
.metric,form,.table-wrap{border:1px solid #c8d3dd;background:white;border-radius:8px;padding:.8rem}
.metric strong{display:block;font-size:1.5rem;line-height:1.2}form{display:flex;flex-wrap:wrap;gap:.8rem;align-items:flex-end}
label{display:flex;flex-direction:column;gap:.25rem;font-size:.9rem;font-weight:600}
input,select,button{font:inherit;border:1px solid #6a8295;border-radius:5px;padding:.4rem .55rem;background:white;color:inherit;max-width:100%}
button{background:#14516a;color:white;border-color:#14516a;cursor:pointer}a{color:#0b5674}
a:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid #1e8cc1;outline-offset:3px}
.table-wrap{overflow:auto;padding:0}table{border-collapse:collapse;width:100%;font-size:.88rem}
th{text-align:left;background:#e6ecf1}th,td{padding:.7rem;border-bottom:1px solid #dbe2e8;vertical-align:top}
td:first-child{overflow-wrap:anywhere}td code{font-size:.8rem;overflow-wrap:anywhere}tbody tr:last-child td{border:0}
.pager{display:flex;gap:1rem;flex-wrap:wrap;margin-top:1rem}footer{margin-top:1.4rem;overflow-wrap:anywhere}"""


def render(data, params):
    q, kind, state, page, limit = params
    esc = lambda x: escape(str(x), quote=True)
    def options(values, selected, first):
        return '<option value="">' + esc(first) + "</option>" + "".join(
            '<option value="' + esc(v) + '"' + (" selected" if v == selected else "") + ">"
            + esc(v.replace("_", " ")) + "</option>" for v in values)
    cards = "".join('<div class="metric"><strong>' + esc(n) + "</strong>" +
                    esc(k.replace("_", " ")) + "</div>" for k, n in data["counts_by_kind"].items())
    tbody = ""
    for row in data["items"]:
        tbody += "<tr><td><strong>" + esc(row["name"]) + "</strong><br>" + esc(row["kind"]) + "</td>"
        tbody += "<td><code>" + esc(row["revision"]) + "</code><br>" + esc(row["observed_at"]) + "</td>"
        tbody += "".join("<td>" + esc(row[key]) + "</td>" for key in
                         ("build_observation", "runtime_observation", "license_metadata", "binding_observation")) + "</tr>"
    if not tbody:
        tbody = '<tr><td colspan="6">No matching rows on this page.</td></tr>'
    def link(p, label):
        return '<a href="/?' + esc(urlencode({"q": q, "kind": kind, "state": state,
                                               "page": p, "limit": limit})) + '">' + label + "</a>"
    nav = (link(page - 1, "Previous page") if page > 1 else "") + " " + (
        link(page + 1, "Next page") if page * limit < data["filtered_count"] else "")
    api_link = '/api/catalog/v1?' + esc(urlencode({"q": q, "kind": kind, "state": state, "page": page, "limit": limit}))
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>SZL public asset catalog</title>
<style>{STYLE}</style></head><body><header><h1>SZL public asset catalog</h1>
<p>Dated public projection · Metadata observations only</p></header><main>
<p>Browse the committed catalog. Visibility, build, license and runtime values reflect recorded metadata.
They may be stale. Current provider access, rights, producing source and release admission require independent verification.</p>
<section aria-label="Catalog counts" class="metrics">{cards}</section>
<form method="get" action="/"><label>Search asset name<input name="q" maxlength="120" value="{esc(q)}"></label>
<label>Asset kind<select name="kind">{options(KINDS, kind, "All asset kinds")}</select></label>
<label>Recorded build state<select name="state">{options(sorted(BUILD), state, "Any build state")}</select></label>
<input type="hidden" name="limit" value="{esc(limit)}"><button type="submit">Filter</button><a href="/">Clear</a></form>
<p><strong>{esc(data["filtered_count"])}</strong> matching rows of {esc(data["snapshot_count"])} · Page {esc(page)}
 · <a href="{api_link}">View JSON</a></p>
<div class="table-wrap"><table><caption class="muted">Recorded asset observations</caption><thead><tr>
<th scope="col">Asset</th><th scope="col">Recorded revision / observed time</th>
<th scope="col">Build</th><th scope="col">Runtime</th><th scope="col">License metadata</th><th scope="col">Binding evidence</th>
</tr></thead><tbody>{tbody}</tbody></table></div><nav class="pager" aria-label="Pagination">{nav}</nav>
<footer class="muted">Committed catalog SHA-256 <code>{esc(data["catalog_sha256"])}</code>.
No live provider reads or production authorization.</footer></main></body></html>"""


def app(catalog, port):
    """WSGI handler confined to local reads of the verified public projection."""
    def application(env, start_response):
        method = env.get("REQUEST_METHOD")
        route = env.get("PATH_INFO")
        api = route == "/api/catalog/v1"
        headers = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                   ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"),
                   ("Referrer-Policy", "no-referrer")]
        status = "200 OK"
        if env.get("HTTP_HOST") != f"127.0.0.1:{port}":
            status, body, content_type = "400 Bad Request", b"Invalid host", "text/plain"
        elif method not in ("GET", "HEAD"):
            status, body, content_type = "405 Method Not Allowed", b"Read-only catalog", "text/plain"
            headers.append(("Allow", "GET, HEAD"))
        elif route not in ("/", "/api/catalog/v1"):
            status, body, content_type = "404 Not Found", b"Not found", "text/plain"
        else:
            try:
                params = query_params(env.get("QUERY_STRING", ""))
                data = catalog.browse(params)
                body, content_type = ((json.dumps(data, ensure_ascii=False, allow_nan=False),
                                       "application/json") if api else (render(data, params), "text/html"))
                body = body.encode("utf-8")
            except CatalogError:
                status, body, content_type = "400 Bad Request", b"Invalid catalog query", "text/plain"
        headers.extend([("Content-Type", content_type + "; charset=utf-8"),
                        ("Content-Length", str(len(body)))])
        start_response(status, headers)
        return [b"" if method == "HEAD" else body]
    return application


class LocalRequestHandler(WSGIRequestHandler):
    """Avoid including submitted name queries in stderr logs."""
    def log_message(self, format, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765, help="local loopback port")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    try:
        catalog = Catalog()
        with make_server("127.0.0.1", args.port, app(catalog, args.port),
                         handler_class=LocalRequestHandler) as server:
            print(f"Public catalog browser: http://127.0.0.1:{args.port}/", flush=True)
            server.serve_forever()
    except (CatalogError, OSError):
        parser.exit(1, "Catalog unavailable. Verify the checkout and local port.\n")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

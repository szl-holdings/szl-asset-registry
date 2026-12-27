"""Standalone anonymous Hub inventory observation, never a publication gate.

No model/data retrieval, no authentication, no writes or CLI entry point.
The only returned evidence is aggregate counts plus explicit HOLD.  Caller
must own a new independent review and admission step; absence is not deletion.
"""
from __future__ import annotations
from collections import Counter
from datetime import datetime, timezone
import http.client
import json
import math
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, parse_qsl, urlencode
from urllib.request import (
    Request, build_opener, ProxyHandler, HTTPRedirectHandler,
)

ORIGIN = "https://huggingface.co"
ORG = "SZLHOLDINGS"
KINDS = ("models", "datasets", "spaces", "kernels")
ID = re.compile(r"(?a)SZLHOLDINGS/[A-Za-z0-9][A-Za-z0-9._-]{0,95}\Z")
REV = re.compile(r"[0-9a-f]{40}\Z")
MAX_BYTES = 8_000_000
MAX_ROWS = 800
MAX_PAGES = 20
MAX_CURSOR = 4096
MAX_WINDOW = 900.0
PAGE_SIZES = (100, 50)


class ObservationError(ValueError):
    """Static reason codes only; never contains response or route text."""


def require(condition, reason):
    if not condition:
        raise ObservationError(reason)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "DUPLICATE_JSON_KEY")
        result[key] = value
    return result


def bad_constant(_):
    raise ObservationError("INVALID_JSON_CONSTANT")


def finite_float(number):
    value = float(number)
    require(math.isfinite(value), "INVALID_JSON_CONSTANT")
    return value


def decode(body):
    require(type(body) is bytes and len(body) <= MAX_BYTES, "INVALID_BODY_SIZE")
    try:
        return json.loads(body.decode("utf-8"), object_pairs_hook=unique_keys,
                          parse_constant=bad_constant, parse_float=finite_float)
    except (UnicodeError, ValueError, RecursionError):
        raise ObservationError("INVALID_JSON") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ObservationError("REDIRECT_REFUSED")


def anonymous_get(url, timeout):
    """Anonymous HTTPS GET only; no ambient proxy/token/cookie handling."""
    validate_get_url(url)
    require(type(timeout) in (int, float) and 0 < timeout <= 15.0
            and math.isfinite(timeout), "INVALID_REQUEST_TIMEOUT")
    request_deadline = time.monotonic() + timeout
    try:
        # The builder's path/host are fixed before this boundary. Neither a
        # provider URL nor arbitrary request headers pass through the caller.
        request = Request(url, headers={"Accept": "application/json",
                                       "Accept-Encoding": "identity"},
                          method="GET")
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout) as response:
            # urllib's socket timeout is an inactivity bound, not a hard
            # elapsed-time limit. Reject results that overrun the budget.
            require(time.monotonic() <= request_deadline, "REQUEST_WINDOW_EXPIRED")
            require(response.status == 200, "HTTP_NOT_OK")
            require(response.geturl() == url, "RESPONSE_ORIGIN_CHANGED")
            require(response.headers.get_content_type() == "application/json",
                    "INVALID_MEDIA_TYPE")
            body = response.read(MAX_BYTES + 1)
            links = response.headers.get_all("Link", [])
            require(time.monotonic() <= request_deadline, "REQUEST_WINDOW_EXPIRED")
            return body, links
    except HTTPError as exc:
        try:
            exc.close()
        except (OSError, http.client.HTTPException):
            raise ObservationError("TRANSPORT_UNAVAILABLE") from None
        if exc.code == 429:
            raise ObservationError("RATE_LIMITED") from None
        if exc.code in (401, 403, 404):
            raise ObservationError("VISIBILITY_UNAVAILABLE") from None
        raise ObservationError("HTTP_NOT_OK") from None
    except (OSError, URLError, TimeoutError, http.client.HTTPException):
        raise ObservationError("TRANSPORT_UNAVAILABLE") from None


def list_url(kind, limit, cursor=None):
    require(kind in KINDS and limit in PAGE_SIZES, "INVALID_LIST_SCOPE")
    fields = {"author": ORG, "limit": str(limit), "full": "true"}
    if kind == "kernels":
        fields.update(sort="trendingScore", direction="-1")
    if cursor is not None:
        fields["cursor"] = cursor
    return ORIGIN + "/api/" + kind + "?" + urlencode(fields)


def next_cursor(links, kind, limit):
    require(type(links) is list and len(links) <= 1, "AMBIGUOUS_LINK")
    if not links:
        return None
    require(type(links[0]) is str and len(links[0]) <= MAX_CURSOR * 3, "INVALID_LINK")
    match = re.fullmatch(r'<([^<>]+)>;\s*rel="next"', links[0].strip())
    require(match is not None, "AMBIGUOUS_LINK")
    try:
        raw = match.group(1)
        require(not any(ord(c) < 33 or ord(c) > 126 for c in raw),
                "INVALID_LINK")
        url = urlsplit(raw)
        require(url.scheme == "https" and url.netloc == "huggingface.co"
                and url.path == "/api/" + kind and not url.fragment,
                "PAGINATION_SCOPE_CHANGED")
        require(re.search(r"%(?![0-9A-Fa-f]{2})", url.query) is None,
                "INVALID_PERCENT_ESCAPE")
        pairs = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True,
                          encoding="utf-8", errors="strict", max_num_fields=6)
        params = dict(pairs)
        expected = {"author", "limit", "full", "cursor"}
        if kind == "kernels":
            expected.update(("sort", "direction"))
            require(params.get("sort") == "trendingScore" and
                    params.get("direction") == "-1", "PAGINATION_SCOPE_CHANGED")
        require(len(pairs) == len(params) and set(params) == expected,
                "PAGINATION_SCOPE_CHANGED")
        require(params["author"] == ORG and params["limit"] == str(limit)
                and params["full"] == "true", "PAGINATION_SCOPE_CHANGED")
        cursor = params["cursor"]
        require(0 < len(cursor) <= MAX_CURSOR
                and all(33 <= ord(c) <= 126 for c in cursor),
                "INVALID_CURSOR")
        return cursor
    except (ValueError, UnicodeError):
        raise ObservationError("INVALID_PAGINATION_LINK") from None


def row_key(row):
    require(type(row) is dict, "INVALID_ROW")
    ident, revision = row.get("id"), row.get("sha")
    require(type(ident) is str and ID.fullmatch(ident) is not None
            and ".." not in ident and "--" not in ident
            and not ident.endswith((".", "-", ".git")),
            "INVALID_ID")
    require(type(revision) is str and REV.fullmatch(revision) is not None
            and revision != "0" * 40, "INVALID_REVISION")
    require(row.get("private") is False, "PUBLIC_VISIBILITY_UNCONFIRMED")
    return ident, revision


def gating(row, *, allow_missing=False):
    if allow_missing and "gated" not in row:
        return None
    value = row.get("gated")
    require(type(value) is bool or
            (type(value) is str and value in ("auto", "manual")),
            "GATING_UNCONFIRMED")
    # True is conservatively gated; the exact gating mode may be unknown.
    return value


def validate_get_url(url):
    """Transport accepts only reconstructed canonical org list/detail URLs."""
    try:
        require(type(url) is str and len(url) <= MAX_CURSOR * 3,
                "ORIGIN_REFUSED")
        p = urlsplit(url)
        require(p.scheme == "https" and p.netloc == "huggingface.co"
                and not p.fragment, "ORIGIN_REFUSED")
        pieces = p.path.split("/")
        require(len(pieces) >= 3 and pieces[:2] == ["", "api"]
                and pieces[2] in KINDS, "ROUTE_REFUSED")
        kind = pieces[2]
        if len(pieces) == 3:
            pairs = parse_qsl(p.query, keep_blank_values=True,
                              strict_parsing=True, max_num_fields=6,
                              encoding="utf-8", errors="strict")
            params = dict(pairs)
            require(len(pairs) == len(params) and params.get("limit") in
                    ("100", "50"), "ROUTE_REFUSED")
            cursor = params.get("cursor")
            require(cursor is None or (0 < len(cursor) <= MAX_CURSOR and
                    all(33 <= ord(c) <= 126 for c in cursor)), "ROUTE_REFUSED")
            require(url == list_url(kind, int(params["limit"]), cursor),
                    "ROUTE_REFUSED")
        else:
            require(len(pieces) == 7 and pieces[5] == "revision"
                    and not p.query, "ROUTE_REFUSED")
            ident, revision = row_key({"id": pieces[3] + "/" + pieces[4],
                                       "sha": pieces[6], "private": False})
            require(url == ORIGIN + "/api/" + kind + "/" + ident +
                    "/revision/" + revision, "ROUTE_REFUSED")
    except (ValueError, TypeError, UnicodeError):
        raise ObservationError("ROUTE_REFUSED") from None


def read_document(get, url, deadline, clock):
    budget = deadline - clock()
    require(budget > 0, "WINDOW_EXPIRED")
    body, links = get(url, min(15.0, budget))
    require(clock() <= deadline, "WINDOW_EXPIRED")
    document = decode(body)
    require(clock() <= deadline, "WINDOW_EXPIRED")
    return document, links


def one_listing(get, page_size, deadline, clock):
    rows = {}
    for kind in KINDS:
        cursor, visited = None, set()
        previous_count = len(rows)
        for _ in range(MAX_PAGES):
            doc, links = read_document(get, list_url(kind, page_size, cursor),
                                       deadline, clock)
            require(type(doc) is list and len(doc) <= page_size, "INVALID_PAGE")
            for row in doc:
                ident, revision = row_key(row)
                key = (kind, ident)
                require(key not in rows, "DUPLICATE_TYPED_ID")
                g = gating(row, allow_missing=(kind == "spaces"))
                rows[key] = (revision, g)
                require(len(rows) <= MAX_ROWS, "ROW_LIMIT")
            cursor = next_cursor(links, kind, page_size)
            if cursor is None:
                break
            require(doc and cursor not in visited, "EMPTY_PAGE_OR_CURSOR_CYCLE")
            visited.add(cursor)
        else:
            raise ObservationError("PAGE_LIMIT")
        require(len(rows) > previous_count, "EMPTY_TYPED_LIST")
    return rows


def confirm_row(get, key, observed, deadline, clock):
    kind, ident = key
    revision, observed_gating = observed
    # IDs and SHA are strictly canonical by one_listing; no raw provider URL.
    doc, links = read_document(
        get, ORIGIN + "/api/" + kind + "/" + ident + "/revision/" + revision,
        deadline, clock)
    require(links == [], "UNEXPECTED_DETAIL_LINK")
    require(row_key(doc) == (ident, revision), "IMMUTABLE_READBACK_MISMATCH")
    confirmed_gating = gating(doc)
    require(observed_gating is None or
            (type(observed_gating) is type(confirmed_gating)
             and observed_gating == confirmed_gating), "GATING_CHANGED")
    return confirmed_gating


def observe_public_hub(get=anonymous_get, *, clock=time.monotonic):
    """Bounded best-effort observation; always returns aggregate HOLD.

    Dependency injection is for offline tests and is not an attestation
    boundary. Even the real anonymous transport cannot provide an atomic
    visibility snapshot or rule out revocation after the last observation.
    Deadlines are checked before/after requests and after processing.
    Socket timeouts bound inactivity; neither a blocked read nor resolution
    is guaranteed to stop at the elapsed deadline. This is not a hard timeout.
    """
    begin = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    deadline = clock() + MAX_WINDOW
    try:
        first = one_listing(get, PAGE_SIZES[0], deadline, clock)
        details = {key: confirm_row(get, key, value, deadline, clock)
                   for key, value in sorted(first.items())}
        second = one_listing(get, PAGE_SIZES[1], deadline, clock)
        require(first == second, "CATALOG_CHANGED_DURING_OBSERVATION")
        # One final immutable check after second complete listing minimizes
        # stale visibility/gating, but cannot prove a globally atomic snapshot.
        check = {key: confirm_row(get, key, value, deadline, clock)
                 for key, value in sorted(second.items())}
        require(details == check, "DETAIL_CHANGED_DURING_OBSERVATION")
        counts = Counter(k for k, _ in first)
        gated = Counter(k for (k, _), g in details.items() if g is not False)
        end = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        require(end >= begin, "WALL_WINDOW_INVERTED")
        require(clock() <= deadline, "WINDOW_EXPIRED")
    except (ObservationError, OSError, TypeError, ValueError, RecursionError,
            http.client.HTTPException):
        return {"schema": "szl.anonymous-hub-observation-hold/v1",
                "status": "HOLD", "result": "OBSERVATION_REJECTED",
                "publication_authority": False, "identifier_output": "DISABLED"}
    return {
        "schema": "szl.anonymous-hub-observation-hold/v1",
        "status": "HOLD", "result": "TYPED_READBACKS_MATCHED",
        "publication_authority": False, "identifier_output": "DISABLED",
        "visibility_now": "NOT_ATTESTED",
        "producer_identity": "NOT_ATTESTED",
        "observed_window": {"start": begin, "end": end},
        "counts": {kind: counts[kind] for kind in KINDS},
        "gated_counts": {kind: gated[kind] for kind in KINDS},
    }

"""Block new public claims without matching anonymous Hub metadata.

The offline deny-list test remains independent. A denial does not prove that
a repo is private. Log aggregate counts only, including on malformed data.
"""
from collections import Counter
import json
import re
import secrets
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPRedirectHandler, Request

_ID_RE = re.compile(r"SZLHOLDINGS/[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_TYPES = {"models", "datasets", "spaces"}


def index(rows):
    if not isinstance(rows, list):
        raise ValueError("invalid asset list")
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid row")
        kind, ident, private = row.get("type"), row.get("id"), row.get("private")
        if (not isinstance(kind, str) or kind not in _TYPES or not isinstance(ident, str)
                or not _ID_RE.fullmatch(ident) or ".." in ident or "--" in ident
                or ident.endswith((".", "-", ".git")) or type(private) is not bool):
            raise ValueError("invalid typed asset or privacy field")
        key = (kind, ident)
        if key in result:
            raise ValueError("duplicate typed asset")
        result[key] = private
    return result


def additions(base, head):
    old = index(base)
    return {key for key, private in index(head).items() if not private and old.get(key, True)}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check_one(key, opener):
    kind, ident = key
    url = f"https://huggingface.co/api/{kind}/{ident}?expand=private"
    # A cached HTTP 200 can outlive a visibility change. Request a fresh
    # representation for each observation, including repeated checks of a key.
    url += "&ts=" + secrets.token_hex(12)
    req = Request(url, headers={"Accept": "application/json",
                                "Cache-Control": "no-cache, no-store",
                                "User-Agent": "szl-registry-visibility/1"})
    try:
        with opener.open(req, timeout=10) as response:
            if response.status != 200 or response.geturl() != url:
                return "unexpected_response"
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                return "oversize"
            data = json.loads(raw)
    except HTTPError as exc:
        return f"http_{exc.code}"
    except (URLError, OSError, ValueError, RecursionError):
        return "unavailable"
    if not isinstance(data, dict) or data.get("id") != ident or data.get("private") is not False:
        return "identity_or_visibility_mismatch"
    return "confirmed"


def verify(base, head, opener):
    counts = Counter()
    for key in sorted(additions(base, head)):
        result = check_one(key, opener)
        counts[result] += 1
        if result in ("http_429", "unavailable"):
            break
    return dict(counts)


def load(ref):
    contents = subprocess.check_output(["git", "show", f"{ref}:asset_map.json"],
                                       stderr=subprocess.DEVNULL)
    return json.loads(contents)["assets"]


def main():
    if len(sys.argv) != 2 or not re.fullmatch("[a-f0-9]{40}", sys.argv[1]):
        return 2
    try:
        base, head = load(sys.argv[1]), load("HEAD")
        total = len(additions(base, head))
        counts = verify(base, head, build_opener(NoRedirect()))
    except (KeyError, TypeError, ValueError, subprocess.CalledProcessError):
        print("Invalid or missing visibility inputs.")
        return 2
    print(json.dumps({"new_public_claims": total, "anonymous_checks": counts}, sort_keys=True))
    return int(counts.get("confirmed", 0) != total)


if __name__ == "__main__":
    raise SystemExit(main())

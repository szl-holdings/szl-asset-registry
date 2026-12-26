"""Signed registry checkpoints and chain-extension proofs for the receipt hash chain.

A checkpoint is the canonical JSON of {"seq", "head_hash", "timestamp"} signed
with Ed25519 over the DSSE Pre-Authentication Encoding

    PAE(type, body) = "DSSEv1" SP LEN(type) SP type SP LEN(body) SP body

where LEN is the ASCII-decimal *byte* length (DSSE protocol; not the
struct-packed little-endian variant). payloadType is
``application/vnd.szl.registry-checkpoint+json``.

Entry hashes are unchanged: this module only reads the chain.

A linear hash chain has no Merkle consistency proof. The sound proof that a
trusted checkpoint C_s extends to a later checkpoint C_t is the entries
s+1..t themselves: starting from the trusted head H_s, every seq must be
consecutive, every prev_hash must link, every entry_hash must recompute, and
the last hash must equal head_hash_t. A holder of C_t rejects a presented
checkpoint with a lower seq (TRUNCATED) and one with the same seq but a
different head (CONFLICT).

What a verified checkpoint does NOT prove: freshness, completeness, the
absence of forks that were never shown to this verifier, or registration with
a transparency service (a SCITT Receipt exists only after registration).

Ed25519 verification is a pure-Python RFC 8032 implementation so the registry
needs no new dependency. It is not constant time and is used for verification
only; signing belongs in an offline tool that holds the private key, and no
private key is handled here.
"""
from __future__ import annotations

import base64
import datetime
import binascii
import hashlib
import json
import re

from registry_db import receipts

CHECKPOINT_PAYLOAD_TYPE = "application/vnd.szl.registry-checkpoint+json"
SIG_INPUT = "dsse-pae-v1"
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
_BODY_KEYS = {"seq", "head_hash", "timestamp"}
_ENVELOPE_KEYS = {"payloadType", "payload", "signatures", "sigInput"}


class CheckpointError(ValueError):
    """Fail-closed rejection with a fixed reason code."""


def _reject(reason: str):
    raise CheckpointError(reason)


# --------------------------------------------------------------------------- #
# DSSE PAE (ASCII decimal lengths)                                             #
# --------------------------------------------------------------------------- #
def pae(payload_type: str, body: bytes) -> bytes:
    t = payload_type.encode("utf-8")
    return b"DSSEv1 %d %s %d %s" % (len(t), t, len(body), body)


def canonical_checkpoint(seq: int, head_hash: str, timestamp: str) -> bytes:
    if type(seq) is not int or seq < 0:
        _reject("CHECKPOINT_SEQ_INVALID")
    if type(head_hash) is not str or not _HEX64.fullmatch(head_hash):
        _reject("CHECKPOINT_HEAD_INVALID")
    if seq == 0 and head_hash != receipts.GENESIS:
        _reject("CHECKPOINT_GENESIS_HEAD_MISMATCH")
    if type(timestamp) is not str or not _TIMESTAMP.fullmatch(timestamp):
        _reject("CHECKPOINT_TIMESTAMP_INVALID")
    try:
        datetime.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        _reject("CHECKPOINT_TIMESTAMP_INVALID")
    body = {"seq": seq, "head_hash": head_hash, "timestamp": timestamp}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def signing_input(seq: int, head_hash: str, timestamp: str) -> bytes:
    """Bytes an offline Ed25519 signer signs for this checkpoint."""
    return pae(CHECKPOINT_PAYLOAD_TYPE, canonical_checkpoint(seq, head_hash, timestamp))


def build_envelope(seq: int, head_hash: str, timestamp: str, signature: bytes, keyid: str | None = None) -> dict:
    """Assemble a DSSE envelope from a signature produced offline."""
    if type(signature) is not bytes or len(signature) != 64:
        _reject("SIGNATURE_LENGTH_INVALID")
    entry = {"sig": base64.b64encode(signature).decode("ascii")}
    if keyid is not None:
        if type(keyid) is not str or not keyid:
            _reject("KEYID_INVALID")
        entry["keyid"] = keyid
    return {
        "payloadType": CHECKPOINT_PAYLOAD_TYPE,
        "payload": base64.b64encode(canonical_checkpoint(seq, head_hash, timestamp)).decode("ascii"),
        "signatures": [entry],
        "sigInput": SIG_INPUT,
    }


# --------------------------------------------------------------------------- #
# Ed25519 verify (RFC 8032), pure Python                                       #
# --------------------------------------------------------------------------- #
_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _recover_x(y: int, sign: int):
    if y >= _P:
        return None
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if xx == 0:
        return None if sign else 0
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = x * _SQRT_M1 % _P
    if (x * x - xx) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


def _decode_point(data: bytes):
    y = int.from_bytes(data, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % _P)


_GY = 4 * pow(5, _P - 2, _P) % _P
_GX = _recover_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)
_IDENTITY = (0, 1, 1, 0)


def _add(p1, p2):
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = (y1 - x1) * (y2 - x2) % _P
    b = (y1 + x1) * (y2 + x2) % _P
    c = 2 * t1 * t2 * _D % _P
    d = 2 * z1 * z2 % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _mul(s: int, p):
    q = _IDENTITY
    while s > 0:
        if s & 1:
            q = _add(q, p)
        p = _add(p, p)
        s >>= 1
    return q


def _equal(p1, p2) -> bool:
    x1, y1, z1, _ = p1
    x2, y2, z2, _ = p2
    return (x1 * z2 - x2 * z1) % _P == 0 and (y1 * z2 - y2 * z1) % _P == 0


def _is_small_order(p) -> bool:
    return _equal(_mul(8, p), _IDENTITY)


def ed25519_verify(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """RFC 8032 verification; rejects non-canonical encodings and small-order keys/R."""
    if type(public_key) is not bytes or len(public_key) != 32:
        return False
    if type(signature) is not bytes or len(signature) != 64:
        return False
    a = _decode_point(public_key)
    if a is None or _is_small_order(a):
        return False
    r_bytes, s_bytes = signature[:32], signature[32:]
    s = int.from_bytes(s_bytes, "little")
    if s >= _L:
        return False
    r = _decode_point(r_bytes)
    if r is None or _is_small_order(r):
        return False
    k = int.from_bytes(hashlib.sha512(r_bytes + public_key + message).digest(), "little") % _L
    return _equal(_mul(s, _G), _add(r, _mul(k, a)))


# --------------------------------------------------------------------------- #
# Checkpoint verification                                                      #
# --------------------------------------------------------------------------- #
def _b64(value, reason: str) -> bytes:
    if type(value) is not str:
        _reject(reason)
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        _reject(reason)
    if base64.b64encode(raw).decode("ascii") != value:
        _reject(reason)  # non-canonical base64
    return raw


def _no_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            _reject("CHECKPOINT_DUPLICATE_KEY")
        out[k] = v
    return out


def verify_checkpoint(envelope, trusted_keys: dict) -> dict:
    """Verify a DSSE checkpoint envelope against trusted Ed25519 public keys.

    ``trusted_keys`` maps keyid -> 32-byte public key. If the envelope carries
    no keyid, it is accepted only when exactly one trusted key exists.
    Returns {"seq", "head_hash", "timestamp", "keyid"}. Any defect raises
    CheckpointError. There is no fallback to any other signing input.
    """
    if type(trusted_keys) is not dict or not trusted_keys:
        _reject("NO_TRUSTED_CHECKPOINT_KEY")
    for kid, pk in trusted_keys.items():
        if type(kid) is not str or type(pk) is not bytes or len(pk) != 32:
            _reject("TRUSTED_KEY_INVALID")
    if type(envelope) is not dict or not set(envelope) <= _ENVELOPE_KEYS or not {"payloadType", "payload", "signatures"} <= set(envelope):
        _reject("ENVELOPE_FIELDS_INVALID")
    if envelope.get("sigInput", SIG_INPUT) != SIG_INPUT:
        _reject("SIG_INPUT_UNSUPPORTED")
    if envelope["payloadType"] != CHECKPOINT_PAYLOAD_TYPE:
        _reject("PAYLOAD_TYPE_MISMATCH")
    body = _b64(envelope["payload"], "PAYLOAD_BASE64_INVALID")
    sigs = envelope["signatures"]
    if type(sigs) is not list or len(sigs) != 1 or type(sigs[0]) is not dict:
        _reject("SIGNATURES_INVALID")
    sig_entry = sigs[0]
    if not {"sig"} <= set(sig_entry) or not set(sig_entry) <= {"sig", "keyid"}:
        _reject("SIGNATURES_INVALID")
    signature = _b64(sig_entry["sig"], "SIGNATURE_BASE64_INVALID")
    if len(signature) != 64:
        _reject("SIGNATURE_LENGTH_INVALID")
    if "keyid" in sig_entry:
        kid = sig_entry["keyid"]
        if type(kid) is not str or kid not in trusted_keys:
            _reject("KEYID_UNTRUSTED")
    elif len(trusted_keys) == 1:
        kid = next(iter(trusted_keys))
    else:
        _reject("KEYID_REQUIRED")
    try:
        parsed = json.loads(body.decode("ascii"), object_pairs_hook=_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError):
        _reject("CHECKPOINT_BODY_INVALID")
    if type(parsed) is not dict or set(parsed) != _BODY_KEYS:
        _reject("CHECKPOINT_FIELDS_INVALID")
    canon = canonical_checkpoint(parsed["seq"], parsed["head_hash"], parsed["timestamp"])
    if canon != body:
        _reject("CHECKPOINT_NOT_CANONICAL")
    if not ed25519_verify(trusted_keys[kid], pae(envelope["payloadType"], body), signature):
        _reject("SIGNATURE_INVALID")
    return {"seq": parsed["seq"], "head_hash": parsed["head_hash"], "timestamp": parsed["timestamp"], "keyid": kid}


def checkpoint_from_chain(conn, timestamp: str) -> dict:
    """Unsigned checkpoint body for the current verified chain head."""
    v = receipts.verify_chain(conn)
    if not v["ok"]:
        _reject("CHAIN_INVALID")
    body = canonical_checkpoint(v["count"], v["head"], timestamp)
    return {"body": json.loads(body), "signing_input_sha256": hashlib.sha256(pae(CHECKPOINT_PAYLOAD_TYPE, body)).hexdigest()}


# --------------------------------------------------------------------------- #
# Chain-extension proofs                                                       #
# --------------------------------------------------------------------------- #
_ENTRY_KEYS = ("seq", "receipt_id", "prev_hash", "actor", "actor_kind", "action", "target", "reason", "payload", "at")


def compare_checkpoints(trusted: dict, presented: dict) -> str:
    """Classify a presented (already signature-verified) checkpoint against a trusted one."""
    if presented["seq"] < trusted["seq"]:
        return "TRUNCATED"
    if presented["seq"] == trusted["seq"]:
        return "SAME" if presented["head_hash"] == trusted["head_hash"] else "CONFLICT"
    return "EXTENSION_PROOF_REQUIRED"


def read_entries(conn, start_seq: int, end_seq: int) -> list[dict]:
    rows = conn.execute(
        "SELECT seq, receipt_id, prev_hash, entry_hash, actor, actor_kind, action, target, reason, payload_json, at "
        "FROM receipts WHERE seq > ? AND seq <= ? ORDER BY seq", (start_seq, end_seq)).fetchall()
    return [
        {"seq": s, "receipt_id": rid, "prev_hash": ph, "entry_hash": eh, "actor": a, "actor_kind": ak,
         "action": act, "target": tg, "reason": rs, "payload": json.loads(pj), "at": at}
        for s, rid, ph, eh, a, ak, act, tg, rs, pj, at in rows
    ]


def verify_extension(trusted_envelope, candidate_envelope, entries, trusted_keys: dict) -> dict:
    """Verify that candidate checkpoint extends the trusted checkpoint via entries.

    Both envelopes are signature-verified first. Returns {"state": ...}; raises
    CheckpointError for TRUNCATED, CONFLICT or any broken link.
    """
    trusted = verify_checkpoint(trusted_envelope, trusted_keys)
    candidate = verify_checkpoint(candidate_envelope, trusted_keys)
    relation = compare_checkpoints(trusted, candidate)
    if relation in ("TRUNCATED", "CONFLICT"):
        _reject(relation)
    if type(entries) is not list:
        _reject("PROOF_INVALID")
    if relation == "SAME":
        if entries:
            _reject("PROOF_UNEXPECTED_ENTRIES")
        return {"state": "SAME", "from_seq": trusted["seq"], "to_seq": candidate["seq"]}
    if len(entries) != candidate["seq"] - trusted["seq"]:
        _reject("PROOF_LENGTH_MISMATCH")
    prev = trusted["head_hash"]
    for i, e in enumerate(entries):
        if type(e) is not dict or not set(_ENTRY_KEYS) | {"entry_hash"} <= set(e):
            _reject("PROOF_ENTRY_FIELDS_INVALID")
        expected_seq = trusted["seq"] + i + 1
        if type(e["seq"]) is not int or e["seq"] != expected_seq:
            _reject("PROOF_SEQ_GAP")
        if e["prev_hash"] != prev:
            _reject("PROOF_PREV_HASH_MISMATCH")
        try:
            h = receipts.entry_hash({k: e[k] for k in _ENTRY_KEYS})
        except (KeyError, TypeError, ValueError):
            _reject("PROOF_ENTRY_INVALID")
        if h != e["entry_hash"]:
            _reject("PROOF_ENTRY_HASH_MISMATCH")
        prev = h
    if prev != candidate["head_hash"]:
        _reject("PROOF_FINAL_HEAD_MISMATCH")
    return {"state": "EXTENDED", "from_seq": trusted["seq"], "to_seq": candidate["seq"], "entries_checked": len(entries)}

"""Signed registry checkpoints: DSSE PAE Ed25519 verification and chain-extension proofs."""
import base64
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from registry_db import checkpoints as cp, migrate, receipts  # noqa: E402

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:  # pragma: no cover - signing oracle only; verification is pure Python
    Ed25519PrivateKey = None

TS = "2026-12-26T21:00:00Z"


def fresh():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "r.db")
    migrate.apply(db)
    return tmp, db


class Ed25519VectorTest(unittest.TestCase):
    def test_rfc8032_test1_empty_message(self):
        pk = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        sig = bytes.fromhex(
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
            "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
        self.assertTrue(cp.ed25519_verify(pk, b"", sig))
        self.assertFalse(cp.ed25519_verify(pk, b"x", sig))
        self.assertFalse(cp.ed25519_verify(pk, b"", sig[:-1] + b"\x0c"))

    def test_rfc8032_test2_one_byte(self):
        pk = bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
        sig = bytes.fromhex(
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
            "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")
        self.assertTrue(cp.ed25519_verify(pk, b"\x72", sig))

    def test_small_order_key_rejected(self):
        identity = b"\x01" + b"\x00" * 31
        self.assertFalse(cp.ed25519_verify(identity, b"m", b"\x00" * 64))

    def test_scalar_above_group_order_rejected(self):
        pk = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        sig = bytes.fromhex(
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
            "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
        s = int.from_bytes(sig[32:], "little") + cp._L
        self.assertFalse(cp.ed25519_verify(pk, b"", sig[:32] + s.to_bytes(32, "little")))


class PaeTest(unittest.TestCase):
    def test_pae_uses_ascii_decimal_lengths(self):
        self.assertEqual(len(cp.CHECKPOINT_PAYLOAD_TYPE.encode()), 44)
        self.assertEqual(
            cp.pae(cp.CHECKPOINT_PAYLOAD_TYPE, b"{}"),
            b"DSSEv1 44 application/vnd.szl.registry-checkpoint+json 2 {}",
        )

    def test_impossible_or_non_ascii_timestamps_rejected(self):
        for bad in ("2026-99-99T99:99:99Z", "2026-02-30T00:00:00Z", "٢٠٢٦-12-26T21:00:00Z"):
            with self.assertRaisesRegex(cp.CheckpointError, "CHECKPOINT_TIMESTAMP_INVALID"):
                cp.canonical_checkpoint(0, receipts.GENESIS, bad)

    def test_canonical_genesis_body(self):
        self.assertEqual(
            cp.canonical_checkpoint(0, receipts.GENESIS, TS),
            b'{"head_hash":"' + b"0" * 64 + b'","seq":0,"timestamp":"2026-12-26T21:00:00Z"}',
        )


@unittest.skipIf(Ed25519PrivateKey is None, "cryptography needed only to produce test signatures")
class CheckpointTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.db = fresh()
        self.c = sqlite3.connect(self.db, isolation_level=None)
        self.sk = Ed25519PrivateKey.generate()
        self.keys = {"registry-test": self.sk.public_key().public_bytes_raw()}
        self.cp0 = self.sign_head()
        for i in range(4):
            receipts.append(self.c, actor="agent:x", actor_kind="agent", action="proposal.create",
                            target=f"t{i}", reason=f"why {i}", payload={"i": i}, at=f"2026-12-26T21:00:0{i}Z")
        self.cp2 = self.sign_at(2)
        self.cp4 = self.sign_head()

    def tearDown(self):
        self.c.close()
        shutil.rmtree(self.tmp)

    def sign_head(self, sk=None, keyid="registry-test"):
        body = cp.checkpoint_from_chain(self.c, TS)["body"]
        return self.sign(body["seq"], body["head_hash"], body["timestamp"], sk, keyid)

    def sign_at(self, seq):
        h = self.c.execute("SELECT entry_hash FROM receipts WHERE seq=?", (seq,)).fetchone()[0]
        return self.sign(seq, h, TS)

    def sign(self, seq, head, ts, sk=None, keyid="registry-test"):
        sk = sk or self.sk
        return cp.build_envelope(seq, head, ts, sk.sign(cp.signing_input(seq, head, ts)), keyid)

    def test_valid_checkpoint_verifies(self):
        v = cp.verify_checkpoint(self.cp4, self.keys)
        self.assertEqual(v["seq"], 4)
        self.assertEqual(v["head_hash"], receipts.verify_chain(self.c)["head"])

    def test_entry_hashes_unchanged_by_checkpointing(self):
        before = self.c.execute("SELECT seq, entry_hash FROM receipts ORDER BY seq").fetchall()
        cp.checkpoint_from_chain(self.c, TS)
        self.assertEqual(before, self.c.execute("SELECT seq, entry_hash FROM receipts ORDER BY seq").fetchall())

    def test_tampered_payload_rejected(self):
        env = dict(self.cp4)
        body = json.loads(base64.b64decode(env["payload"]))
        body["head_hash"] = "a" * 64
        env["payload"] = base64.b64encode(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).decode()
        with self.assertRaisesRegex(cp.CheckpointError, "SIGNATURE_INVALID"):
            cp.verify_checkpoint(env, self.keys)

    def test_altered_payload_type_rejected(self):
        env = dict(self.cp4, payloadType="application/vnd.szl.khipu+json")
        with self.assertRaisesRegex(cp.CheckpointError, "PAYLOAD_TYPE_MISMATCH"):
            cp.verify_checkpoint(env, self.keys)

    def test_signature_over_raw_body_is_not_accepted(self):
        body = cp.canonical_checkpoint(0, receipts.GENESIS, TS)
        env = cp.build_envelope(0, receipts.GENESIS, TS, self.sk.sign(body))
        with self.assertRaisesRegex(cp.CheckpointError, "SIGNATURE_INVALID"):
            cp.verify_checkpoint(env, self.keys)

    def test_unknown_sig_input_rejected(self):
        env = dict(self.cp4, sigInput="raw-body")
        with self.assertRaisesRegex(cp.CheckpointError, "SIG_INPUT_UNSUPPORTED"):
            cp.verify_checkpoint(env, self.keys)

    def test_wrong_key_rejected(self):
        other = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
        with self.assertRaisesRegex(cp.CheckpointError, "SIGNATURE_INVALID"):
            cp.verify_checkpoint(self.cp4, {"registry-test": other})

    def test_untrusted_or_missing_keyid(self):
        env = dict(self.cp4, signatures=[dict(self.cp4["signatures"][0], keyid="someone-else")])
        with self.assertRaisesRegex(cp.CheckpointError, "KEYID_UNTRUSTED"):
            cp.verify_checkpoint(env, self.keys)
        nokid = dict(self.cp4, signatures=[{"sig": self.cp4["signatures"][0]["sig"]}])
        self.assertEqual(cp.verify_checkpoint(nokid, self.keys)["seq"], 4)
        with self.assertRaisesRegex(cp.CheckpointError, "KEYID_REQUIRED"):
            cp.verify_checkpoint(nokid, dict(self.keys, second=self.keys["registry-test"]))
        with self.assertRaisesRegex(cp.CheckpointError, "NO_TRUSTED_CHECKPOINT_KEY"):
            cp.verify_checkpoint(self.cp4, {})

    def test_noncanonical_body_rejected_even_if_signed(self):
        body = b'{"seq":0,"head_hash":"' + b"0" * 64 + b'","timestamp":"' + TS.encode() + b'"}'
        sig = self.sk.sign(cp.pae(cp.CHECKPOINT_PAYLOAD_TYPE, body))
        env = {"payloadType": cp.CHECKPOINT_PAYLOAD_TYPE, "payload": base64.b64encode(body).decode(),
               "signatures": [{"sig": base64.b64encode(sig).decode()}]}
        with self.assertRaisesRegex(cp.CheckpointError, "CHECKPOINT_NOT_CANONICAL"):
            cp.verify_checkpoint(env, self.keys)

    def test_duplicate_keys_and_extra_fields_rejected(self):
        body = b'{"head_hash":"' + b"0" * 64 + b'","seq":0,"seq":0,"timestamp":"' + TS.encode() + b'"}'
        sig = self.sk.sign(cp.pae(cp.CHECKPOINT_PAYLOAD_TYPE, body))
        env = {"payloadType": cp.CHECKPOINT_PAYLOAD_TYPE, "payload": base64.b64encode(body).decode(),
               "signatures": [{"sig": base64.b64encode(sig).decode()}]}
        with self.assertRaisesRegex(cp.CheckpointError, "CHECKPOINT_DUPLICATE_KEY"):
            cp.verify_checkpoint(env, self.keys)
        with self.assertRaisesRegex(cp.CheckpointError, "ENVELOPE_FIELDS_INVALID"):
            cp.verify_checkpoint(dict(self.cp4, extra=1), self.keys)
        with self.assertRaises(cp.CheckpointError):
            cp.canonical_checkpoint(True, receipts.GENESIS, TS)
        with self.assertRaises(cp.CheckpointError):
            cp.canonical_checkpoint(0, "a" * 64, TS)

    def test_extension_from_genesis_and_between_checkpoints(self):
        r = cp.verify_extension(self.cp0, self.cp4, cp.read_entries(self.c, 0, 4), self.keys)
        self.assertEqual(r, {"state": "EXTENDED", "from_seq": 0, "to_seq": 4, "entries_checked": 4})
        r = cp.verify_extension(self.cp2, self.cp4, cp.read_entries(self.c, 2, 4), self.keys)
        self.assertEqual(r["entries_checked"], 2)
        self.assertEqual(cp.verify_extension(self.cp4, self.cp4, [], self.keys)["state"], "SAME")

    def test_truncation_and_conflict(self):
        with self.assertRaisesRegex(cp.CheckpointError, "TRUNCATED"):
            cp.verify_extension(self.cp4, self.cp2, [], self.keys)
        fork_head = "b" * 64
        conflict = self.sign(4, fork_head, TS)
        with self.assertRaisesRegex(cp.CheckpointError, "CONFLICT"):
            cp.verify_extension(self.cp4, conflict, [], self.keys)
        self.assertEqual(cp.compare_checkpoints({"seq": 4, "head_hash": "a"}, {"seq": 3, "head_hash": "a"}), "TRUNCATED")

    def test_broken_proofs_rejected(self):
        entries = cp.read_entries(self.c, 0, 4)
        with self.assertRaisesRegex(cp.CheckpointError, "PROOF_LENGTH_MISMATCH"):
            cp.verify_extension(self.cp0, self.cp4, entries[:-1], self.keys)
        altered = [dict(e) for e in entries]
        altered[1]["reason"] = "rewritten"
        with self.assertRaisesRegex(cp.CheckpointError, "PROOF_ENTRY_HASH_MISMATCH"):
            cp.verify_extension(self.cp0, self.cp4, altered, self.keys)
        reordered = [entries[1], entries[0], entries[2], entries[3]]
        with self.assertRaisesRegex(cp.CheckpointError, "PROOF_SEQ_GAP"):
            cp.verify_extension(self.cp0, self.cp4, reordered, self.keys)
        relinked = [dict(e) for e in entries]
        relinked[2]["prev_hash"] = "c" * 64
        relinked[2]["entry_hash"] = receipts.entry_hash({k: relinked[2][k] for k in cp._ENTRY_KEYS})
        with self.assertRaisesRegex(cp.CheckpointError, "PROOF_PREV_HASH_MISMATCH"):
            cp.verify_extension(self.cp0, self.cp4, relinked, self.keys)
        # Rewritten suffix with a consistent re-chain ends at a different head than the signed checkpoint.
        rewritten = [dict(e) for e in entries]
        rewritten[3]["payload"] = {"i": 99}
        rewritten[3]["entry_hash"] = receipts.entry_hash({k: rewritten[3][k] for k in cp._ENTRY_KEYS})
        with self.assertRaisesRegex(cp.CheckpointError, "PROOF_FINAL_HEAD_MISMATCH|PROOF_ENTRY_HASH_MISMATCH"):
            cp.verify_extension(self.cp0, self.cp4, rewritten, self.keys)
        with self.assertRaisesRegex(cp.CheckpointError, "PROOF_UNEXPECTED_ENTRIES"):
            cp.verify_extension(self.cp4, self.cp4, entries[:1], self.keys)

    def test_unsigned_candidate_cannot_extend(self):
        env = dict(self.cp4, signatures=[{"sig": base64.b64encode(b"\x00" * 64).decode()}])
        with self.assertRaisesRegex(cp.CheckpointError, "SIGNATURE_INVALID"):
            cp.verify_extension(self.cp0, env, cp.read_entries(self.c, 0, 4), self.keys)



class FixedVectorTest(unittest.TestCase):
    """Pre-computed signatures from a published test seed (bytes 0..31), so envelope
    verification is exercised even where `cryptography` is not installed."""

    PUB = bytes.fromhex("03a107bff3ce10be1d70dd18e74bc09967e4d6309ba50d5f1ddc8664125531b8")
    SIG_GENESIS = bytes.fromhex(
        "338ffd284d84d84129b7e66a66e07186c914152e2f4b55040651f9bff1f7d548"
        "479c8f8bd9cc7840d8a457dc321922d69db5914851dd4387df3694916c116d0d")
    RAW_BODY_SIG_GENESIS = bytes.fromhex(
        "d86a5ee42af5fcf6169f365ce7d6f9fa91851c9ea304684563b4c2f1323d0e2f"
        "4a622201520238602e57f8eaecbbdeebf2dd4c1fbcb0e71969709644482acb04")

    def test_fixed_pae_signature_verifies(self):
        env = cp.build_envelope(0, receipts.GENESIS, TS, self.SIG_GENESIS, "fixture")
        self.assertEqual(cp.verify_checkpoint(env, {"fixture": self.PUB})["seq"], 0)

    def test_fixed_raw_body_signature_rejected(self):
        env = cp.build_envelope(0, receipts.GENESIS, TS, self.RAW_BODY_SIG_GENESIS, "fixture")
        with self.assertRaisesRegex(cp.CheckpointError, "SIGNATURE_INVALID"):
            cp.verify_checkpoint(env, {"fixture": self.PUB})

    def test_fixed_signature_wrong_key_rejected(self):
        env = cp.build_envelope(0, receipts.GENESIS, TS, self.SIG_GENESIS, "fixture")
        other = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        with self.assertRaisesRegex(cp.CheckpointError, "SIGNATURE_INVALID"):
            cp.verify_checkpoint(env, {"fixture": other})


if __name__ == "__main__":
    unittest.main()

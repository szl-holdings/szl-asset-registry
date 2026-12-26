-- 0005_release_admission: additive, offline release-record and rollback replay storage.
-- Existing registry/receipt tables are unchanged.  Signed public records and
-- append-only decisions are stored here; private records remain outside this DB.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS release_manifests (
  release_id       TEXT PRIMARY KEY,
  manifest_sha256  TEXT NOT NULL CHECK (length(manifest_sha256) = 64),
  signed_record_json TEXT NOT NULL CHECK (json_valid(signed_record_json)),
  manifest_json    TEXT NOT NULL CHECK (json_valid(manifest_json)),
  created_at       TEXT NOT NULL,
  UNIQUE (release_id, manifest_sha256)
);

CREATE TRIGGER IF NOT EXISTS release_manifests_no_update
BEFORE UPDATE ON release_manifests
BEGIN SELECT RAISE(ABORT, 'release manifests are append-only'); END;
CREATE TRIGGER IF NOT EXISTS release_manifests_no_delete
BEFORE DELETE ON release_manifests
BEGIN SELECT RAISE(ABORT, 'release manifests are append-only'); END;

CREATE TABLE IF NOT EXISTS release_decisions (
  decision_sha256       TEXT PRIMARY KEY,
  release_id            TEXT NOT NULL REFERENCES release_manifests (release_id),
  previous_decision_sha256 TEXT,
  decision_json         TEXT NOT NULL CHECK (json_valid(decision_json)),
  status                TEXT NOT NULL,
  admitted              INTEGER NOT NULL CHECK (admitted IN (0, 1)),
  qualified             INTEGER NOT NULL CHECK (qualified IN (0, 1)),
  created_at            TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS release_decisions_release
  ON release_decisions (release_id, created_at);

CREATE TRIGGER IF NOT EXISTS release_decisions_no_update
BEFORE UPDATE ON release_decisions
BEGIN SELECT RAISE(ABORT, 'release decisions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS release_decisions_no_delete
BEFORE DELETE ON release_decisions
BEGIN SELECT RAISE(ABORT, 'release decisions are append-only'); END;

CREATE TABLE IF NOT EXISTS release_rollbacks (
  rollback_id          TEXT PRIMARY KEY,
  release_id           TEXT NOT NULL REFERENCES release_manifests (release_id),
  target_release_id    TEXT NOT NULL,
  target_manifest_sha256 TEXT NOT NULL,
  replay_json          TEXT NOT NULL CHECK (json_valid(replay_json)),
  created_at           TEXT NOT NULL,
  FOREIGN KEY (target_release_id, target_manifest_sha256)
    REFERENCES release_manifests (release_id, manifest_sha256)
);

CREATE INDEX IF NOT EXISTS release_rollbacks_target
  ON release_rollbacks (target_release_id, target_manifest_sha256);

CREATE TRIGGER IF NOT EXISTS release_rollbacks_no_update
BEFORE UPDATE ON release_rollbacks
BEGIN SELECT RAISE(ABORT, 'rollback observations are append-only'); END;
CREATE TRIGGER IF NOT EXISTS release_rollbacks_no_delete
BEFORE DELETE ON release_rollbacks
BEGIN SELECT RAISE(ABORT, 'rollback observations are append-only'); END;

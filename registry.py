"""Run registry (SRS FR-09, NFR-04): one committed outcome per approved job scope.

SQLite, standard library only. The registry stores public status and operational
metadata only (run id, scope hash, state, safe error code, timestamps, timings).
Business results live in recipient-scoped files, never here.

States: DRAFT -> APPROVED -> RUNNING -> COMPLETED, or RUNNING -> FAILED -> RUNNING (retry).

Rules:
- A job scope is the manifest without its run_id label. The same scope under a new
  label is refused (RELABELED_SCOPE); a known label with changed settings is
  refused (MODIFIED_SCOPE). Approving the same manifest again is a no-op.
- Only one execution at a time per run: a second start while RUNNING is refused
  (RUN_IN_PROGRESS) until the lease expires (a crashed run can then be retried).
- A COMPLETED run is never computed again; callers get the committed result.
"""
import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager

STATES = ("DRAFT", "APPROVED", "RUNNING", "COMPLETED", "FAILED")
LEASE_SECONDS = 600

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id      TEXT PRIMARY KEY,
    scope_hash  TEXT NOT NULL UNIQUE,
    state       TEXT NOT NULL,
    error_code  TEXT,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL,
    lease_until REAL,
    attempts    INTEGER NOT NULL DEFAULT 0,
    timings     TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id  TEXT NOT NULL,
    at      REAL NOT NULL,
    role    TEXT NOT NULL,
    event   TEXT NOT NULL,
    state   TEXT
);
"""


class RegistryError(Exception):
    """A refused request. `code` is safe to show to any role."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def scope_hash(manifest):
    scope = {k: v for k, v in manifest.items() if k != "run_id"}
    return hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Registry:
    def __init__(self, path, clock=time.time):
        self.path = str(path)
        self.clock = clock
        conn = sqlite3.connect(self.path)
        try:
            conn.executescript(SCHEMA)
        finally:
            conn.close()

    @contextmanager
    def _tx(self):
        """Serialized write transaction (BEGIN IMMEDIATE takes the database write lock)."""
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _event(self, db, run_id, role, event, state):
        db.execute("INSERT INTO events (run_id, at, role, event, state) VALUES (?, ?, ?, ?, ?)",
                   (run_id, self.clock(), role, event, state))

    def _set(self, db, run_id, state, **fields):
        cols = ", ".join("%s = ?" % k for k in fields)
        db.execute("UPDATE runs SET state = ?, updated_at = ?%s WHERE run_id = ?" % (", " + cols if cols else ""),
                   (state, self.clock(), *fields.values(), run_id))

    def approve(self, manifest, role="coordinator"):
        """Register and approve a frozen manifest. Returns its run_id."""
        run_id, digest, now = manifest["run_id"], scope_hash(manifest), self.clock()
        with self._tx() as db:
            row = db.execute("SELECT scope_hash FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row:
                if row["scope_hash"] != digest:
                    self._event(db, run_id, role, "MODIFIED_SCOPE_REFUSED", None)
                    raise RegistryError("MODIFIED_SCOPE")
                return run_id
            other = db.execute("SELECT run_id FROM runs WHERE scope_hash = ?", (digest,)).fetchone()
            if other:
                self._event(db, other["run_id"], role, "RELABEL_REFUSED", None)
                raise RegistryError("RELABELED_SCOPE")
            db.execute("INSERT INTO runs (run_id, scope_hash, state, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                       (run_id, digest, "DRAFT", now, now))
            self._event(db, run_id, role, "CREATED", "DRAFT")
            self._set(db, run_id, "APPROVED")
            self._event(db, run_id, role, "APPROVED", "APPROVED")
        return run_id

    def begin(self, run_id, role="coordinator"):
        """Claim the run for execution. Returns "START", or "COMPLETED" if already committed."""
        now = self.clock()
        with self._tx() as db:
            row = db.execute("SELECT state, lease_until FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None or row["state"] == "DRAFT":
                raise RegistryError("NOT_APPROVED")
            state = row["state"]
            if state == "COMPLETED":
                self._event(db, run_id, role, "REPEAT_RETURNED_COMMITTED", state)
                return "COMPLETED"
            if state == "RUNNING" and row["lease_until"] > now:
                self._event(db, run_id, role, "CONCURRENT_REFUSED", state)
                raise RegistryError("RUN_IN_PROGRESS")
            event = "STARTED" if state == "APPROVED" else "RETRY_STARTED"
            db.execute("UPDATE runs SET attempts = attempts + 1 WHERE run_id = ?", (run_id,))
            self._set(db, run_id, "RUNNING", lease_until=now + LEASE_SECONDS, error_code=None)
            self._event(db, run_id, role, event, "RUNNING")
            return "START"

    def complete(self, run_id, timings=None, recovered=False):
        with self._tx() as db:
            row = db.execute("SELECT state FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None or row["state"] != "RUNNING":
                raise RegistryError("NOT_RUNNING")
            self._set(db, run_id, "COMPLETED", lease_until=None,
                      timings=json.dumps(timings) if timings is not None else None)
            self._event(db, run_id, "coordinator", "RECOVERED" if recovered else "COMPLETED", "COMPLETED")

    def fail(self, run_id, code):
        with self._tx() as db:
            row = db.execute("SELECT state FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None or row["state"] != "RUNNING":
                raise RegistryError("NOT_RUNNING")
            self._set(db, run_id, "FAILED", lease_until=None, error_code=code)
            self._event(db, run_id, "coordinator", "FAILED:" + code, "FAILED")

    def status(self, run_id):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT run_id, state, error_code, created_at, updated_at, attempts, timings "
                               "FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        out = dict(row)
        out["timings"] = json.loads(out["timings"]) if out["timings"] else None
        return out

    def runs(self):
        conn = sqlite3.connect(self.path)
        try:
            ids = [r[0] for r in conn.execute("SELECT run_id FROM runs ORDER BY created_at")]
        finally:
            conn.close()
        return [self.status(i) for i in ids]

    def events(self, run_id):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(
                "SELECT at, role, event, state FROM events WHERE run_id = ? ORDER BY id", (run_id,))]
        finally:
            conn.close()

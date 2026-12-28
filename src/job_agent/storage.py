import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from job_agent.answers import ApprovedAnswer, canonical_question
from job_agent.profile import ApplicantProfile, Personal
from job_agent.review import serialize_review
from job_agent.screening import draft_screening_answer

MIGRATION = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS profiles (
    profile_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    profile_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (profile_id, revision)
);
CREATE TABLE IF NOT EXISTS applications (
    application_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    profile_revision INTEGER NOT NULL,
    application_url TEXT NOT NULL,
    thread_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_error TEXT,
    FOREIGN KEY (profile_id, profile_revision) REFERENCES profiles(profile_id, revision)
);
CREATE TABLE IF NOT EXISTS action_journal (
    action_id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(application_id),
    fact_key TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS user_requests (
    request_id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(application_id),
    question TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS application_status ON applications(profile_id, status);
CREATE INDEX IF NOT EXISTS request_status ON user_requests(application_id, status);
"""

MIGRATION_2 = """
CREATE TABLE IF NOT EXISTS request_answers (
    request_id TEXT PRIMARY KEY REFERENCES user_requests(request_id),
    fact_key TEXT NOT NULL,
    answer_value TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

MIGRATION_3 = """
CREATE TABLE IF NOT EXISTS reviews (
    review_id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL UNIQUE REFERENCES applications(application_id),
    payload_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

MIGRATION_4 = """
CREATE TABLE IF NOT EXISTS application_runs (
    run_id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(application_id),
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_run ON application_runs(application_id) WHERE status='RUNNING';
CREATE TABLE IF NOT EXISTS action_attempts (
    action_id TEXT PRIMARY KEY REFERENCES action_journal(action_id),
    run_id TEXT NOT NULL REFERENCES application_runs(run_id),
    field_label TEXT NOT NULL,
    fact_key TEXT NOT NULL,
    UNIQUE(run_id, field_label, fact_key)
);
"""

MIGRATION_5 = """
CREATE TABLE IF NOT EXISTS approved_answers (
    approval_id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    profile_revision INTEGER NOT NULL,
    question TEXT NOT NULL,
    scope_url TEXT NOT NULL,
    fact_key TEXT NOT NULL,
    answer_value TEXT NOT NULL,
    source_request_id TEXT NOT NULL REFERENCES request_answers(request_id),
    approved_at TEXT NOT NULL,
    expires_at TEXT,
    revoked_at TEXT,
    FOREIGN KEY (profile_id, profile_revision) REFERENCES profiles(profile_id, revision)
);
CREATE TABLE IF NOT EXISTS review_approvals (
    review_id TEXT NOT NULL REFERENCES reviews(review_id),
    approval_id TEXT NOT NULL REFERENCES approved_answers(approval_id),
    PRIMARY KEY (review_id, approval_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS active_answer_scope ON approved_answers(profile_id, profile_revision, question, scope_url, fact_key)
WHERE revoked_at IS NULL;
"""

MIGRATION_6 = """
CREATE TABLE IF NOT EXISTS submission_handoffs (
    handoff_id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL UNIQUE REFERENCES applications(application_id),
    review_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    receipt TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT
);
"""

MIGRATION_7 = """
CREATE TABLE IF NOT EXISTS screening_drafts (
    draft_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL REFERENCES user_requests(request_id),
    profile_revision INTEGER NOT NULL,
    status TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(request_id, payload_hash)
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ApplicationStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("BEGIN IMMEDIATE;\n" + MIGRATION + "\nCOMMIT;")
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (1, ?)", (utc_now(),))
            db.executescript("BEGIN IMMEDIATE;\n" + MIGRATION_2 + "\nCOMMIT;")
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (2, ?)", (utc_now(),))
            db.executescript("BEGIN IMMEDIATE;\n" + MIGRATION_3 + "\nCOMMIT;")
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (3, ?)", (utc_now(),))
            db.executescript("BEGIN IMMEDIATE;\n" + MIGRATION_4 + "\nCOMMIT;")
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (4, ?)", (utc_now(),))
            db.executescript("BEGIN IMMEDIATE;\n" + MIGRATION_5 + "\nCOMMIT;")
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (5, ?)", (utc_now(),))
            db.executescript("BEGIN IMMEDIATE;\n" + MIGRATION_6 + "\nCOMMIT;")
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (6, ?)", (utc_now(),))
            db.executescript("BEGIN IMMEDIATE;\n" + MIGRATION_7 + "\nCOMMIT;")
            db.execute("INSERT OR IGNORE INTO schema_migrations VALUES (7, ?)", (utc_now(),))

    def connect(self):
        return DatabaseConnection(self.path)

    def create(self, profile: ApplicantProfile, url: str) -> str:
        application_id = str(uuid4())
        profile_json = profile.model_dump_json()
        now = utc_now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            stored = db.execute(
                "SELECT profile_json FROM profiles WHERE profile_id=? AND revision=?",
                (profile.profile_id, profile.profile_revision),
            ).fetchone()
            if stored is None:
                db.execute("INSERT INTO profiles VALUES (?, ?, ?, ?)",
                           (profile.profile_id, profile.profile_revision, profile_json, now))
                db.execute("""UPDATE reviews SET state='INVALIDATED' WHERE state='READY' AND application_id IN
                              (SELECT application_id FROM applications WHERE profile_id=? AND profile_revision<?)""",
                           (profile.profile_id, profile.profile_revision))
                db.execute("""UPDATE applications SET status='NEEDS_REVIEW', updated_at=?
                              WHERE profile_id=? AND profile_revision<? AND status='READY_FOR_REVIEW'""",
                           (now, profile.profile_id, profile.profile_revision))
            elif ApplicantProfile.model_validate_json(stored["profile_json"]) != profile:
                raise ValueError("Profile revision already exists with different facts")
            db.execute(
                """INSERT INTO applications VALUES (?, ?, ?, ?, ?, 'CREATED', ?, ?, NULL)""",
                (application_id, profile.profile_id, profile.profile_revision, url, application_id, now, now),
            )
        return application_id

    def begin(self, application_id: str, resume: bool = False, recover: bool = False) -> tuple[ApplicantProfile, str]:
        if resume and recover:
            raise ValueError("Choose either resume or recovery")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT a.status, a.application_url, p.profile_json FROM applications a
                   JOIN profiles p ON a.profile_id=p.profile_id AND a.profile_revision=p.revision
                   WHERE a.application_id=?""", (application_id,),
            ).fetchone()
            if row is None:
                raise ValueError("Unknown application ID")
            expected = "RUNNING" if recover else "WAITING_FOR_INPUT" if resume else "CREATED"
            if row["status"] != expected:
                raise ValueError(f"Cannot start application in {row['status']} status")
            profile = self._profile_with_answers(db, application_id, row["profile_json"])
            if recover:
                db.execute("UPDATE application_runs SET status='INTERRUPTED', finished_at=? WHERE application_id=? AND status='RUNNING'",
                           (utc_now(), application_id))
            db.execute("UPDATE applications SET status='RUNNING', updated_at=? WHERE application_id=?",
                       (utc_now(), application_id))
            db.execute("INSERT INTO application_runs VALUES (?, ?, 'RUNNING', ?, NULL)",
                       (str(uuid4()), application_id, utc_now()))
        return profile, row["application_url"]

    def _profile_with_answers(self, db: sqlite3.Connection, application_id: str, profile_json: str) -> ApplicantProfile:
        profile = ApplicantProfile.model_validate_json(profile_json)
        answers = db.execute("""SELECT a.fact_key, a.answer_value FROM request_answers a
                                JOIN user_requests r ON a.request_id=r.request_id
                                WHERE r.application_id=?""", (application_id,)).fetchall()
        data = profile.model_dump()
        for answer in answers:
            if answer["fact_key"] == "personal.phone" and profile.personal.phone is None:
                data["personal"]["phone"] = answer["answer_value"]
        return ApplicantProfile.model_validate(data)

    def answer(self, application_id: str, request_id: str, value: str) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT r.question, r.status, a.status AS application_status,
                                       p.profile_json, x.answer_value
                                FROM user_requests r JOIN applications a ON r.application_id=a.application_id
                                JOIN profiles p ON a.profile_id=p.profile_id AND a.profile_revision=p.revision
                                LEFT JOIN request_answers x ON x.request_id=r.request_id
                                WHERE r.request_id=? AND r.application_id=?""", (request_id, application_id)).fetchone()
            if row is None:
                raise ValueError("Request does not belong to this application")
            if row["application_status"] == "CANCELLED":
                raise ValueError("Application was cancelled")
            if canonical_question(row["question"]) not in {"phone", "phone number"}:
                raise ValueError("This question requires manual handling")
            profile = ApplicantProfile.model_validate_json(row["profile_json"])
            if profile.personal.phone is not None:
                raise ValueError("This answer would override a pinned profile fact")
            data = profile.personal.model_dump()
            data["phone"] = value
            phone = Personal.model_validate(data).phone
            if row["answer_value"] is not None:
                if row["answer_value"] == phone:
                    return
                raise ValueError("Request already has a different answer")
            if row["status"] != "PENDING" or row["application_status"] != "WAITING_FOR_INPUT":
                raise ValueError("Request is not awaiting input")
            previous = db.execute("""SELECT x.answer_value FROM request_answers x
                                      JOIN user_requests r ON x.request_id=r.request_id
                                      WHERE r.application_id=? AND x.fact_key='personal.phone'""", (application_id,)).fetchone()
            if previous is not None and previous["answer_value"] != phone:
                raise ValueError("A different phone answer is already approved for this application")
            db.execute("INSERT INTO request_answers VALUES (?, 'personal.phone', ?, ?)", (request_id, phone, utc_now()))
            db.execute("UPDATE user_requests SET status='ANSWERED' WHERE request_id=?", (request_id,))

    def screening_draft(self, application_id: str, request_id: str, fact_refs: list[str]) -> dict:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT r.question, r.status, a.status AS application_status, a.profile_revision, p.profile_json
                              FROM user_requests r JOIN applications a ON r.application_id=a.application_id
                              JOIN profiles p ON a.profile_id=p.profile_id AND a.profile_revision=p.revision
                              WHERE r.application_id=? AND r.request_id=?""", (application_id, request_id)).fetchone()
            if row is None or row["status"] != "PENDING" or row["application_status"] != "WAITING_FOR_INPUT":
                raise ValueError("Draft requires a pending request from the waiting application")
            profile = ApplicantProfile.model_validate_json(row["profile_json"])
            draft = draft_screening_answer(profile, row["question"], fact_refs)
            payload = draft.model_dump()
            payload_json, digest = serialize_review(payload)
            existing = db.execute("SELECT draft_id FROM screening_drafts WHERE request_id=? AND payload_hash=?",
                                  (request_id, digest)).fetchone()
            draft_id = existing["draft_id"] if existing else str(uuid4())
            if existing is None:
                db.execute("INSERT INTO screening_drafts VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (draft_id, request_id, row["profile_revision"], draft.status, digest, payload_json, utc_now()))
            return {"draft_id": draft_id, "profile_revision": row["profile_revision"], "payload_hash": digest, **payload}

    def remember(self, application_id: str, request_id: str, days: int | None = None) -> str:
        if days is not None and not 1 <= days <= 3650:
            raise ValueError("Approval expiry must be between 1 and 3650 days")
        now = utc_now()
        expires = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat() if days is not None else None
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT r.question, r.status, a.status AS application_status,
                                       a.profile_id, a.profile_revision, a.application_url, x.fact_key, x.answer_value
                                FROM user_requests r JOIN applications a ON a.application_id=r.application_id
                                JOIN request_answers x ON x.request_id=r.request_id
                                WHERE r.application_id=? AND r.request_id=?""", (application_id, request_id)).fetchone()
            if row is None or row["status"] not in {"ANSWERED", "RESOLVED"} or row["application_status"] == "CANCELLED":
                raise ValueError("An answered request from this application is required")
            newest = db.execute("SELECT MAX(revision) FROM profiles WHERE profile_id=?", (row["profile_id"],)).fetchone()[0]
            if newest != row["profile_revision"]:
                raise ValueError("Approval requires the current profile revision")
            question = canonical_question(row["question"])
            scope = (row["profile_id"], row["profile_revision"], question, row["application_url"], row["fact_key"])
            existing = db.execute("""SELECT approval_id, answer_value, expires_at FROM approved_answers
                                     WHERE profile_id=? AND profile_revision=? AND question=? AND scope_url=? AND fact_key=?
                                     AND revoked_at IS NULL""", scope).fetchone()
            if existing is not None:
                if existing["expires_at"] is not None and existing["expires_at"] <= now:
                    db.execute("UPDATE approved_answers SET revoked_at=? WHERE approval_id=?", (now, existing["approval_id"]))
                elif existing["answer_value"] == row["answer_value"]:
                    return existing["approval_id"]
                else:
                    raise ValueError("A different answer is already approved for this scope; revoke it first")
            approval_id = str(uuid4())
            db.execute("INSERT INTO approved_answers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                       (approval_id, *scope, row["answer_value"], request_id, now, expires))
        return approval_id

    def approved_answers(self, application_id: str) -> tuple[ApprovedAnswer, ...]:
        with self.connect() as db:
            rows = db.execute("""SELECT x.approval_id, x.question, x.fact_key, x.answer_value AS value
                                 FROM approved_answers x JOIN applications a ON x.profile_id=a.profile_id
                                 AND x.profile_revision=a.profile_revision AND x.scope_url=a.application_url
                                 WHERE a.application_id=? AND x.revoked_at IS NULL AND (x.expires_at IS NULL OR x.expires_at>?)
                                 AND NOT EXISTS (SELECT 1 FROM profiles p WHERE p.profile_id=a.profile_id AND p.revision>a.profile_revision)
                                 ORDER BY x.approved_at""", (application_id, utc_now())).fetchall()
            return tuple(ApprovedAnswer.model_validate(dict(row)) for row in rows)

    def list_approvals(self, profile_id: str) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute("""SELECT approval_id, profile_id, profile_revision, question,
                     scope_url, fact_key, source_request_id, approved_at, expires_at, revoked_at FROM approved_answers WHERE profile_id=?
                     ORDER BY approved_at""", (profile_id,))]

    def _invalidate_expired_reviews(self, db: sqlite3.Connection) -> None:
        now = utc_now()
        db.execute("""UPDATE reviews SET state='INVALIDATED' WHERE state='READY' AND review_id IN
                      (SELECT r.review_id FROM review_approvals r JOIN approved_answers a ON r.approval_id=a.approval_id
                       WHERE a.revoked_at IS NOT NULL OR a.expires_at<=?)""", (now,))
        db.execute("""UPDATE applications SET status='NEEDS_REVIEW', updated_at=? WHERE status='READY_FOR_REVIEW'
                      AND application_id IN (SELECT application_id FROM reviews WHERE state='INVALIDATED')""", (now,))

    def revoke_approval(self, approval_id: str) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute("UPDATE approved_answers SET revoked_at=? WHERE approval_id=? AND revoked_at IS NULL",
                                (utc_now(), approval_id))
            if result.rowcount != 1:
                raise ValueError("Active approval not found")
            self._invalidate_expired_reviews(db)

    def record_action(self, application_id: str, fact_key: str, field_label: str = "") -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run = db.execute("SELECT run_id FROM application_runs WHERE application_id=? AND status='RUNNING'", (application_id,)).fetchone()
            if run is None:
                raise ValueError("No active application run")
            existing = db.execute("SELECT action_id FROM action_attempts WHERE run_id=? AND field_label=? AND fact_key=?",
                                  (run["run_id"], field_label, fact_key)).fetchone()
            if existing is not None:
                return
            action_id = str(uuid4())
            db.execute("INSERT INTO action_journal VALUES (?, ?, ?, 'VERIFIED', ?)",
                       (action_id, application_id, fact_key, utc_now()))
            db.execute("INSERT INTO action_attempts VALUES (?, ?, ?, ?)", (action_id, run["run_id"], field_label, fact_key))

    def finish(self, application_id: str, status: str, missing: list[str], review: dict | None = None) -> str:
        if status not in {"READY_FOR_REVIEW", "WAITING_FOR_INPUT"}:
            raise ValueError("Unexpected terminal workflow status")
        if bool(missing) != (status == "WAITING_FOR_INPUT"):
            raise ValueError("Missing-input status is inconsistent with requests")
        if (review is not None) != (status == "READY_FOR_REVIEW"):
            raise ValueError("A verified review artifact is required for review status")
        now = utc_now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if review is not None:
                application = db.execute("SELECT * FROM applications WHERE application_id=?", (application_id,)).fetchone()
                if application is None or (review["profile_id"], review["profile_revision"], review["application_url"]) != (
                    application["profile_id"], application["profile_revision"], application["application_url"]
                ):
                    raise ValueError("Review is not scoped to the pinned application")
                answers = {row["fact_key"] for row in db.execute("""SELECT x.fact_key FROM request_answers x
                          JOIN user_requests r ON x.request_id=r.request_id WHERE r.application_id=?""", (application_id,))}
                fields = []
                memory_ids = set()
                memory_invalid = False
                for field in review["fields"]:
                    source = "application_answer" if field["fact_key"] in answers else "profile"
                    if field.get("approval_id"):
                        memory = db.execute("SELECT * FROM approved_answers WHERE approval_id=?", (field["approval_id"],)).fetchone()
                        if (memory is None or memory["profile_id"] != application["profile_id"]
                                or memory["profile_revision"] != application["profile_revision"] or memory["scope_url"] != application["application_url"]
                                or memory["question"] != canonical_question(field["label"]) or memory["fact_key"] != field["fact_key"]
                                or memory["answer_value"] != field["value"]):
                            raise ValueError("Review answer memory is not scoped to the application")
                        source = "approved_answer_memory"
                        memory_ids.add(field["approval_id"])
                        memory_invalid = memory_invalid or memory["revoked_at"] is not None or (
                            memory["expires_at"] is not None and memory["expires_at"] <= now)
                    fields.append({**field, "source": source})
                review = {**review, "application_id": application_id, "fields": fields}
                payload, digest = serialize_review(review)
                newest = db.execute("SELECT MAX(revision) FROM profiles WHERE profile_id=?",
                                    (application["profile_id"],)).fetchone()[0]
                state = "READY" if newest == application["profile_revision"] and not memory_invalid else "INVALIDATED"
                if state == "INVALIDATED":
                    status = "NEEDS_REVIEW"
                review_id = str(uuid4())
                db.execute("INSERT INTO reviews VALUES (?, ?, ?, ?, ?, ?)",
                           (review_id, application_id, digest, payload, state, now))
                db.executemany("INSERT INTO review_approvals VALUES (?, ?)", [(review_id, approval) for approval in memory_ids])
            result = db.execute(
                "UPDATE applications SET status=?, updated_at=? WHERE application_id=? AND status='RUNNING'",
                (status, now, application_id),
            )
            if result.rowcount != 1:
                raise ValueError("Application is not running")
            db.execute("UPDATE application_runs SET status=?, finished_at=? WHERE application_id=? AND status='RUNNING'",
                       (status, now, application_id))
            active = db.execute("SELECT request_id, question FROM user_requests WHERE application_id=? AND status IN ('PENDING', 'ANSWERED')",
                                (application_id,)).fetchall()
            existing = {row["question"] for row in active}
            for row in active:
                if row["question"] not in missing:
                    db.execute("UPDATE user_requests SET status='RESOLVED' WHERE request_id=?", (row["request_id"],))
            db.executemany("INSERT INTO user_requests VALUES (?, ?, ?, 'PENDING', ?)",
                           [(str(uuid4()), application_id, question, now) for question in dict.fromkeys(missing)
                            if question not in existing])
        return status

    def cancel(self, application_id: str) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute("""UPDATE applications SET status='CANCELLED', updated_at=?
                                  WHERE application_id=? AND status IN ('CREATED', 'WAITING_FOR_INPUT', 'READY_FOR_REVIEW', 'NEEDS_REVIEW')""",
                                (utc_now(), application_id))
            if result.rowcount != 1:
                raise ValueError("Application cannot be cancelled from its current status")
            db.execute("UPDATE user_requests SET status='CANCELLED' WHERE application_id=? AND status IN ('PENDING', 'ANSWERED')",
                       (application_id,))
            db.execute("UPDATE reviews SET state='CANCELLED' WHERE application_id=? AND state='READY'", (application_id,))

    def review(self, application_id: str) -> dict:
        with self.connect() as db:
            self._invalidate_expired_reviews(db)
            result = db.execute("SELECT * FROM reviews WHERE application_id=?", (application_id,)).fetchone()
            if result is None:
                raise ValueError("No stored review is available")
            payload = result["payload_json"]
            if hashlib.sha256(payload.encode("utf-8")).hexdigest() != result["payload_hash"]:
                raise ValueError("Stored review content hash does not match")
            review = dict(result)
            del review["payload_json"]
            review["payload"] = json.loads(payload)
            return review

    def _ready_review(self, db: sqlite3.Connection, application_id: str, review_hash: str):
        self._invalidate_expired_reviews(db)
        row = db.execute("""SELECT a.status, a.application_url, r.state, r.payload_hash, r.payload_json, p.profile_json
                            FROM applications a JOIN reviews r ON a.application_id=r.application_id
                            JOIN profiles p ON a.profile_id=p.profile_id AND a.profile_revision=p.revision
                            WHERE a.application_id=?""", (application_id,)).fetchone()
        if row is None or row["status"] != "READY_FOR_REVIEW" or row["state"] != "READY":
            raise ValueError("Application has no valid ready review")
        actual_hash = hashlib.sha256(row["payload_json"].encode("utf-8")).hexdigest()
        if actual_hash != row["payload_hash"] or review_hash != actual_hash:
            raise ValueError("Reviewed payload hash does not match the requested handoff")
        return row

    def manual_context(self, application_id: str, review_hash: str) -> tuple[ApplicantProfile, str]:
        with self.connect() as db:
            row = self._ready_review(db, application_id, review_hash)
            profile = self._profile_with_answers(db, application_id, row["profile_json"])
            return profile, row["application_url"]

    def start_manual_handoff(self, application_id: str, review_hash: str, rebuilt: dict) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._ready_review(db, application_id, review_hash)
            stored = json.loads(row["payload_json"])
            del stored["application_id"]
            for field in stored["fields"]:
                del field["source"]
            if rebuilt != stored:
                raise ValueError("Rebuilt browser draft differs from the approved review")
            now = utc_now()
            db.execute("INSERT INTO submission_handoffs VALUES (?, ?, ?, 'WAITING_FOR_MANUAL_SUBMIT', NULL, ?, NULL)",
                       (str(uuid4()), application_id, review_hash, now))
            db.execute("UPDATE applications SET status='WAITING_FOR_MANUAL_SUBMIT', updated_at=? WHERE application_id=?",
                       (now, application_id))
            db.execute("UPDATE reviews SET state='HANDED_OFF' WHERE application_id=?", (application_id,))

    def finish_manual_handoff(self, application_id: str, receipt: str | None) -> str:
        if receipt is not None and (not receipt.startswith("synthetic-") or str(UUID(receipt.removeprefix("synthetic-"))) != receipt.removeprefix("synthetic-")):
            raise ValueError("Invalid controlled fixture confirmation receipt")
        status = "SUBMITTED_CONFIRMED" if receipt else "SUBMISSION_UNCERTAIN"
        now = utc_now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            result = db.execute("""UPDATE submission_handoffs SET status=?, receipt=?, finished_at=?
                                  WHERE application_id=? AND status='WAITING_FOR_MANUAL_SUBMIT'""",
                                (status, receipt, now, application_id))
            if result.rowcount != 1:
                raise ValueError("No active manual submit handoff exists")
            db.execute("UPDATE applications SET status=?, updated_at=? WHERE application_id=? AND status='WAITING_FOR_MANUAL_SUBMIT'",
                       (status, now, application_id))
            db.execute("UPDATE reviews SET state=? WHERE application_id=? AND state='HANDED_OFF'", (status, application_id))
        return status

    def fail(self, application_id: str, error_type: str) -> None:
        with self.connect() as db:
            db.execute("""UPDATE applications SET status='FAILED', updated_at=?, last_error=?
                          WHERE application_id=? AND status='RUNNING'""",
                       (utc_now(), error_type, application_id))
            db.execute("UPDATE application_runs SET status='FAILED', finished_at=? WHERE application_id=? AND status='RUNNING'",
                       (utc_now(), application_id))

    def show(self, application_id: str) -> dict:
        with self.connect() as db:
            self._invalidate_expired_reviews(db)
            result = db.execute("SELECT * FROM applications WHERE application_id=?",
                                (application_id,)).fetchone()
            if result is None:
                raise ValueError("Unknown application ID")
            application = dict(result)
            application["actions"] = [dict(row) for row in db.execute(
                """SELECT j.fact_key, j.status, j.created_at, a.run_id, a.field_label FROM action_journal j
                   LEFT JOIN action_attempts a ON j.action_id=a.action_id WHERE j.application_id=? ORDER BY j.rowid""",
                (application_id,))]
            application["runs"] = [dict(row) for row in db.execute(
                "SELECT run_id, status, started_at, finished_at FROM application_runs WHERE application_id=? ORDER BY rowid",
                (application_id,))]
            application["requests"] = [dict(row) for row in db.execute(
                "SELECT request_id, question, status FROM user_requests WHERE application_id=? ORDER BY rowid",
                (application_id,))]
            application["screening_drafts"] = [dict(row) for row in db.execute(
                """SELECT d.draft_id, d.request_id, d.profile_revision, d.status, d.payload_hash, d.created_at
                   FROM screening_drafts d JOIN user_requests r ON d.request_id=r.request_id WHERE r.application_id=?""",
                (application_id,))]
            review = db.execute("SELECT review_id, payload_hash, state, created_at FROM reviews WHERE application_id=?",
                                (application_id,)).fetchone()
            application["review"] = dict(review) if review else None
            handoff = db.execute("SELECT handoff_id, review_hash, status, receipt, started_at, finished_at FROM submission_handoffs WHERE application_id=?",
                                 (application_id,)).fetchone()
            application["submission"] = dict(handoff) if handoff else None
        return application


class DatabaseConnection:
    def __init__(self, path: Path):
        self.path = path

    def __enter__(self) -> sqlite3.Connection:
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        return self.db

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.db.__exit__(exc_type, exc, traceback)
        finally:
            self.db.close()

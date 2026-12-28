import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from job_agent.profile import ApplicantProfile, Personal
from job_agent.review import serialize_review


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
            profile = ApplicantProfile.model_validate_json(row["profile_json"])
            answers = db.execute("""SELECT a.fact_key, a.answer_value FROM request_answers a
                                    JOIN user_requests r ON a.request_id=r.request_id
                                    WHERE r.application_id=?""", (application_id,)).fetchall()
            data = profile.model_dump()
            for answer in answers:
                if answer["fact_key"] == "personal.phone" and profile.personal.phone is None:
                    data["personal"]["phone"] = answer["answer_value"]
            profile = ApplicantProfile.model_validate(data)
            if recover:
                db.execute("UPDATE application_runs SET status='INTERRUPTED', finished_at=? WHERE application_id=? AND status='RUNNING'",
                           (utc_now(), application_id))
            db.execute("UPDATE applications SET status='RUNNING', updated_at=? WHERE application_id=?",
                       (utc_now(), application_id))
            db.execute("INSERT INTO application_runs VALUES (?, ?, 'RUNNING', ?, NULL)",
                       (str(uuid4()), application_id, utc_now()))
        return profile, row["application_url"]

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
            if row["question"].casefold() not in {"phone", "phone number"}:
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
                review = {**review, "application_id": application_id,
                          "fields": [{**field, "source": "application_answer" if field["fact_key"] in answers else "profile"}
                                     for field in review["fields"]]}
                payload, digest = serialize_review(review)
                newest = db.execute("SELECT MAX(revision) FROM profiles WHERE profile_id=?",
                                    (application["profile_id"],)).fetchone()[0]
                state = "READY" if newest == application["profile_revision"] else "INVALIDATED"
                if state == "INVALIDATED":
                    status = "NEEDS_REVIEW"
                db.execute("INSERT INTO reviews VALUES (?, ?, ?, ?, ?, ?)",
                           (str(uuid4()), application_id, digest, payload, state, now))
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

    def fail(self, application_id: str, error_type: str) -> None:
        with self.connect() as db:
            db.execute("""UPDATE applications SET status='FAILED', updated_at=?, last_error=?
                          WHERE application_id=? AND status='RUNNING'""",
                       (utc_now(), error_type, application_id))
            db.execute("UPDATE application_runs SET status='FAILED', finished_at=? WHERE application_id=? AND status='RUNNING'",
                       (utc_now(), application_id))

    def show(self, application_id: str) -> dict:
        with self.connect() as db:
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
            review = db.execute("SELECT review_id, payload_hash, state, created_at FROM reviews WHERE application_id=?",
                                (application_id,)).fetchone()
            application["review"] = dict(review) if review else None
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

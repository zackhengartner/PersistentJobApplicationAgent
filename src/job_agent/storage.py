import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from job_agent.profile import ApplicantProfile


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
            elif json.loads(stored["profile_json"]) != json.loads(profile_json):
                raise ValueError("Profile revision already exists with different facts")
            db.execute(
                """INSERT INTO applications VALUES (?, ?, ?, ?, ?, 'CREATED', ?, ?, NULL)""",
                (application_id, profile.profile_id, profile.profile_revision, url, application_id, now, now),
            )
        return application_id

    def begin(self, application_id: str) -> tuple[ApplicantProfile, str]:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT a.status, a.application_url, p.profile_json FROM applications a
                   JOIN profiles p ON a.profile_id=p.profile_id AND a.profile_revision=p.revision
                   WHERE a.application_id=?""", (application_id,),
            ).fetchone()
            if row is None:
                raise ValueError("Unknown application ID")
            if row["status"] != "CREATED":
                raise ValueError(f"Cannot start application in {row['status']} status")
            db.execute("UPDATE applications SET status='RUNNING', updated_at=? WHERE application_id=?",
                       (utc_now(), application_id))
        return ApplicantProfile.model_validate_json(row["profile_json"]), row["application_url"]

    def record_action(self, application_id: str, fact_key: str) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO action_journal VALUES (?, ?, ?, 'VERIFIED', ?)",
                       (str(uuid4()), application_id, fact_key, utc_now()))

    def finish(self, application_id: str, status: str, missing: list[str]) -> None:
        if status not in {"READY_FOR_REVIEW", "WAITING_FOR_INPUT"}:
            raise ValueError("Unexpected terminal workflow status")
        if bool(missing) != (status == "WAITING_FOR_INPUT"):
            raise ValueError("Missing-input status is inconsistent with requests")
        now = utc_now()
        with self.connect() as db:
            result = db.execute(
                "UPDATE applications SET status=?, updated_at=? WHERE application_id=? AND status='RUNNING'",
                (status, now, application_id),
            )
            if result.rowcount != 1:
                raise ValueError("Application is not running")
            db.executemany("INSERT INTO user_requests VALUES (?, ?, ?, 'PENDING', ?)",
                           [(str(uuid4()), application_id, question, now) for question in missing])

    def fail(self, application_id: str, error_type: str) -> None:
        with self.connect() as db:
            db.execute("""UPDATE applications SET status='FAILED', updated_at=?, last_error=?
                          WHERE application_id=? AND status='RUNNING'""",
                       (utc_now(), error_type, application_id))

    def show(self, application_id: str) -> dict:
        with self.connect() as db:
            result = db.execute("SELECT * FROM applications WHERE application_id=?",
                                (application_id,)).fetchone()
            if result is None:
                raise ValueError("Unknown application ID")
            application = dict(result)
            application["actions"] = [dict(row) for row in db.execute(
                "SELECT fact_key, status, created_at FROM action_journal WHERE application_id=? ORDER BY rowid",
                (application_id,))]
            application["requests"] = [dict(row) for row in db.execute(
                "SELECT request_id, question, status FROM user_requests WHERE application_id=? ORDER BY rowid",
                (application_id,))]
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

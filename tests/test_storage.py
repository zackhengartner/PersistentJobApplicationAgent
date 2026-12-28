import json
import sys
from pathlib import Path

import pytest

from job_agent.cli import main
from job_agent.profile import ApplicantProfile
from job_agent.review import build_review
from job_agent.storage import ApplicationStore


def test_application_records_survive_reopening(tmp_path):
    path = tmp_path / "applications.sqlite3"
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    storage = ApplicationStore(path)
    application_id = storage.create(profile, "http://127.0.0.1:8765/application.html")
    assert storage.show(application_id)["status"] == "CREATED"
    restored, url = ApplicationStore(path).begin(application_id)
    assert restored == profile
    assert url.endswith("application.html")
    storage.record_action(application_id, "personal.first_name")
    storage.record_action(application_id, "personal.first_name")
    storage.finish(application_id, "WAITING_FOR_INPUT", ["Phone number"])

    result = ApplicationStore(path).show(application_id)
    assert result["status"] == "WAITING_FOR_INPUT"
    assert result["profile_revision"] == profile.profile_revision
    assert result["actions"][0]["fact_key"] == "personal.first_name"
    assert len(result["actions"]) == 1
    assert result["requests"][0]["question"] == "Phone number"
    assert result["requests"][0]["status"] == "PENDING"
    assert result["runs"][0]["status"] == "WAITING_FOR_INPUT"
    with pytest.raises(ValueError, match="Cannot start"):
        storage.begin(application_id)


def test_profile_revision_cannot_be_silently_rewritten(tmp_path):
    storage = ApplicationStore(tmp_path / "applications.sqlite3")
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    storage.create(profile, "http://127.0.0.1/application.html")
    profile.personal.first_name = "Different"
    with pytest.raises(ValueError, match="different facts"):
        storage.create(profile, "http://127.0.0.1/application.html")


def test_review_is_hashed_and_new_profile_revision_invalidates_it(tmp_path):
    storage = ApplicationStore(tmp_path / "applications.sqlite3")
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    url = "http://127.0.0.1/application.html"
    application_id = storage.create(profile, url)
    storage.begin(application_id)
    artifact = build_review(profile, url, "Synthetic form", [
        {"label": "First name", "fact_key": "personal.first_name", "kind": "text"}
    ])
    assert storage.finish(application_id, "READY_FOR_REVIEW", [], artifact) == "READY_FOR_REVIEW"
    review = storage.review(application_id)
    assert review["state"] == "READY"
    assert review["payload"]["fields"][0]["value"] == "Alex"
    assert len(review["payload_hash"]) == 64
    assert storage.show(application_id)["review"]["payload_hash"] == review["payload_hash"]

    profile.profile_revision += 1
    profile.personal.first_name = "Different"
    storage.create(profile, url)
    assert storage.show(application_id)["status"] == "NEEDS_REVIEW"
    invalidated = storage.review(application_id)
    assert invalidated["state"] == "INVALIDATED"
    assert invalidated["payload_hash"] == review["payload_hash"]
    assert invalidated["payload"]["fields"][0]["value"] == "Alex"


def test_cancelled_request_cannot_be_answered_or_resumed(tmp_path):
    storage = ApplicationStore(tmp_path / "applications.sqlite3")
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    application_id = storage.create(profile, "http://127.0.0.1/application.html")
    storage.begin(application_id)
    storage.finish(application_id, "WAITING_FOR_INPUT", ["Phone number"])
    request_id = storage.show(application_id)["requests"][0]["request_id"]
    storage.cancel(application_id)
    result = storage.show(application_id)
    assert result["status"] == "CANCELLED"
    assert result["requests"][0]["status"] == "CANCELLED"
    with pytest.raises(ValueError, match="cancelled"):
        storage.answer(application_id, request_id, "+1 555 010 1234")
    with pytest.raises(ValueError, match="Cannot start"):
        storage.begin(application_id, resume=True)


def test_reusable_answers_are_explicit_url_and_revision_scoped(tmp_path):
    storage = ApplicationStore(tmp_path / "applications.sqlite3")
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    url = "http://127.0.0.1/missing.html"
    source_id = storage.create(profile, url)
    same_id = storage.create(profile, url)
    other_id = storage.create(profile, url + "?other=1")
    storage.begin(source_id)
    storage.finish(source_id, "WAITING_FOR_INPUT", ["Phone number"])
    request_id = storage.show(source_id)["requests"][0]["request_id"]
    storage.answer(source_id, request_id, "+1 555 010 1234")
    assert storage.approved_answers(same_id) == ()
    approval = storage.remember(source_id, request_id, 7)
    assert storage.remember(source_id, request_id) == approval
    assert storage.approved_answers(same_id)[0].approval_id == approval
    assert storage.approved_answers(other_id) == ()
    assert "answer_value" not in storage.list_approvals(profile.profile_id)[0]
    with storage.connect() as db:
        db.execute("UPDATE approved_answers SET expires_at='2000-01-01T00:00:00+00:00' WHERE approval_id=?", (approval,))
    assert storage.approved_answers(same_id) == ()
    assert storage.remember(source_id, request_id) != approval
    profile.profile_revision += 1
    newer_id = storage.create(profile, url)
    assert storage.approved_answers(same_id) == ()
    assert storage.approved_answers(newer_id) == ()


def test_abandoned_handoff_is_recorded_as_uncertain(tmp_path, monkeypatch, capsys):
    storage = ApplicationStore(tmp_path / "applications.sqlite3")
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    url = "http://127.0.0.1/manual-submit.html"
    application_id = storage.create(profile, url)
    storage.begin(application_id)
    artifact = build_review(profile, url, "Synthetic form", [
        {"label": "First name", "fact_key": "personal.first_name", "kind": "text"}
    ])
    storage.finish(application_id, "READY_FOR_REVIEW", [], artifact)
    review_hash = storage.review(application_id)["payload_hash"]
    storage.start_manual_handoff(application_id, review_hash, artifact)
    assert storage.show(application_id)["status"] == "WAITING_FOR_MANUAL_SUBMIT"
    monkeypatch.setattr(sys, "argv", ["job-agent", "--database", str(storage.path), "recover", application_id])
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "SUBMISSION_UNCERTAIN"
    assert storage.show(application_id)["submission"]["receipt"] is None
    with pytest.raises(ValueError, match="No active"):
        storage.finish_manual_handoff(application_id, None)

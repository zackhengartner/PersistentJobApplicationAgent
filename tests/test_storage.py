from pathlib import Path

import pytest

from job_agent.profile import ApplicantProfile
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
    storage.finish(application_id, "WAITING_FOR_INPUT", ["Phone number"])

    result = ApplicationStore(path).show(application_id)
    assert result["status"] == "WAITING_FOR_INPUT"
    assert result["profile_revision"] == profile.profile_revision
    assert result["actions"][0]["fact_key"] == "personal.first_name"
    assert result["requests"][0]["question"] == "Phone number"
    assert result["requests"][0]["status"] == "PENDING"
    with pytest.raises(ValueError, match="Cannot start"):
        storage.begin(application_id)


def test_profile_revision_cannot_be_silently_rewritten(tmp_path):
    storage = ApplicationStore(tmp_path / "applications.sqlite3")
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    storage.create(profile, "http://127.0.0.1/application.html")
    profile.personal.first_name = "Different"
    with pytest.raises(ValueError, match="different facts"):
        storage.create(profile, "http://127.0.0.1/application.html")

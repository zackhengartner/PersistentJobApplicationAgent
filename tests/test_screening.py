from pathlib import Path

from job_agent.profile import ApplicantProfile
from job_agent.screening import draft_screening_answer
from job_agent.storage import ApplicationStore


def test_screening_draft_preserves_provenance_and_abstains(tmp_path):
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    profile.employment[0].description = "Implemented a synthetic API integration and wrote tests."
    question = "Describe your relevant experience"
    fact = "employment.exp_1.description"
    draft = draft_screening_answer(profile, question, [fact])
    assert draft.status == "DRAFT"
    assert draft.text == profile.employment[0].description
    assert draft.fact_refs == [fact]
    for question_text, refs in [("Are you authorized to work?", [fact]), (question, []),
                                (question, ["personal.email"]), (question, ["employment.unknown.description"])]:
        result = draft_screening_answer(profile, question_text, refs)
        assert result.status == "NEEDS_INPUT"
        assert result.text is None

    store = ApplicationStore(tmp_path / "applications.sqlite3")
    application_id = store.create(profile, "http://127.0.0.1/screening.html")
    store.begin(application_id)
    store.finish(application_id, "WAITING_FOR_INPUT", [question])
    request_id = store.show(application_id)["requests"][0]["request_id"]
    preview = store.screening_draft(application_id, request_id, [fact])
    assert preview["status"] == "DRAFT"
    assert preview["fact_refs"] == [fact]
    assert preview["profile_revision"] == profile.profile_revision
    assert store.screening_draft(application_id, request_id, [fact])["draft_id"] == preview["draft_id"]
    saved = store.show(application_id)
    assert saved["status"] == "WAITING_FOR_INPUT"
    assert saved["requests"][0]["status"] == "PENDING"
    assert len(saved["screening_drafts"]) == 1
    assert "text" not in saved["screening_drafts"][0]

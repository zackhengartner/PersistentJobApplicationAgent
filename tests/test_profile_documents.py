from pathlib import Path

import pytest
from pydantic import ValidationError

from job_agent.documents import load_document
from job_agent.profile import ApplicantProfile, Document, Education, Eligibility


def test_profile_preserves_unknown_and_date_precision():
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    assert profile.eligibility.sponsorship_required is None
    assert profile.eligibility.future_sponsorship_required is None
    assert profile.education[0].start_date == "2023-08"
    assert profile.education[0].id == "edu_1"
    assert profile.employment[0].id == "exp_1"
    with pytest.raises(ValidationError):
        Eligibility(sponsorship_required="false")
    with pytest.raises(ValidationError):
        Education(id="edu", institution="Example", start_date="2023-13")


@pytest.mark.parametrize("path", ["../resume.pdf", "..\\resume.pdf", "C:\\resume.pdf", "/resume.pdf", "foo.pdf:secret"])
def test_unsafe_document_references_rejected(path):
    with pytest.raises(ValidationError):
        Document(id="resume", kind="resume", relative_path=path, label="Resume")


def test_document_resolution_requires_approved_hash(tmp_path):
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    document = profile.documents[0]
    root = Path("tests/fixtures/documents")
    name, content = load_document(document, root)
    assert name == "resume.synthetic.pdf"
    assert content.startswith(b"%PDF-")
    (tmp_path / name).write_bytes(content + b"changed")
    with pytest.raises(ValueError, match="approved hash"):
        load_document(document, tmp_path)

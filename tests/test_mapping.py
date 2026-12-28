from pathlib import Path

from job_agent.mapping import FieldObservation, map_field
from job_agent.profile import ApplicantProfile


def test_known_verified_field():
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    field = FieldObservation(label="First name", kind="text", required=True)
    binding = map_field(field, profile)
    assert binding is not None
    assert binding.value == "Alex"
    assert binding.fact_key == "personal.first_name"


def test_missing_and_unknown_facts_are_unmapped():
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    for label in ("Phone number", "Work authorization"):
        assert map_field(FieldObservation(label=label, kind="text", required=True), profile) is None

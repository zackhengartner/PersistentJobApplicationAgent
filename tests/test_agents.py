import pytest

from job_agent.agents import (
    AgentContext,
    AgentField,
    ConservativeMockAgent,
    MapDecision,
    validate_decision,
)


def context():
    return AgentContext(fields=[AgentField(field_id="f_1", label="Given name", kind="text", required=True,
                                          candidate_fact_keys=["personal.first_name"])])


def test_mock_returns_scoped_typed_proposal():
    current = context()
    decision = validate_decision(ConservativeMockAgent().decide(current), current)
    assert isinstance(decision, MapDecision)
    assert decision.arguments.bindings[0].profile_key == "personal.first_name"


@pytest.mark.parametrize("mutation", ["tool", "fact", "stale", "field", "extra", "json"])
def test_untrusted_proposal_is_rejected(mutation):
    current = context()
    raw = {"schema_version": 1, "observation_id": current.observation_id, "tool_name": "map_fields",
           "arguments": {"bindings": [{"field_id": "f_1", "profile_key": "personal.first_name"}]}}
    if mutation == "tool":
        raw["tool_name"] = "submit_application"
    elif mutation == "fact":
        raw["arguments"]["bindings"][0]["profile_key"] = "eligibility.sponsorship_required"
    elif mutation == "stale":
        raw["observation_id"] = "old"
    elif mutation == "field":
        raw["arguments"]["bindings"][0]["field_id"] = "other"
    elif mutation == "extra":
        raw["arguments"]["bindings"][0]["value"] = "Invented"
    with pytest.raises(ValueError):
        validate_decision("not JSON" if mutation == "json" else raw, current)

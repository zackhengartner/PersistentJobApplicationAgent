from collections.abc import Callable
from typing import Annotated, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class AgentField(ContractModel):
    field_id: str
    label: str = Field(max_length=160)
    kind: str
    required: bool
    candidate_fact_keys: list[str] = Field(max_length=8)


class AgentContext(ContractModel):
    schema_version: Literal[1] = 1
    observation_id: str = Field(default_factory=lambda: str(uuid4()))
    stage: Literal["map_fields"] = "map_fields"
    fields: list[AgentField] = Field(max_length=24)
    allowed_actions: tuple[Literal["map_fields"], Literal["request_user_input"], Literal["no_action"]] = (
        "map_fields", "request_user_input", "no_action")


class ProposedBinding(ContractModel):
    field_id: str
    profile_key: str


class MapArguments(ContractModel):
    bindings: list[ProposedBinding] = Field(min_length=1, max_length=24)


class InputArguments(ContractModel):
    field_ids: list[str] = Field(min_length=1, max_length=24)


class DecisionBase(ContractModel):
    schema_version: Literal[1]
    observation_id: str


class MapDecision(DecisionBase):
    tool_name: Literal["map_fields"]
    arguments: MapArguments


class InputDecision(DecisionBase):
    tool_name: Literal["request_user_input"]
    arguments: InputArguments


class NoActionDecision(DecisionBase):
    tool_name: Literal["no_action"]


AgentDecision = Annotated[MapDecision | InputDecision | NoActionDecision, Field(discriminator="tool_name")]
DECISION_ADAPTER = TypeAdapter(AgentDecision)


class ApplicationAgent(Protocol):
    def decide(self, context: AgentContext) -> object:
        """Return a proposal only; the harness validates and executes authorized actions."""
        ...


class ScriptedAgent:
    def __init__(self, script: Callable[[AgentContext], object]):
        self.script = script

    def decide(self, context: AgentContext) -> object:
        return self.script(context)


class ConservativeMockAgent:
    def decide(self, context: AgentContext) -> object:
        bindings = [{"field_id": field.field_id, "profile_key": field.candidate_fact_keys[0]}
                    for field in context.fields if len(field.candidate_fact_keys) == 1]
        base = {"schema_version": 1, "observation_id": context.observation_id}
        if bindings:
            return {**base, "tool_name": "map_fields", "arguments": {"bindings": bindings}}
        return {**base, "tool_name": "no_action"}


def validate_decision(raw: object, context: AgentContext) -> AgentDecision:
    if isinstance(raw, str):
        if len(raw) > 32_768:
            raise ValueError("Agent proposal exceeds size budget")
        decision = DECISION_ADAPTER.validate_json(raw)
    else:
        decision = DECISION_ADAPTER.validate_python(raw)
    if decision.observation_id != context.observation_id:
        raise ValueError("Agent proposal references a stale observation")
    fields = {field.field_id: field for field in context.fields}
    if isinstance(decision, MapDecision):
        seen = set()
        for proposal in decision.arguments.bindings:
            field = fields.get(proposal.field_id)
            if field is None or proposal.field_id in seen or proposal.profile_key not in field.candidate_fact_keys:
                raise ValueError("Agent mapping is outside the permitted observed field scope")
            seen.add(proposal.field_id)
    elif isinstance(decision, InputDecision):
        if len(set(decision.arguments.field_ids)) != len(decision.arguments.field_ids) or any(
            field_id not in fields for field_id in decision.arguments.field_ids
        ):
            raise ValueError("Agent input request is outside the current observed field scope")
    return decision

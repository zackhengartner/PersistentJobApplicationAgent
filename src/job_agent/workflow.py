from collections import Counter
from collections.abc import Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from job_agent.agents import (
    AgentContext,
    AgentField,
    ApplicationAgent,
    MapDecision,
    validate_decision,
)
from job_agent.browser import (
    FixtureGateway,
    ManualHandoffRequired,
    StaleObservationError,
)
from job_agent.mapping import Binding, FieldObservation, agent_candidates
from job_agent.profile import ApplicantProfile


class ApplicationState(TypedDict, total=False):
    fields: list[dict]
    bindings: list[dict]
    current_bindings: list[dict]
    missing: list[str]
    status: str
    step_id: str
    rounds: int
    action_count: int
    retries: int
    manual_handoff: bool
    agent_calls: int
    agent_errors: int


def build_workflow(gateway: FixtureGateway, profile: ApplicantProfile,
                   record_action: Callable[[str, str], None] | None = None,
                   checkpointer=None, agent: ApplicationAgent | None = None):
    if gateway.profile != profile:
        raise ValueError("Workflow and gateway must use the same pinned profile")
    def initialize(state: ApplicationState) -> ApplicationState:
        return {"fields": [], "bindings": [], "current_bindings": [], "missing": [],
                "status": "RUNNING", "rounds": 0, "action_count": 0, "retries": 0, "manual_handoff": False,
                "agent_calls": 0, "agent_errors": 0}

    def observe(state: ApplicationState) -> ApplicationState:
        blockers = gateway.manual_blockers()
        if blockers:
            return {"fields": [], "missing": blockers, "status": "WAITING_FOR_INPUT", "manual_handoff": True}
        rounds = state["rounds"] + 1
        if rounds > 8:
            raise ValueError("Application observation budget exceeded")
        return {"fields": [field.model_dump() for field in gateway.observe()],
                "step_id": gateway.current_step(), "rounds": rounds,
                "status": "REVIEW_SCREEN" if gateway.at_review() else "RUNNING", "manual_handoff": False}

    def reference(binding: Binding) -> dict:
        return binding.model_dump(exclude={"value"})

    def resolve(ref: dict, fields: list[FieldObservation]) -> Binding:
        matches = [field for field in fields if field.label == ref["label"] and
                   field.field_id == ref["field_id"] and field.step_id == ref["step_id"]]
        if len(matches) != 1:
            raise StaleObservationError("Field reference is no longer unique")
        binding = gateway.map_binding(matches[0])
        if binding is None or reference(binding) != ref:
            raise StaleObservationError("Field reference no longer resolves to an approved fact")
        return binding

    def identity(field: FieldObservation) -> tuple[str, str]:
        return field.step_id, field.field_id or field.label

    def plan(state: ApplicationState) -> ApplicationState:
        bindings = []
        missing = []
        fields = [FieldObservation.model_validate(field) for field in state["fields"]]
        labels = Counter(identity(field) for field in fields)
        for field in fields:
            binding = None
            if field.label and labels[identity(field)] == 1:
                binding = gateway.map_binding(field)
            if binding:
                bindings.append(reference(binding))
            elif field.required:
                missing.append(field.label or "Unlabeled required field")
        if not state["fields"]:
            missing.append("No supported form controls observed")
        return {"current_bindings": bindings, "missing": missing}

    def agent_resolve(state: ApplicationState) -> ApplicationState:
        if agent is None or state["agent_calls"] >= 3:
            return {}
        fields = [FieldObservation.model_validate(value) for value in state["fields"]]
        counts = Counter(identity(field) for field in fields)
        candidates: list[AgentField] = []
        sources: dict[str, FieldObservation] = {}
        for field in fields:
            if gateway.map_binding(field) is not None or counts[identity(field)] != 1:
                continue
            keys = agent_candidates(field, profile)
            if keys and len(field.label) <= 160:
                field_id = f"f_{len(candidates) + 1}"
                candidates.append(AgentField(field_id=field_id, label=field.label, kind=field.kind,
                                             required=field.required, candidate_fact_keys=keys))
                sources[field_id] = field
            if len(candidates) >= 24:
                break
        if not candidates:
            return {}
        context = AgentContext(fields=candidates)
        calls, errors = state["agent_calls"], state["agent_errors"]
        for _ in range(min(2, 3 - calls)):
            calls += 1
            try:
                decision = validate_decision(agent.decide(context), context)
                if isinstance(decision, MapDecision):
                    gateway.authorize_agent_mappings([(sources[item.field_id], item.profile_key)
                                                      for item in decision.arguments.bindings])
                break
            except Exception:
                # Provider output is untrusted. A failed proposal leaves deterministic bindings in place.
                errors += 1
        return {**plan(state), "agent_calls": calls, "agent_errors": errors}

    def execute(state: ApplicationState) -> ApplicationState:
        gateway.begin_execution()
        if state["action_count"] + len(state["current_bindings"]) > 80:
            raise ValueError("Application action budget exceeded")
        attempts = state["action_count"]
        try:
            for ref in state["current_bindings"]:
                attempts += 1
                binding = resolve(ref, gateway.observe())
                gateway.fill(binding)
                if record_action is not None:
                    record_action(binding.fact_key, binding.label)
        except (StaleObservationError, PlaywrightTimeoutError):
            return retry(state, attempts)
        except ManualHandoffRequired as handoff:
            gateway.reobserve()
            return {"status": "WAITING_FOR_INPUT", "manual_handoff": True, "missing": handoff.reasons,
                    "action_count": attempts}
        return {"action_count": attempts, "status": "VALIDATE"}

    def retry(state: ApplicationState, actions: int) -> ApplicationState:
        retries = state["retries"] + 1
        if retries > 2:
            raise ValueError("Application stale-observation retry budget exceeded")
        gateway.reobserve()
        return {"status": "REOBSERVE", "retries": retries, "action_count": actions}

    def validate(state: ApplicationState) -> ApplicationState:
        blockers = gateway.manual_blockers()
        if blockers:
            gateway.reobserve()
            return {"status": "WAITING_FOR_INPUT", "manual_handoff": True, "missing": blockers}
        try:
            current_fields = gateway.observe()
            bindings = [resolve(ref, current_fields) for ref in state["current_bindings"]]
            gateway.validate_current(bindings)
        except (StaleObservationError, PlaywrightTimeoutError):
            return retry(state, state["action_count"])
        verified = {(ref["step_id"], ref["field_id"] or ref["label"]) for ref in state["current_bindings"]}
        completed = [ref for ref in state["bindings"] if ref["step_id"] != state["step_id"]]
        completed.extend(state["current_bindings"])
        counts = Counter(identity(field) for field in current_fields)
        if any(identity(field) not in verified and counts[identity(field)] == 1 and
               gateway.map_binding(field) for field in current_fields):
            gateway.reobserve()
            return {"bindings": completed, "status": "REOBSERVE"}
        missing = [field.label or "Unlabeled required field" for field in current_fields
                   if field.required and identity(field) not in verified]
        if not current_fields:
            missing.append("No supported form controls observed")
        if not missing and gateway.is_multistep() and not gateway.next_available():
            missing.append("Review boundary is unavailable")
        if missing:
            status = "WAITING_FOR_INPUT"
        elif gateway.next_available():
            status = "ADVANCE"
        else:
            status = "FINALIZE"
        return {"bindings": completed, "missing": list(dict.fromkeys(missing)), "status": status}

    def advance(state: ApplicationState) -> ApplicationState:
        try:
            gateway.advance()
        except ManualHandoffRequired as handoff:
            gateway.reobserve()
            return {"status": "WAITING_FOR_INPUT", "manual_handoff": True, "missing": handoff.reasons}
        return {"status": "RUNNING"}

    def finalize(state: ApplicationState) -> ApplicationState:
        fields = gateway.observe(include_completed=gateway.is_multistep())
        bindings = [resolve(ref, fields) for ref in state["bindings"]]
        if not bindings:
            raise ValueError("Cannot review an application without verified fields")
        gateway.review(bindings)
        return {"status": "READY_FOR_REVIEW", "missing": []}

    def await_input(state: ApplicationState) -> ApplicationState:
        response = interrupt({"status": state["status"], "missing": state["missing"],
                              "manual_handoff": state.get("manual_handoff", False)})
        if response == {"reobserve": True, "same_session": True} and state.get("manual_handoff", False):
            return {"status": "RESUME_LIVE", "rounds": 0, "action_count": 0, "retries": 0}
        if response == {"reobserve": True}:
            return {"status": "RUNNING"}
        raise ValueError("Invalid resume command")

    graph = StateGraph(ApplicationState)
    graph.add_node("initialize", initialize)
    graph.add_node("observe", observe)
    graph.add_node("plan", plan)
    if agent is not None:
        graph.add_node("agent_resolve", agent_resolve)
    graph.add_node("execute", execute)
    graph.add_node("validate", validate)
    graph.add_node("advance", advance)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "initialize")
    graph.add_edge("initialize", "observe")
    waiting = "await_input" if checkpointer is not None else END
    graph.add_conditional_edges("observe", lambda state: state["status"],
                                {"REVIEW_SCREEN": "finalize", "RUNNING": "plan", "WAITING_FOR_INPUT": waiting})
    if agent is None:
        graph.add_edge("plan", "execute")
    else:
        graph.add_edge("plan", "agent_resolve")
        graph.add_edge("agent_resolve", "execute")
    graph.add_conditional_edges("execute", lambda state: state["status"],
                                {"REOBSERVE": "observe", "VALIDATE": "validate", "WAITING_FOR_INPUT": waiting})
    graph.add_conditional_edges("advance", lambda state: state["status"], {"RUNNING": "observe", "WAITING_FOR_INPUT": waiting})
    graph.add_edge("finalize", END)
    if checkpointer is not None:
        graph.add_node("await_input", await_input)
        graph.add_conditional_edges("await_input", lambda state: state["status"],
                                    {"RUNNING": "initialize", "RESUME_LIVE": "observe"})
    graph.add_conditional_edges("validate", lambda state: state["status"],
                                {"WAITING_FOR_INPUT": waiting,
                                 "REOBSERVE": "observe", "ADVANCE": "advance", "FINALIZE": "finalize"})
    return graph.compile(checkpointer=checkpointer)

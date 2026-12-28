from collections import Counter
from collections.abc import Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from job_agent.browser import FixtureGateway
from job_agent.mapping import Binding, FieldObservation, map_field
from job_agent.profile import ApplicantProfile


class ApplicationState(TypedDict, total=False):
    fields: list[dict]
    bindings: list[dict]
    missing: list[str]
    status: str


def build_workflow(gateway: FixtureGateway, profile: ApplicantProfile,
                   record_action: Callable[[str, str], None] | None = None,
                   checkpointer=None):
    def observe(state: ApplicationState) -> ApplicationState:
        return {"fields": [field.model_dump() for field in gateway.observe()]}

    def reference(binding: Binding) -> dict:
        return binding.model_dump(exclude={"value"})

    def resolve(ref: dict, fields: list[FieldObservation]) -> Binding:
        matches = [field for field in fields if field.label == ref["label"]]
        if len(matches) != 1:
            raise ValueError("Field reference is no longer unique")
        binding = map_field(matches[0], profile, gateway.document_root is not None)
        if binding is None or reference(binding) != ref:
            raise ValueError("Field reference no longer resolves to an approved fact")
        return binding

    def plan(state: ApplicationState) -> ApplicationState:
        bindings = []
        missing = []
        fields = [FieldObservation.model_validate(field) for field in state["fields"]]
        labels = Counter(field.label for field in fields)
        for field in fields:
            binding = None
            if field.label and labels[field.label] == 1:
                binding = map_field(field, profile, gateway.document_root is not None)
            if binding:
                bindings.append(reference(binding))
            elif field.required:
                missing.append(field.label or "Unlabeled required field")
        if not state["fields"]:
            missing.append("No supported form controls observed")
        return {"bindings": bindings, "missing": missing}

    def execute(state: ApplicationState) -> ApplicationState:
        gateway.begin_execution()
        for ref in state["bindings"]:
            binding = resolve(ref, gateway.observe())
            gateway.fill(binding)
            if record_action is not None:
                record_action(binding.fact_key, binding.label)
        return {}

    def validate(state: ApplicationState) -> ApplicationState:
        current_fields = gateway.observe()
        bindings = [resolve(ref, current_fields) for ref in state["bindings"]]
        gateway.review(bindings)
        verified_labels = {ref["label"] for ref in state["bindings"]}
        missing = list(state["missing"])
        for field in gateway.observe():
            if field.required and field.label not in verified_labels:
                question = field.label or "Unlabeled required field"
                if question not in missing:
                    missing.append(question)
        return {"missing": missing, "status": "WAITING_FOR_INPUT" if missing else "READY_FOR_REVIEW"}

    def await_input(state: ApplicationState) -> ApplicationState:
        response = interrupt({"status": state["status"], "missing": state["missing"]})
        if response != {"reobserve": True}:
            raise ValueError("Invalid resume command")
        return {"status": "RUNNING"}

    graph = StateGraph(ApplicationState)
    graph.add_node("observe", observe)
    graph.add_node("plan", plan)
    graph.add_node("execute", execute)
    graph.add_node("validate", validate)
    graph.add_edge(START, "observe")
    graph.add_edge("observe", "plan")
    graph.add_edge("plan", "execute")
    graph.add_edge("execute", "validate")
    if checkpointer is None:
        graph.add_edge("validate", END)
    else:
        graph.add_node("await_input", await_input)
        graph.add_conditional_edges("validate", lambda state: state["status"],
                                    {"WAITING_FOR_INPUT": "await_input", "READY_FOR_REVIEW": END})
        graph.add_edge("await_input", "observe")
    return graph.compile(checkpointer=checkpointer)

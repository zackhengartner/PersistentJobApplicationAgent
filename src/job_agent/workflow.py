from collections import Counter
from collections.abc import Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from job_agent.browser import FixtureGateway
from job_agent.mapping import Binding, FieldObservation, map_field
from job_agent.profile import ApplicantProfile


class ApplicationState(TypedDict, total=False):
    fields: list[FieldObservation]
    bindings: list[Binding]
    missing: list[str]
    status: str


def build_workflow(gateway: FixtureGateway, profile: ApplicantProfile,
                   record_action: Callable[[str], None] | None = None):
    def observe(state: ApplicationState) -> ApplicationState:
        return {"fields": gateway.observe()}

    def plan(state: ApplicationState) -> ApplicationState:
        bindings = []
        missing = []
        labels = Counter(field.label for field in state["fields"])
        for field in state["fields"]:
            binding = None
            if field.label and labels[field.label] == 1:
                binding = map_field(field, profile, gateway.document_root is not None)
            if binding:
                bindings.append(binding)
            elif field.required:
                missing.append(field.label or "Unlabeled required field")
        if not state["fields"]:
            missing.append("No supported form controls observed")
        return {"bindings": bindings, "missing": missing}

    def execute(state: ApplicationState) -> ApplicationState:
        gateway.begin_execution()
        for binding in state["bindings"]:
            gateway.fill(binding)
            if record_action is not None:
                record_action(binding.fact_key)
        return {}

    def validate(state: ApplicationState) -> ApplicationState:
        gateway.review(state["bindings"])
        verified_labels = {binding.label for binding in state["bindings"]}
        missing = list(state["missing"])
        for field in gateway.observe():
            if field.required and field.label not in verified_labels:
                question = field.label or "Unlabeled required field"
                if question not in missing:
                    missing.append(question)
        return {"missing": missing, "status": "WAITING_FOR_INPUT" if missing else "READY_FOR_REVIEW"}

    graph = StateGraph(ApplicationState)
    graph.add_node("observe", observe)
    graph.add_node("plan", plan)
    graph.add_node("execute", execute)
    graph.add_node("validate", validate)
    graph.add_edge(START, "observe")
    graph.add_edge("observe", "plan")
    graph.add_edge("plan", "execute")
    graph.add_edge("execute", "validate")
    graph.add_edge("validate", END)
    return graph.compile()

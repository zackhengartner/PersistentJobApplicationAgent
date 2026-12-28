import hashlib
import json

from job_agent.answers import ApprovedAnswer, canonical_question
from job_agent.mapping import resolve_fact
from job_agent.profile import ApplicantProfile


def build_review(profile: ApplicantProfile, url: str, page_title: str, bindings: list[dict],
                 approved_answers: tuple[ApprovedAnswer, ...] = ()) -> dict:
    fields = []
    for binding in bindings:
        fact_key = binding["fact_key"]
        value: object
        approval = binding.get("approval_id")
        if approval:
            matching = [answer for answer in approved_answers if answer.approval_id == approval
                        and answer.fact_key == fact_key and answer.question == canonical_question(binding["label"])]
            if len(matching) != 1:
                raise ValueError("Review answer approval is unavailable")
            value = matching[0].value
        elif binding["kind"] == "file":
            document = next(doc for doc in profile.documents if f"documents.{doc.id}" == fact_key)
            value = {"document_id": document.id, "label": document.label, "sha256": document.sha256}
        else:
            value = resolve_fact(profile, fact_key)
        field = {"label": binding["label"], "fact_key": fact_key, "value": value,
                 "step_id": binding.get("step_id", "form")}
        if approval:
            field["approval_id"] = approval
        if binding.get("mapping_source") == "agent":
            field["mapping_source"] = "agent"
        fields.append(field)
    return {"profile_id": profile.profile_id, "profile_revision": profile.profile_revision,
            "application_url": url, "page_title": page_title, "fields": fields}


def serialize_review(payload: dict) -> tuple[str, str]:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return encoded, hashlib.sha256(encoded.encode("utf-8")).hexdigest()

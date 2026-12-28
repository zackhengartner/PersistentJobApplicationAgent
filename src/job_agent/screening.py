from typing import Literal

from pydantic import BaseModel, Field

from job_agent.answers import canonical_question
from job_agent.profile import ApplicantProfile


class ScreeningDraft(BaseModel):
    status: Literal["DRAFT", "NEEDS_INPUT"]
    question: str
    text: str | None = None
    fact_refs: list[str] = Field(default_factory=list)
    reason: str | None = None


def draft_screening_answer(profile: ApplicantProfile, question: str, fact_refs: list[str]) -> ScreeningDraft:
    if canonical_question(question) not in {"describe your relevant experience", "tell us about your relevant experience"}:
        return ScreeningDraft(status="NEEDS_INPUT", question=question, reason="Question requires a user-authored answer")
    if not fact_refs or len(fact_refs) > 5:
        return ScreeningDraft(status="NEEDS_INPUT", question=question, reason="Select one to five verified experience description references")
    if len(set(fact_refs)) != len(fact_refs):
        return ScreeningDraft(status="NEEDS_INPUT", question=question, reason="Duplicate experience reference")
    descriptions = []
    for ref in fact_refs:
        group, _, remainder = ref.partition(".")
        record_id, _, attribute = remainder.rpartition(".")
        if group not in {"employment", "projects"} or attribute != "description":
            return ScreeningDraft(status="NEEDS_INPUT", question=question, reason="Unsupported experience reference")
        matches = [record for record in getattr(profile, group) if record.id == record_id]
        if len(matches) != 1 or not matches[0].description:
            return ScreeningDraft(status="NEEDS_INPUT", question=question, reason="Experience reference is missing a verified description")
        descriptions.append(matches[0].description)
    text = "\n\n".join(descriptions)
    if len(text) > 3000:
        return ScreeningDraft(status="NEEDS_INPUT", question=question, reason="Select shorter experience references")
    return ScreeningDraft(status="DRAFT", question=question, text=text, fact_refs=fact_refs)

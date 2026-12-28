from pydantic import BaseModel, Field

from job_agent.answers import ApprovedAnswer, canonical_question
from job_agent.profile import ApplicantProfile


class FieldObservation(BaseModel):
    label: str
    kind: str
    required: bool
    has_value: bool = False
    options: list[str] = Field(default_factory=list)
    field_id: str | None = None
    step_id: str = "form"
    record_kind: str | None = None
    record_id: str | None = None


class Binding(BaseModel):
    label: str
    fact_key: str
    value: str
    kind: str = "text"
    field_id: str | None = None
    step_id: str = "form"
    approval_id: str | None = None
    mapping_source: str = "deterministic"


FIELD_KEYS = {
    "first name": "personal.first_name",
    "last name": "personal.last_name",
    "preferred name": "personal.preferred_name",
    "email": "personal.email",
    "email address": "personal.email",
    "phone": "personal.phone",
    "phone number": "personal.phone",
    "city": "personal.address.city",
    "region": "personal.address.region",
    "state": "personal.address.region",
    "country": "personal.address.country",
    "postal code": "personal.address.postal_code",
    "github": "links.github",
    "linkedin": "links.linkedin",
    "portfolio": "links.portfolio",
}

RECORD_KEYS = {
    "education": {"institution": "institution", "degree": "degree", "field of study": "field_of_study",
                  "start date": "start_date", "end date": "end_date"},
    "employment": {"employer": "employer", "title": "title", "location": "location", "description": "description",
                   "start date": "start_date", "end date": "end_date"},
}

AGENT_ALIAS_KEYS = {
    "given name": "personal.first_name",
    "family name": "personal.last_name",
    "surname": "personal.last_name",
    "e-mail address": "personal.email",
    "contact telephone": "personal.phone",
    "personal website": "links.portfolio",
}


def resolve_fact(profile: ApplicantProfile, fact_key: str):
    group, _, remainder = fact_key.partition(".")
    if group in RECORD_KEYS:
        record_id, _, attribute = remainder.rpartition(".")
        if attribute not in RECORD_KEYS[group].values():
            return None
        records = [record for record in getattr(profile, group) if record.id == record_id]
        return getattr(records[0], attribute) if len(records) == 1 else None
    value = profile
    for segment in fact_key.split("."):
        value = getattr(value, segment)
    return value


def agent_candidates(field: FieldObservation, profile: ApplicantProfile) -> list[str]:
    if field.record_kind or field.record_id or field.kind not in {"text", "email", "tel", "url"}:
        return []
    key = AGENT_ALIAS_KEYS.get(canonical_question(field.label))
    if key is None:
        return []
    expected_kinds = {
        "personal.first_name": {"text"}, "personal.last_name": {"text"}, "personal.email": {"text", "email"},
        "personal.phone": {"text", "tel"}, "links.portfolio": {"text", "url"},
    }
    value = resolve_fact(profile, key)
    return [key] if isinstance(value, str) and value.strip() and field.kind in expected_kinds[key] else []


def map_agent_field(field: FieldObservation, profile: ApplicantProfile, fact_key: str) -> Binding | None:
    if fact_key not in agent_candidates(field, profile):
        return None
    return Binding(label=field.label, fact_key=fact_key, value=resolve_fact(profile, fact_key), kind=field.kind,
                   field_id=field.field_id, step_id=field.step_id, mapping_source="agent")


def map_field(field: FieldObservation, profile: ApplicantProfile,
              allow_documents: bool = False, approved_answers: tuple[ApprovedAnswer, ...] = ()) -> Binding | None:
    label = canonical_question(field.label)
    if field.kind == "file" and label in {"resume", "resume (pdf)", "resume/cv"}:
        resumes = [doc for doc in profile.documents if doc.kind == "resume"]
        if allow_documents and len(resumes) == 1 and resumes[0].sha256:
            doc = resumes[0]
            return Binding(label=field.label, fact_key=f"documents.{doc.id}", value=doc.id, kind="file",
                           field_id=field.field_id, step_id=field.step_id)
        return None
    if field.kind not in {"text", "email", "tel", "url", "textarea", "select-one"}:
        return None
    if field.record_kind or field.record_id:
        attribute = RECORD_KEYS.get(field.record_kind or "", {}).get(label)
        key = f"{field.record_kind}.{field.record_id}.{attribute}" if attribute and field.record_id else None
    else:
        key = FIELD_KEYS.get(label)
    if key is None:
        return None
    value = resolve_fact(profile, key)
    approval_id = None
    if value is None and key == "personal.phone":
        matches = [answer for answer in approved_answers if answer.question == label and answer.fact_key == key]
        if len(matches) == 1:
            value = matches[0].value
            approval_id = matches[0].approval_id
    if not isinstance(value, str) or not value.strip():
        return None
    if field.kind == "select-one" and field.options.count(value) != 1:
        return None
    return Binding(label=field.label, fact_key=key, value=value, kind=field.kind,
                   field_id=field.field_id, step_id=field.step_id, approval_id=approval_id)

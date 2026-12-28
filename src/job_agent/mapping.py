from pydantic import BaseModel, Field

from job_agent.profile import ApplicantProfile


class FieldObservation(BaseModel):
    label: str
    kind: str
    required: bool
    has_value: bool = False
    options: list[str] = Field(default_factory=list)


class Binding(BaseModel):
    label: str
    fact_key: str
    value: str
    kind: str = "text"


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


def map_field(field: FieldObservation, profile: ApplicantProfile,
              allow_documents: bool = False) -> Binding | None:
    label = " ".join(field.label.casefold().split())
    if field.kind == "file" and label in {"resume", "resume (pdf)", "resume/cv"}:
        resumes = [doc for doc in profile.documents if doc.kind == "resume"]
        if allow_documents and len(resumes) == 1 and resumes[0].sha256:
            doc = resumes[0]
            return Binding(label=field.label, fact_key=f"documents.{doc.id}", value=doc.id, kind="file")
        return None
    if field.kind not in {"text", "email", "tel", "url", "textarea", "select-one"}:
        return None
    key = FIELD_KEYS.get(label)
    if key is None:
        return None
    value = profile
    for segment in key.split("."):
        value = getattr(value, segment)
    if not isinstance(value, str) or not value.strip():
        return None
    if field.kind == "select-one" and field.options.count(value) != 1:
        return None
    return Binding(label=field.label, fact_key=key, value=value, kind=field.kind)

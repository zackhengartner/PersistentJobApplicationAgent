from pydantic import BaseModel

from job_agent.profile import ApplicantProfile


class FieldObservation(BaseModel):
    label: str
    kind: str
    required: bool


class Binding(BaseModel):
    label: str
    fact_key: str
    value: str


FIELD_KEYS = {
    "first name": "first_name",
    "last name": "last_name",
    "email": "email",
    "email address": "email",
    "phone": "phone",
    "phone number": "phone",
}


def map_field(field: FieldObservation, profile: ApplicantProfile) -> Binding | None:
    if field.kind not in {"text", "email", "tel"}:
        return None
    key = FIELD_KEYS.get(" ".join(field.label.casefold().split()))
    if key is None:
        return None
    value = getattr(profile.personal, key)
    if not value or not value.strip():
        return None
    return Binding(label=field.label, fact_key=f"personal.{key}", value=value)

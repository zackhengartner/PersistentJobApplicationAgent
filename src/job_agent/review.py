import hashlib
import json

from job_agent.profile import ApplicantProfile


def build_review(profile: ApplicantProfile, url: str, page_title: str, bindings: list[dict]) -> dict:
    fields = []
    for binding in bindings:
        fact_key = binding["fact_key"]
        value: object
        if binding["kind"] == "file":
            document = next(doc for doc in profile.documents if f"documents.{doc.id}" == fact_key)
            value = {"document_id": document.id, "label": document.label, "sha256": document.sha256}
        else:
            value = profile
            for segment in fact_key.split("."):
                value = getattr(value, segment)
        fields.append({"label": binding["label"], "fact_key": fact_key, "value": value})
    return {"profile_id": profile.profile_id, "profile_revision": profile.profile_revision,
            "application_url": url, "page_title": page_title, "fields": fields}


def serialize_review(payload: dict) -> tuple[str, str]:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return encoded, hashlib.sha256(encoded.encode("utf-8")).hexdigest()

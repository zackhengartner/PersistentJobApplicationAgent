from pydantic import BaseModel


def canonical_question(label: str) -> str:
    return " ".join(label.casefold().split())


class ApprovedAnswer(BaseModel):
    approval_id: str
    question: str
    fact_key: str
    value: str

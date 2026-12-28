from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Personal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first_name: str = Field(min_length=1)
    last_name: str = Field(min_length=1)
    email: str = Field(pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    phone: str | None = None


class ApplicantProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    profile_id: str = Field(min_length=1)
    profile_revision: int = Field(ge=1)
    personal: Personal

    @classmethod
    def load(cls, path: Path) -> "ApplicantProfile":
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

import re
from datetime import date
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ProfileModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Address(ProfileModel):
    city: str | None = None
    region: str | None = None
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    postal_code: str | None = None


class Personal(ProfileModel):

    first_name: str = Field(min_length=1)
    last_name: str = Field(min_length=1)
    preferred_name: str | None = None
    email: str = Field(pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    phone: str | None = None
    address: Address = Field(default_factory=Address)

    @field_validator("phone")
    @classmethod
    def valid_phone(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"\+?[\d(). -]{5,30}(?:\s*(?:x|ext\.?)\s*\d+)?", value, re.I):
            raise ValueError("Invalid phone format")
        if value is not None and sum(c.isdigit() for c in value) < 5:
            raise ValueError("Phone must contain at least five digits")
        return value


class Links(ProfileModel):
    linkedin: str | None = None
    github: str | None = None
    portfolio: str | None = None

    @field_validator("linkedin", "github", "portfolio")
    @classmethod
    def valid_link(cls, value: str | None) -> str | None:
        if value is not None:
            parsed = urlsplit(value)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("Expected HTTP(S) URL without credentials")
        return value


class DatedRecord(ProfileModel):
    id: str = Field(min_length=1)
    start_date: str | None = None
    end_date: str | None = None
    is_current: bool = False

    @field_validator("start_date", "end_date")
    @classmethod
    def valid_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", value):
            raise ValueError("Expected YYYY, YYYY-MM, or YYYY-MM-DD")
        parts = [int(part) for part in value.split("-")]
        date(*(parts + [1] * (3 - len(parts))))
        return value

    @model_validator(mode="after")
    def date_order(self):
        if self.start_date and self.end_date:
            precision = min(len(self.start_date), len(self.end_date))
            if self.start_date[:precision] > self.end_date[:precision]:
                raise ValueError("End date precedes start date")
        return self


class Education(DatedRecord):
    institution: str = Field(min_length=1)
    degree: str | None = None
    field_of_study: str | None = None
    gpa: float | None = Field(default=None, ge=0)


class Employment(DatedRecord):
    employer: str = Field(min_length=1)
    title: str = Field(min_length=1)
    location: str | None = None
    description: str | None = None


class Project(DatedRecord):
    name: str = Field(min_length=1)
    description: str | None = None


class Document(ProfileModel):
    id: str = Field(min_length=1)
    kind: Literal["resume", "cover_letter", "transcript", "other"]
    relative_path: str = Field(min_length=1)
    label: str = Field(min_length=1)
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @field_validator("relative_path")
    @classmethod
    def safe_relative_path(cls, value: str) -> str:
        windows = PureWindowsPath(value)
        posix = PurePosixPath(value)
        if (windows.drive or windows.root or posix.is_absolute() or ".." in windows.parts
                or ":" in value or "\x00" in value or any(part.endswith((".", " ")) for part in windows.parts)):
            raise ValueError("Document path must be relative and inside the approved document root")
        return value


class WorkAuthorization(ProfileModel):
    country: str = Field(pattern=r"^[A-Z]{2}$")
    authorized: bool | None = None


class Eligibility(ProfileModel):
    work_authorization: list[WorkAuthorization] = Field(default_factory=list)
    sponsorship_required: bool | None = None
    future_sponsorship_required: bool | None = None


class Preferences(ProfileModel):
    target_titles: list[str] = Field(default_factory=list)
    employment_types: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    exclude_companies: list[str] = Field(default_factory=list)
    relocation: bool | None = None
    minimum_compensation: float | None = Field(default=None, ge=0)


class Policy(ProfileModel):
    allow_background_discovery: bool = False
    allow_auto_prepare: bool = False
    allow_automatic_submission: Literal[False] = False
    share_profile_with_external_model: bool = False


class ApplicantProfile(ProfileModel):

    schema_version: Literal[1]
    profile_id: str = Field(min_length=1)
    profile_revision: int = Field(ge=1)
    personal: Personal
    links: Links = Field(default_factory=Links)
    education: list[Education] = Field(default_factory=list)
    employment: list[Employment] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    documents: list[Document] = Field(default_factory=list)
    eligibility: Eligibility = Field(default_factory=Eligibility)
    preferences: Preferences = Field(default_factory=Preferences)
    policy: Policy = Field(default_factory=Policy)

    @model_validator(mode="after")
    def unique_record_ids(self):
        for records in (self.education, self.employment, self.projects, self.documents):
            ids = [record.id for record in records]
            if len(ids) != len(set(ids)):
                raise ValueError("Duplicate record ID")
        return self

    @classmethod
    def load(cls, path: Path) -> "ApplicantProfile":
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

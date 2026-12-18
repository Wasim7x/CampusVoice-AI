"""Schemas for the knowledge-base files in data/ (placement records and FAQs).

Every file is validated when it is loaded, so a typo in a hand-edited record (a CGPA of 75, a
batch of "27", a missing source) is rejected with a clear message instead of reaching students.

Honesty rule enforced in code: a record or FAQ whose source mentions DEMO can never be marked
`verified: true`. Verified records must also name a real source.
"""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

DEMO_MARKER = "DEMO"
_BATCH = re.compile(r"^20\d{2}$")


def _check_verified_source(verified: bool, source: str) -> None:
    if verified and DEMO_MARKER in source.upper():
        raise ValueError("A record whose source says DEMO cannot be marked verified.")


class PlacementRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    company: str = Field(min_length=2, max_length=120)
    role: str = Field(min_length=2, max_length=120)
    job_type: Literal["internship", "full_time"]
    eligible_batches: list[str] = Field(min_length=1)
    minimum_cgpa: float | None = Field(default=None, ge=0, le=10)
    required_skills: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    location: str | None = None
    stipend_or_ctc: str | None = None
    deadline: date | None = None
    application_url: HttpUrl | None = None
    source: str = Field(min_length=3, max_length=200)
    last_updated: date
    verified: bool
    notes: str | None = None

    @field_validator("eligible_batches")
    @classmethod
    def batches_are_years(cls, value: list[str]) -> list[str]:
        bad = [b for b in value if not _BATCH.match(b)]
        if bad:
            raise ValueError(f"Batches must be 4-digit years like '2027', got {bad}.")
        return sorted(set(value))

    @model_validator(mode="after")
    def demo_records_are_never_verified(self) -> "PlacementRecord":
        _check_verified_source(self.verified, self.source)
        return self


class PlacementDataset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_notice: str = Field(min_length=10)
    last_reviewed: date | None = None
    records: list[PlacementRecord]

    @model_validator(mode="after")
    def ids_are_unique(self) -> "PlacementDataset":
        ids = [r.id for r in self.records]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"Duplicate record ids: {duplicates}")
        return self


class FaqEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    question: str = Field(min_length=5)
    answer: str = Field(min_length=10)
    keywords: list[str] = Field(default_factory=list)
    source: str = Field(min_length=3, max_length=200)
    last_updated: date
    verified: bool

    @model_validator(mode="after")
    def demo_entries_are_never_verified(self) -> "FaqEntry":
        _check_verified_source(self.verified, self.source)
        return self


class FaqDataset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_notice: str = Field(min_length=10)
    faqs: list[FaqEntry]

    @model_validator(mode="after")
    def ids_are_unique(self) -> "FaqDataset":
        ids = [f.id for f in self.faqs]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"Duplicate FAQ ids: {duplicates}")
        return self

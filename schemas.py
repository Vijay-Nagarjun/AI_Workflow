"""
Shared pydantic schemas for every LLM call that's supposed to return JSON.

Validating against these catches a malformed or partial response (a score
of "high" instead of 7, a missing field, an account_type that isn't one of
the three allowed buckets) before it reaches downstream code — instead of
silently writing garbage into the output JSON.
"""
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

ALLOWED_ACCOUNT_TYPES = {"Systems Integrator (SI)", "ISV", "Enterprise End-User"}

# How well the account fits Lab0's six platforms (SAP, Salesforce, NetSuite,
# D365, ServiceNow, Workday), judged ONLY from evidence in the search results.
#   strong -> sources show real work on/with one of those platforms
#   weak   -> only indirect or partial evidence
#   none   -> no evidence at all
ALLOWED_FIT_STRENGTHS = ("strong", "weak", "none")


class CompanyCandidate(BaseModel):
    full_name: str
    descriptor: str  # one-line disambiguator, e.g. "fintech payments app, India"
    confidence: float = Field(ge=0.0, le=1.0)


class DisambiguationResult(BaseModel):
    ambiguous: bool
    candidates: List[CompanyCandidate]

    @field_validator("candidates")
    @classmethod
    def at_least_one_candidate(cls, v: List[CompanyCandidate]) -> List[CompanyCandidate]:
        if not v:
            raise ValueError("candidates list must not be empty")
        return v


class ClassificationResult(BaseModel):
    account_type: str
    fit_strength: str
    platforms: List[str]
    pain_point: str
    decision_maker_title: str
    recent_signal: str

    @field_validator("account_type")
    @classmethod
    def account_type_known(cls, v: str) -> str:
        if v not in ALLOWED_ACCOUNT_TYPES:
            raise ValueError(f"account_type {v!r} must be one of {sorted(ALLOWED_ACCOUNT_TYPES)}")
        return v

    @field_validator("fit_strength", mode="before")
    @classmethod
    def fit_strength_known(cls, v):
        # Tolerate "Strong", " weak " etc., but nothing outside the three values.
        normalised = str(v).strip().lower()
        if normalised not in ALLOWED_FIT_STRENGTHS:
            raise ValueError(
                f"fit_strength {v!r} must be exactly one of {list(ALLOWED_FIT_STRENGTHS)}"
            )
        return normalised


class QualityResult(BaseModel):
    specificity_score: int = Field(ge=0, le=10)
    relevance_score: int = Field(ge=0, le=10)
    tone_score: int = Field(ge=0, le=10)

    # Advisory only: these do not automatically trigger regeneration.
    generic_phrases_flagged: List[str] = Field(default_factory=list)

    # Genuine problems that must be fixed before approval.
    blocking_issues: List[str] = Field(default_factory=list)

    suggested_improvement: str = ""

    # Set by quality_checker.check_email_quality (not by the model) when the
    # account is a weak/no fit and the model's relevance score was capped.
    relevance_capped: bool = False
    relevance_score_raw: Optional[int] = None


class GroundingResult(BaseModel):
    """
    Catches the Titan-ERP-number failure mode: the writer stating a
    specific, checkable "fact" (a dollar figure, a plant name, a
    case-study stat) that isn't actually anywhere in the account intel.
    """
    ungrounded_claims: List[str] = Field(default_factory=list)
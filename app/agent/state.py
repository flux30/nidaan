from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from typing_extensions import NotRequired, TypedDict


# Standard format for evidence collected by agent tools.
class EvidenceItem(TypedDict):
    id: str
    source: Literal["logs", "stack_trace", "github", "post_mortem"]
    content: str


# Every evidence-gathering tool returns this structure.
class ToolResult(TypedDict):
    evidence: list[EvidenceItem]
    limitations: list[str]


class EvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    evidence_id: str
    explanation: str


# Enforces structured and validated LLM output.
class RCAReportSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    root_cause_summary: str = Field(min_length=1)

    primary_evidence: list[EvidenceReference]

    confidence_score: float = Field(
        ge=0.0,
        le=1.0,
    )

    # These fields may be null when evidence is insufficient.
    affected_file: str | None
    affected_line: int | None = Field(ge=1)

    fix_explanation: str | None

    # Proposed unified Git diff, never automatically executed.
    patch: str | None


# Shared state passed between LangGraph nodes.
class AgentState(TypedDict):
    incident_id: str
    service_name: str
    timestamp: datetime

    # Original incident data.
    logs: str
    stack_trace: str | None

    # Number of additional evidence-gathering attempts.
    iteration_count: int

    # Fields populated by individual graph nodes.
    error_signature: NotRequired[str]

    evidence: NotRequired[list[EvidenceItem]]

    limitations: NotRequired[list[str]]

    report: NotRequired[RCAReportSchema]
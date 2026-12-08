"""
Response Models
===============
Pydantic models for all API responses.
Guarantees every response has a consistent structure
regardless of which code path executed.

Every field is documented so the Streamlit UI knows
exactly what to expect from the backend.
"""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class PhaseStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"
    CACHED = "cached"


class PhaseTrace(BaseModel):
    """Audit record for one pipeline phase"""
    phase_name: str
    status: PhaseStatus
    latency_ms: float
    input_summary: Optional[str] = None   # Brief description of input
    output_summary: Optional[str] = None  # Brief description of output
    error: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class SubQuestionResult(BaseModel):
    """Result from one decomposed sub-question"""
    id: int
    question: str = ""
    sql: Optional[str] = None
    rows: List[Dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    repair_attempts: int = 0
    phases: List[PhaseTrace] = Field(default_factory=list)


class QueryResponse(BaseModel):
    """
    Complete response for a query request.
    Includes the result, the SQL used, full audit trail,
    and conversation context.
    """

    # ── Core Result ───────────────────────────────────────────
    status: str = Field(..., description="success | error | moderation_blocked | cache_hit")
    session_id: str
    turn_id: str = Field(..., description="Unique ID for this conversation turn")

    # ── Answer ────────────────────────────────────────────────
    sql: Optional[str] = Field(None, description="Final SQL query executed")
    rows: List[Dict[str, Any]] = Field(default_factory=list, description="Result rows")
    row_count: int = Field(0, description="Number of rows returned")
    columns: List[str] = Field(default_factory=list, description="Column names in result")

    # ── Natural language answer ───────────────────────────────
    answer_text: Optional[str] = Field(
        None,
        description="Natural language summary of the result (for CHITCHAT or METADATA queries)"
    )

    # ── Conversation context ──────────────────────────────────
    is_followup: bool = Field(False, description="Was this resolved using conversation history")
    referenced_turn_ids: List[str] = Field(
        default_factory=list,
        description="Previous turn IDs this answer builds on"
    )

    # ── Pipeline metadata ────────────────────────────────────
    from_cache: bool = Field(False, description="Was this result served from Redis cache")
    was_decomposed: bool = Field(False, description="Was the question decomposed into sub-questions")
    execution_strategy: Optional[str] = Field(None, description="SEQUENTIAL | PARALLEL_MERGE | MIXED")
    sub_question_count: int = Field(1, description="Number of sub-questions executed")
    total_repair_attempts: int = Field(0, description="Total SQL repair attempts across all sub-questions")

    # ── Audit trail ──────────────────────────────────────────
    phases: List[PhaseTrace] = Field(
        default_factory=list,
        description="Per-phase timing and status for the main pipeline"
    )
    sub_question_results: List[SubQuestionResult] = Field(
        default_factory=list,
        description="Detailed results per sub-question if decomposed"
    )

    # ── Timing ────────────────────────────────────────────────
    total_latency_ms: float = Field(0.0, description="Total end-to-end latency in milliseconds")
    timestamp: datetime = Field(default_factory=datetime.utcnow)

    # ── Token usage ───────────────────────────────────────────
    total_tokens: Optional[Dict[str, int]] = Field(
        None,
        description="Token usage for this query: {input, output, total}"
    )

    # ── Error ─────────────────────────────────────────────────
    error_message: Optional[str] = Field(None, description="Error message if status is error")
    error_phase: Optional[str] = Field(None, description="Which phase failed")

    class Config:
        json_schema_extra = {
            "example": {
                "status": "success",
                "session_id": "user123-session-abc",
                "turn_id": "turn-001",
                "sql": "SELECT SUM(ss_net_paid) FROM store_sales JOIN date_dim ON ss_sold_date_sk = d_date_sk WHERE d_year = 2001",
                "rows": [{"sum": 1234567.89}],
                "row_count": 1,
                "columns": ["sum"],
                "from_cache": False,
                "total_latency_ms": 3240.5
            }
        }


class HealthResponse(BaseModel):
    """Health check response"""
    status: str = "healthy"
    environment: str
    version: str
    services: Dict[str, str] = Field(
        default_factory=dict,
        description="Status of each dependent service"
    )
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class AdminResponse(BaseModel):
    """Response for admin operations"""
    success: bool
    message: str
    details: Optional[Dict[str, Any]] = None

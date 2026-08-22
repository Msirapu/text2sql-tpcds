"""
Request Models
==============
Pydantic models for all incoming API requests.
FastAPI validates every request against these models automatically.
If validation fails, FastAPI returns HTTP 422 with clear error messages
before the request ever reaches your business logic.

Why this matters:
- Guarantees type safety throughout the pipeline
- Documents the API contract explicitly
- Prevents crashes from missing/wrong-type fields
"""

from typing import Optional, List
from pydantic import BaseModel, Field, validator


class QueryRequest(BaseModel):
    """Main query request — user asks a natural language question"""

    question: str = Field(
        ...,
        min_length=3,
        max_length=2000,
        description="Natural language question about TPC-DS retail data"
    )
    session_id: Optional[str] = Field(
        None,
        description="Session ID for conversation continuity. If not provided, a new session is created."
    )
    user_id: Optional[str] = Field(
        None,
        description="User ID from Entra ID authentication. Extracted from header automatically."
    )
    max_results: int = Field(
        default=100,
        ge=1,
        le=1000,
        description="Maximum number of rows to return"
    )
    bypass_cache: bool = Field(
        default=False,
        description="Force pipeline execution even if cached result exists"
    )

    @validator("question")
    def question_must_not_be_empty(cls, v):
        if not v.strip():
            raise ValueError("Question cannot be empty or whitespace only")
        return v.strip()

    class Config:
        json_schema_extra = {
            "example": {
                "question": "What is the total store sales revenue for year 2001?",
                "session_id": "user123-session-abc",
                "max_results": 100
            }
        }


class AdminCacheRequest(BaseModel):
    """Request to clear the query cache"""
    confirm: bool = Field(
        ...,
        description="Must be true to confirm cache clear"
    )
    pattern: Optional[str] = Field(
        None,
        description="Redis key pattern to clear. If None, clears all query cache."
    )


class AdminPromptsRequest(BaseModel):
    """Request to force refresh prompts from Langfuse"""
    confirm: bool = Field(
        ...,
        description="Must be true to confirm prompt refresh"
    )


class HealthRequest(BaseModel):
    """Health check — no body needed but model for consistency"""
    pass

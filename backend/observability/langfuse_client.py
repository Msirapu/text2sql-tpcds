"""
Langfuse Observability Client
==============================
Provides full distributed tracing for every pipeline request.

Every query produces ONE parent trace containing:
  - Input/output at every pipeline phase as Spans
  - Every LLM call as a Generation (with full prompt + response)
  - Every tool call (Qdrant, PostgreSQL, Redis) as Events
  - All metrics: latency, token counts, repair attempts
  - Full conversation history context
  - User identity from Entra ID

This gives complete visibility into:
  - What prompt was sent to the LLM
  - What the LLM responded with
  - Which tables were retrieved from Cosmos DB
  - Which anchors were found in Qdrant
  - What SQL was generated on each attempt
  - Why repairs were triggered
  - Total cost (token usage) per query
"""

import logging
from typing import Optional, Dict, Any, List
from datetime import datetime

logger = logging.getLogger(__name__)

# Module-level Langfuse client instance
_langfuse_client = None


def get_langfuse_client():
    """Get or create the Langfuse client"""
    global _langfuse_client
    return _langfuse_client


async def init_langfuse(settings) -> bool:
    """Initialize Langfuse client with settings"""
    global _langfuse_client

    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        logger.warning("Langfuse keys not configured — observability disabled")
        return False

    try:
        from langfuse import Langfuse
        _langfuse_client = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host
        )
        logger.info(f"Langfuse initialized at {settings.langfuse_host}")
        return True
    except ImportError:
        logger.warning("langfuse package not installed — observability disabled")
        return False
    except Exception as e:
        logger.error(f"Langfuse initialization failed: {e}")
        return False


class PipelineTrace:
    """
    Context manager for one complete pipeline trace.
    Wraps an entire query from input to output.

    Usage:
        async with PipelineTrace(question, user_id, session_id) as trace:
            with trace.phase("track_a") as span:
                span.input({"tables": [...], "question": question})
                result = await track_a(question)
                span.output({"pruned_tables": result})
                span.done()
    """

    def __init__(
        self,
        question: str,
        user_id: str,
        session_id: str,
        turn_id: str,
        conversation_history: List[Dict] = None
    ):
        self.question = question
        self.user_id = user_id
        self.session_id = session_id
        self.turn_id = turn_id
        self.conversation_history = conversation_history or []
        self.trace = None
        self.lf = get_langfuse_client()
        self._start_time = datetime.utcnow()

    def __enter__(self):
        if self.lf:
            try:
                self.trace = self.lf.trace(
                    name=f"query_pipeline",
                    user_id=self.user_id,
                    session_id=self.session_id,
                    input={
                        "question": self.question,
                        "turn_id": self.turn_id,
                        "conversation_history": self.conversation_history,
                        "history_turn_count": len(self.conversation_history)
                    },
                    metadata={
                        "session_id": self.session_id,
                        "turn_id": self.turn_id,
                        "user_id": self.user_id
                    },
                    tags=["pipeline", "text2sql"]
                )
            except Exception as e:
                logger.error(f"Failed to create Langfuse trace: {e}")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.trace:
            try:
                self.trace.update(
                    output={
                        "status": "error" if exc_type else "success",
                        "error": str(exc_val) if exc_val else None
                    }
                )
                self.lf.flush()
            except Exception as e:
                logger.error(f"Failed to close Langfuse trace: {e}")

    def phase(self, phase_name: str) -> "PhaseSpan":
        """Open a span for one pipeline phase"""
        return PhaseSpan(self.trace, phase_name)

    def record_metrics(self, metrics: Dict[str, Any]):
        """Record top-level metrics on the trace"""
        if self.trace:
            try:
                self.trace.update(
                    metadata={
                        "session_id": self.session_id,
                        "turn_id": self.turn_id,
                        "user_id": self.user_id,
                        **metrics
                    }
                )
            except Exception as e:
                logger.error(f"Failed to record trace metrics: {e}")

    def record_final_output(
        self,
        sql: Optional[str],
        row_count: int,
        total_latency_ms: float,
        from_cache: bool,
        total_repair_attempts: int,
        sub_question_count: int
    ):
        """Record final pipeline output on the parent trace"""
        if self.trace:
            try:
                self.trace.update(
                    output={
                        "sql": sql,
                        "row_count": row_count,
                        "from_cache": from_cache,
                        "total_latency_ms": total_latency_ms,
                        "total_repair_attempts": total_repair_attempts,
                        "sub_question_count": sub_question_count
                    }
                )
            except Exception as e:
                logger.error(f"Failed to record final output: {e}")


class PhaseSpan:
    """
    Context manager for one pipeline phase span.
    Records input, output, and timing for the phase.
    """

    def __init__(self, trace, phase_name: str):
        self.trace = trace
        self.phase_name = phase_name
        self.span = None
        self._input_data = None
        self._output_data = None

    def __enter__(self):
        if self.trace:
            try:
                self.span = self.trace.span(
                    name=self.phase_name,
                    input={}
                )
            except Exception as e:
                logger.error(f"Failed to create span {self.phase_name}: {e}")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.span:
            try:
                if exc_type:
                    self.span.update(
                        output={"error": str(exc_val)},
                        level="ERROR"
                    )
                else:
                    self.span.update(
                        output=self._output_data or {}
                    )
                self.span.end()
            except Exception as e:
                logger.error(f"Failed to close span {self.phase_name}: {e}")

    def set_input(self, data: Dict[str, Any]):
        """Record what went into this phase"""
        self._input_data = data
        if self.span:
            try:
                self.span.update(input=data)
            except Exception as e:
                logger.error(f"Failed to set span input: {e}")

    def set_output(self, data: Dict[str, Any]):
        """Record what came out of this phase"""
        self._output_data = data

    def add_event(self, name: str, data: Dict[str, Any] = None):
        """Record a notable event within this phase"""
        if self.span:
            try:
                self.span.event(
                    name=name,
                    metadata=data or {}
                )
            except Exception as e:
                logger.error(f"Failed to add event {name}: {e}")

    def record_llm_call(
        self,
        name: str,
        model: str,
        prompt_messages: List[Dict],
        completion: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        prompt_name: Optional[str] = None,
        prompt_version: Optional[int] = None
    ):
        """
        Record one LLM call as a Generation.
        This is the most important tracing call — it captures
        the exact prompt and response for every LLM interaction.

        Visible in Langfuse as a Generation with:
          - Full prompt text
          - Full model response
          - Token counts
          - Model name
          - Link to the Langfuse prompt if used
        """
        if self.span:
            try:
                generation_kwargs = dict(
                    name=name,
                    model=model,
                    input=prompt_messages,
                    output=completion,
                    usage={
                        "input": input_tokens,
                        "output": output_tokens,
                        "total": input_tokens + output_tokens
                    }
                )
                if prompt_name:
                    generation_kwargs["prompt"] = {
                        "name": prompt_name,
                        "version": prompt_version
                    }

                self.span.generation(**generation_kwargs)
            except Exception as e:
                logger.error(f"Failed to record LLM call {name}: {e}")

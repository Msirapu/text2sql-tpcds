"""
Pipeline Orchestrator
=====================

Coordinates every phase from question to result.

Phase sequence:
  0. Input guardrails
  1. Cache lookup
  2. Session memory load
  3. Planner
  4. Execute sub-questions
  5. Deterministic result packaging for PARALLEL_MERGE
  6. Output guardrails
  7. Cache write + session save
  8. Langfuse trace

IMPORTANT:
PARALLEL_MERGE does NOT use an LLM merger.

Each independent sub-question remains a separate result
and is returned through `sub_results`.
"""

import logging
import time
import uuid
from decimal import Decimal
from typing import Dict, List

logger = logging.getLogger(__name__)


async def run_pipeline(
    question: str,
    session_id: str,
    user_id: str,
    max_results: int,
    bypass_cache: bool,
    settings
) -> Dict:
    """
    Main pipeline entry point.
    Returns a dict matching the QueryResponse schema.
    """

    from backend.guardrails.input_guard import validate_input
    from backend.guardrails.output_guard import validate_output
    from backend.llm.client import get_token_accumulator, reset_token_accumulator
    from backend.memory.cache import get_cached_result, set_cached_result
    from backend.memory.session import append_turn, get_conversation_history, get_or_create_session_id
    from backend.memory.token_usage import record_query_tokens
    from backend.observability.langfuse_client import PipelineTrace
    from backend.pipeline.error_messages import translate_pipeline_error
    from backend.pipeline.executor import execute_sub_question
    from backend.pipeline.intent_classifier import classify_intent
    from backend.pipeline.merger import merge_results
    from backend.pipeline.planner import plan_query

    reset_token_accumulator()

    turn_id = str(uuid.uuid4())[:8]
    pipeline_start = time.time()

    # ── Ensure valid session ──────────────────────────────────
    session_id = await get_or_create_session_id(
        user_id,
        session_id,
        settings
    )

    # ── Load conversation history ─────────────────────────────
    history = await get_conversation_history(
        user_id,
        session_id,
        settings,
        max_turns=settings.max_conversation_history
    )

    # ── LANGFUSE TRACE ────────────────────────────────────────
    with PipelineTrace(
        question,
        user_id,
        session_id,
        turn_id,
        history
    ) as trace:

        # ======================================================
        # PHASE 0: Input Guardrails
        # ======================================================

        with trace.phase("input_guardrails") as span:

            span.set_input({
                "question": question,
                "user_id": user_id
            })

            is_valid, error_msg = await validate_input(
                question,
                settings
            )

            span.set_output({
                "is_valid": is_valid,
                "error": error_msg
            })

            if not is_valid:
                return _error_response(
                    session_id,
                    turn_id,
                    "moderation_blocked",
                    error_msg,
                    "input_guardrails"
                )

        # ======================================================
        # PHASE 0.5: Intent Classification
        #
        # Distinguishes real data questions (SQL_RETRIEVAL, handled
        # by the normal pipeline below) from questions about the
        # schema itself (METADATA_DISCOVERY) or chitchat — these are
        # answered directly here, grounded strictly in the real
        # schema tree, rather than being run through SQL generation
        # where they previously errored. Genuinely ambiguous
        # questions come back UNCLEAR with a clarifying question to
        # ask the user instead of a guess.
        # ======================================================

        with trace.phase("intent_classification") as span:

            span.set_input({"question": question})

            classification = await classify_intent(
                question, history, settings, span
            )

            span.set_output(classification)

        if classification["intent"] != "SQL_RETRIEVAL":

            answer_text = (
                classification.get("clarifying_question")
                if classification["intent"] == "UNCLEAR"
                else classification.get("answer")
            ) or "I'm not sure how to answer that — could you rephrase it?"

            non_data_response = {
                "status": "success",
                "session_id": session_id,
                "turn_id": turn_id,
                "sql": None,
                "rows": [],
                "row_count": 0,
                "columns": [],
                "answer_text": answer_text,
                "is_followup": len(history) > 0,
                "from_cache": False,
                "was_decomposed": False,
                "execution_strategy": None,
                "sub_question_count": 0,
                "total_repair_attempts": 0,
                "total_latency_ms": round((time.time() - pipeline_start) * 1000, 2),
                "total_tokens": get_token_accumulator(),
                "error_message": None,
                "error_phase": None,
                "sub_question_results": []
            }
            non_data_response["total_tokens"]["total"] = (
                non_data_response["total_tokens"]["input"]
                + non_data_response["total_tokens"]["output"]
            )

            await record_query_tokens(
                non_data_response["total_tokens"]["input"],
                non_data_response["total_tokens"]["output"],
                settings
            )
            await append_turn(
                user_id=user_id, session_id=session_id,
                question=question, answer_text=answer_text,
                sql=None, rows=[], row_count=0,
                turn_id=turn_id, settings=settings
            )

            logger.info(
                f"Intent classified as {classification['intent']} "
                f"(non-data response): turn={turn_id}"
            )

            return non_data_response

        # ======================================================
        # PHASE 1: Cache Lookup
        # ======================================================

        if not bypass_cache:

            with trace.phase("cache_lookup") as span:

                span.set_input({
                    "question": question
                })

                cached = await get_cached_result(
                    question,
                    settings
                )

                span.set_output({
                    "cache_hit": cached is not None
                })

                if cached:

                    cached["from_cache"] = True
                    cached["session_id"] = session_id
                    cached["turn_id"] = turn_id

                    logger.info(
                        f"Cache HIT for turn {turn_id}"
                    )

                    return cached

        # ======================================================
        # PHASE 2: Planner
        # ======================================================

        with trace.phase("planner") as span:

            span.set_input({
                "question": question,
                "history_turns": len(history)
            })

            plan = await plan_query(
                question,
                history,
                settings,
                span
            )

            span.set_output({
                "resolved_question": plan["resolved_question"],
                "execution_strategy": plan["execution_strategy"],
                "sub_question_count": len(
                    plan["sub_questions"]
                )
            })

        resolved_question = plan["resolved_question"]
        execution_strategy = plan["execution_strategy"]
        sub_questions = plan["sub_questions"]
        is_complex = plan["is_complex"]

        # ======================================================
        # SECOND CACHE CHECK
        # ======================================================

        if (
            not bypass_cache
            and resolved_question != question
        ):

            cached2 = await get_cached_result(
                resolved_question,
                settings
            )

            if cached2:

                cached2["from_cache"] = True
                cached2["session_id"] = session_id
                cached2["turn_id"] = turn_id

                logger.info(
                    f"Cache HIT (resolved) for turn {turn_id}"
                )

                return cached2

        # ======================================================
        # PHASE 3: Execute Sub-Questions
        # ======================================================

        sub_results: Dict[int, Dict] = {}
        all_repair_attempts = 0

        # ------------------------------------------------------
        # SIMPLE
        # ------------------------------------------------------

        if (
            execution_strategy == "SIMPLE"
            or not is_complex
        ):

            sq = sub_questions[0]

            with trace.phase(
                "sub_question_1"
            ) as span:

                span.set_input({
                    "question": sq["question"]
                })

                result = await execute_sub_question(
                    sq["question"],
                    {},
                    settings,
                    span,
                    max_results
                )

                span.set_output({
                    "row_count": result.get(
                        "row_count",
                        0
                    ),
                    "repair_attempts": result.get(
                        "repair_attempts",
                        0
                    )
                })

                sub_results[1] = result

                all_repair_attempts += result.get(
                    "repair_attempts",
                    0
                )

        # ------------------------------------------------------
        # SEQUENTIAL
        # ------------------------------------------------------

        elif execution_strategy == "SEQUENTIAL":

            for sq in sub_questions:

                prior = {
                    dep_id: sub_results.get(
                        dep_id,
                        {}
                    )
                    for dep_id in sq.get(
                        "depends_on",
                        []
                    )
                }

                with trace.phase(
                    f"sub_question_{sq['id']}"
                ) as span:

                    span.set_input({
                        "question": sq["question"],
                        "depends_on": sq.get(
                            "depends_on",
                            []
                        )
                    })

                    result = await execute_sub_question(
                        sq["question"],
                        prior,
                        settings,
                        span,
                        max_results
                    )

                    span.set_output({
                        "row_count": result.get(
                            "row_count",
                            0
                        ),
                        "is_final": sq.get(
                            "is_final_answer",
                            False
                        )
                    })

                    sub_results[sq["id"]] = result

                    all_repair_attempts += result.get(
                        "repair_attempts",
                        0
                    )

                    if sq.get(
                        "is_final_answer"
                    ):
                        break

        # ------------------------------------------------------
        # PARALLEL_MERGE / MIXED
        # ------------------------------------------------------

        elif execution_strategy in ("PARALLEL_MERGE", "MIXED"):
            import asyncio
        
            independent = [
                sq for sq in sub_questions
                if not sq.get("depends_on")
            ]
        
            dependent = sorted(
                [
                    sq for sq in sub_questions
                    if sq.get("depends_on")
                ],
                key=lambda x: len(x.get("depends_on", []))
            )
        
            # =========================================================
            # INDEPENDENT SUB-QUESTIONS
            #
            # IMPORTANT:
            # Execute each sub-question EXACTLY ONCE and SEQUENTIALLY.
            #
            # Do NOT use asyncio.gather() here.
            # Parallel LLM calls can exceed Groq TPM/RPM limits and
            # would also unnecessarily increase concurrent load.
            # =========================================================
            for i, sq in enumerate(independent):
        
                with trace.phase(f"sub_question_{sq['id']}") as span:
                    span.set_input({
                        "question": sq["question"],
                        "execution_mode": "sequential"
                    })
        
                    result = await execute_sub_question(
                        sq["question"],
                        {},
                        settings,
                        span,
                        max_results
                    )

                    span.set_output({
                        "row_count": result.get("row_count", 0),
                        "repair_attempts": result.get("repair_attempts", 0)
                    })

                    # Store exactly one result for this sub-question.
                    sub_results[sq["id"]] = result
        
                    all_repair_attempts += result.get(
                        "repair_attempts", 0
                    )
        
                # Delay between independent LLM-heavy executions.
                # This helps avoid TPM/RPM pressure.
                if i < len(independent) - 1:
                    await asyncio.sleep(5)
        
            # =========================================================
            # DEPENDENT SUB-QUESTIONS
            #
            # These are also executed exactly once, sequentially,
            # because they depend on previous results.
            # =========================================================
            for sq in dependent:
        
                prior = {
                    dep_id: sub_results.get(dep_id, {})
                    for dep_id in sq.get("depends_on", [])
                }
        
                with trace.phase(f"sub_question_{sq['id']}") as span:
                    span.set_input({
                        "question": sq["question"],
                        "depends_on": sq.get("depends_on", []),
                        "execution_mode": "sequential"
                    })
        
                    result = await execute_sub_question(
                        sq["question"],
                        prior,
                        settings,
                        span,
                        max_results
                    )

                    span.set_output({
                        "row_count": result.get("row_count", 0),
                        "repair_attempts": result.get("repair_attempts", 0),
                        "is_final": sq.get("is_final_answer", False)
                    })
        
                    sub_results[sq["id"]] = result
        
                    all_repair_attempts += result.get(
                        "repair_attempts", 0
                    )
        
                if sq.get("is_final_answer"):
                    break

        logger.info(
            "RESULT MERGE DEBUG: "
            f"is_complex={is_complex}, "
            f"execution_strategy={execution_strategy}, "
            f"sub_questions={len(sub_questions)}, "
            f"sub_results_keys={list(sub_results.keys())}"
        )
        
        # ======================================================
        # PHASE 4: Result Merger / Packaging
        # ======================================================

        if (
            is_complex
            and execution_strategy == "PARALLEL_MERGE"
        ):

            with trace.phase(
                "result_merger"
            ) as span:

                span.set_input({
                    "sub_question_count": len(
                        sub_results
                    )
                })

                # IMPORTANT:
                #
                # This is now deterministic.
                # No LLM call occurs here.

                final_result = await merge_results(
                    resolved_question,
                    sub_results,
                    settings,
                    span
                )

                span.set_output({
                    "merged_row_count": final_result.get(
                        "row_count",
                        0
                    ),
                    "sub_result_count": len(
                        final_result.get(
                            "sub_results",
                            []
                        )
                    ),
                    "llm_call": False
                })

        else:

            # Find final answer sub-question.
            final_sq = next(
                (
                    sq
                    for sq in sub_questions
                    if sq.get(
                        "is_final_answer"
                    )
                ),
                sub_questions[-1]
            )

            final_result = sub_results.get(
                final_sq["id"],
                {}
            )

        # ======================================================
        # Extract final result
        # ======================================================

        final_sql = final_result.get(
            "sql",
            ""
        )

        final_rows = final_result.get(
            "rows",
            []
        ) or []

        final_row_count = final_result.get(
            "row_count",
            len(final_rows)
        )

        sub_results_for_ui = final_result.get(
            "sub_results",
            []
        ) or []

        # ======================================================
        # PHASE 5: Output Guardrails
        # ======================================================

        with trace.phase(
            "output_guardrails"
        ) as span:

            # --------------------------------------------------
            # PARALLEL_MERGE
            #
            # Validate each table separately.
            # NEVER flatten the results.
            # --------------------------------------------------

            if sub_results_for_ui:

                validated_sub_results = []

                total_validated_rows = 0

                for sr in sub_results_for_ui:

                    sr_rows = sr.get(
                        "rows",
                        []
                    ) or []

                    sr_sql = sr.get(
                        "sql",
                        ""
                    ) or ""

                    if sr_rows:

                        clean_sr_rows, is_valid, validation_msg = (
                            await validate_output(
                                sr_rows,
                                sr_sql,
                                "",
                                settings
                            )
                        )

                        sr["rows"] = clean_sr_rows
                        sr["row_count"] = len(
                            clean_sr_rows
                        )

                        if not is_valid:
                            sr["error"] = (
                                validation_msg
                            )

                    else:

                        sr["rows"] = []
                        sr["row_count"] = 0

                    if sr.get("error"):
                        sr["error"] = translate_pipeline_error(sr["error"])

                    total_validated_rows += sr.get(
                        "row_count",
                        0
                    )

                    validated_sub_results.append(
                        sr
                    )

                sub_results_for_ui = (
                    validated_sub_results
                )

                # IMPORTANT:
                #
                # Keep top-level rows EMPTY.
                #
                # The UI gets the actual tables from
                # sub_results.
                #
                final_rows = []

                final_row_count = (
                    total_validated_rows
                )

                span.set_input({
                    "sub_result_count": len(
                        sub_results_for_ui
                    ),
                    "row_count": final_row_count
                })

                span.set_output({
                    "validation":
                        "Each sub-result validated independently"
                })

            # --------------------------------------------------
            # SIMPLE / NORMAL RESULT
            # --------------------------------------------------

            else:

                span.set_input({
                    "row_count": final_row_count
                })

                clean_rows, is_valid, validation_msg = (
                    await validate_output(
                        final_rows,
                        final_sql,
                        "",
                        settings
                    )
                )

                final_rows = clean_rows
                final_row_count = len(
                    final_rows
                )

                span.set_output({
                    "validation": validation_msg
                })

        # ======================================================
        # PHASE 6: Answer Text
        # ======================================================

        is_real_failure = False

        if sub_results_for_ui:

            successful_results = sum(
                1
                for sr in sub_results_for_ui
                if sr.get("rows")
            )

            answer_text = (
                f"Found {successful_results} "
                f"result"
                f"{'s' if successful_results != 1 else ''} "
                f"for your query."
            )

            truncated_ids = [
                sr["id"] for sr in sub_results_for_ui if sr.get("truncated")
            ]
            if truncated_ids:
                answer_text += (
                    f" Sub-question{'s' if len(truncated_ids) != 1 else ''} "
                    f"{', '.join(str(i) for i in truncated_ids)} matched more rows "
                    f"than the {max_results} shown — narrow the question "
                    f"(add a filter, or ask for a specific top-N/aggregate) "
                    f"for a complete answer."
                )

        else:

            final_error = final_result.get("error") or ""

            # "No results" means the query ran fine and legitimately
            # found nothing — that's a normal success, not a failure.
            # Any other non-empty error (security block, SQL syntax
            # error, undefined table/column, exhausted repairs, etc.)
            # means the pipeline actually failed and was previously
            # being silently reported as "success" with 0 rows.
            is_real_failure = (
                final_row_count == 0
                and bool(final_error)
                and final_error != "No results"
            )

            if is_real_failure:
                answer_text = translate_pipeline_error(final_error)
                logger.warning(
                    f"Pipeline failure surfaced to user: "
                    f"turn={turn_id} raw_error={final_error!r}"
                )
            else:
                answer_text = _build_answer_text(
                    resolved_question,
                    final_sql,
                    final_rows,
                    final_row_count,
                    final_result.get("truncated", False),
                    max_results
                )

        # ======================================================
        # Build API Response
        # ======================================================

        total_latency_ms = round(
            (time.time() - pipeline_start) * 1000,
            2
        )

        token_usage = get_token_accumulator()
        total_tokens = {
            "input": token_usage["input"],
            "output": token_usage["output"],
            "total": token_usage["input"] + token_usage["output"]
        }

        # Ensure every decomposed result contains the original question
# required by the QueryResponse model.
        for sr in sub_results_for_ui:
            sr_id = sr.get("id")
        
            if not sr.get("question"):
                matching_sq = next(
                    (
                        sq
                        for sq in sub_questions
                        if sq.get("id") == sr_id
                    ),
                    None
                )
        
                sr["question"] = (
                    matching_sq.get("question", "")
                    if matching_sq
                    else ""
                )

        response = {
            "status": "error" if is_real_failure else "success",

            "session_id": session_id,
            "turn_id": turn_id,

            "sql": final_sql,

            # SIMPLE query:
            # actual rows
            #
            # PARALLEL_MERGE:
            # intentionally empty because each result
            # lives independently in sub_results.
            "rows": final_rows,

            "row_count": final_row_count,

            "columns": (
                list(final_rows[0].keys())
                if final_rows
                else []
            ),

            "answer_text": answer_text,

            "is_followup": len(history) > 0,

            "from_cache": False,

            "was_decomposed": is_complex,

            "execution_strategy":
                execution_strategy,

            "sub_question_count":
                len(sub_questions),

            "total_repair_attempts":
                all_repair_attempts,

            "total_latency_ms":
                total_latency_ms,

            "total_tokens": total_tokens,

            # Populated only when the pipeline genuinely failed
            # (see is_real_failure above) so the UI's existing
            # error-rendering path picks it up.
            "error_message": answer_text if is_real_failure else None,

            "error_phase": "sql_execution" if is_real_failure else None,

            # CRITICAL:
            # Separate result tables are preserved here.
            "sub_question_results":
                sub_results_for_ui
        }

        await record_query_tokens(
            token_usage["input"],
            token_usage["output"],
            settings
        )

        # ======================================================
        # PHASE 7: Cache
        # ======================================================

        # Do not cache a multi-result response based on the
        # empty top-level `rows`.
        #
        # Cache only normal/simple successful results here.

        if (
            not sub_results_for_ui
            and final_row_count > 0
            and all_repair_attempts == 0
            and not final_result.get("error")
        ):

            await set_cached_result(
                resolved_question,
                response,
                settings
            )

            if resolved_question != question:

                await set_cached_result(
                    question,
                    response,
                    settings
                )

        # ======================================================
        # PHASE 8: Session Save
        # ======================================================

        await append_turn(
            user_id=user_id,
            session_id=session_id,
            question=resolved_question,
            answer_text=answer_text,
            sql=final_sql,
            rows=final_rows,
            row_count=final_row_count,
            turn_id=turn_id,
            settings=settings
        )

        # ======================================================
        # Langfuse Final Metrics
        # ======================================================

        trace.record_final_output(
            sql=final_sql,
            row_count=final_row_count,
            total_latency_ms=total_latency_ms,
            from_cache=False,
            total_repair_attempts=all_repair_attempts,
            sub_question_count=len(sub_questions)
        )

        logger.info(
            f"Pipeline complete: "
            f"turn={turn_id} "
            f"rows={final_row_count} "
            f"sub_results={len(sub_results_for_ui)} "
            f"repairs={all_repair_attempts} "
            f"latency={total_latency_ms}ms"
        )

        return response


def _build_answer_text(
    question: str,
    sql: str,
    rows: List,
    row_count: int,
    truncated: bool = False,
    max_results: int = 200
) -> str:
    """
    Build a brief natural-language summary of a normal result.
    """

    if row_count == 0:
        return f"No results found for: {question}"

    truncation_note = (
        f" Your query matched more than {max_results} rows — "
        f"showing the first {max_results}. Narrow the question "
        f"(add a filter, or ask for a specific top-N/aggregate) "
        f"for a complete answer."
        if truncated else ""
    )

    if row_count == 1 and rows:

        row = rows[0]

        if len(row) == 1:

            key, value = list(
                row.items()
            )[0]

            if isinstance(
                value,
                (int, float, Decimal)
            ):
                return (
                    f"The {key} is "
                    f"{value:,}"
                    f"{truncation_note}"
                )

            return f"Result: {value}{truncation_note}"

    return (
        f"Found {row_count:,} "
        f"result"
        f"{'s' if row_count != 1 else ''} "
        f"for your query."
        f"{truncation_note}"
    )


def _error_response(
    session_id: str,
    turn_id: str,
    status: str,
    message: str,
    phase: str
) -> Dict:
    """
    Build a standardized error response.
    """

    return {
        "status": status,

        "session_id":
            session_id,

        "turn_id":
            turn_id,

        "sql":
            None,

        "rows":
            [],

        "row_count":
            0,

        "columns":
            [],

        "answer_text":
            message,

        "is_followup":
            False,

        "from_cache":
            False,

        "was_decomposed":
            False,

        "execution_strategy":
            None,

        "sub_question_count":
            0,

        "total_repair_attempts":
            0,

        "total_latency_ms":
            0.0,

        "error_message":
            message,

        "error_phase":
            phase
    }
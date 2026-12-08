"""
Unit tests for pipeline/planner.py's _detect_independent_questions() —
the deterministic, regex-based pre-check that runs before any LLM call
specifically to prevent a truncated planner response from silently
degrading a multi-question request into a single SIMPLE query.
"""
from backend.pipeline.planner import _detect_independent_questions


def test_q1_q2_markers_detected():
    plan = _detect_independent_questions(
        "q1) total store revenue in 2001 q2) total web revenue in 2001"
    )
    assert plan is not None
    assert plan["execution_strategy"] == "PARALLEL_MERGE"
    assert plan["is_complex"] is True
    assert len(plan["sub_questions"]) == 2
    assert plan["sub_questions"][0]["question"] == "total store revenue in 2001"
    assert plan["sub_questions"][1]["question"] == "total web revenue in 2001"


def test_numbered_list_detected():
    plan = _detect_independent_questions(
        "1) how many customers in 2001 2) how many customers in 2002"
    )
    assert plan is not None
    assert len(plan["sub_questions"]) == 2


def test_multiple_question_marks_detected():
    plan = _detect_independent_questions(
        "What is total store revenue in 2001? What is total web revenue in 2001?"
    )
    assert plan is not None
    assert len(plan["sub_questions"]) == 2


def test_single_simple_question_not_decomposed():
    plan = _detect_independent_questions("total store sales revenue in 2001")
    assert plan is None


def test_single_question_mark_not_decomposed():
    plan = _detect_independent_questions("What is total store revenue in 2001?")
    assert plan is None


def test_empty_question_returns_none():
    assert _detect_independent_questions("") is None
    assert _detect_independent_questions("   ") is None


def test_parallel_plan_uses_multiple_tables_merge_mode():
    plan = _detect_independent_questions("q1) revenue by store q2) revenue by web")
    assert plan["merge_mode"] == "MULTIPLE_TABLES"


def test_sub_questions_are_independent_not_final_answer_flagged():
    # PARALLEL_MERGE sub-questions should not carry is_final_answer=True
    # (that flag matters for SEQUENTIAL, not PARALLEL_MERGE).
    plan = _detect_independent_questions("q1) revenue by store q2) revenue by web")
    for sq in plan["sub_questions"]:
        assert sq["is_final_answer"] is False
        assert sq["depends_on"] == []

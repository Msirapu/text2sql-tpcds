"""
Unit tests for pipeline/error_messages.py — every internal error shape
must map to a plain-language message, never leak raw internals, and
never raise on unexpected input.
"""
import pytest
from backend.pipeline.error_messages import translate_pipeline_error


@pytest.mark.parametrize("raw_error", [
    "security check failed: unauthorized tables",
    "SYNTAX_ERROR: syntax error at or near 'SELCT'",
    "UNDEFINED_TABLE: relation \"nonexistent\" does not exist",
    "UNDEFINED_COLUMN: column \"foo\" does not exist",
    "CONNECTION_LIMIT: too many connections",
    "EXECUTION_ERROR: something failed",
    "Schema retrieval failed — please try again: timeout",
    "SQL generation returned empty result",
    "Logic flaw: joins the wrong table",
    "Max attempts exceeded",
])
def test_known_error_shapes_translate_to_plain_language(raw_error):
    result = translate_pipeline_error(raw_error)
    assert isinstance(result, str)
    assert len(result) > 0
    # Never leak raw internal error text back to the user.
    assert "SYNTAX_ERROR" not in result
    assert "UNDEFINED_" not in result
    assert "CONNECTION_LIMIT" not in result


def test_unknown_error_falls_back_to_generic_message():
    result = translate_pipeline_error("some totally unexpected internal exception trace")
    assert result == "Something went wrong while processing your question. Please try again or rephrase it."


def test_empty_error_does_not_raise():
    result = translate_pipeline_error("")
    assert isinstance(result, str)


def test_none_error_does_not_raise():
    result = translate_pipeline_error(None)
    assert isinstance(result, str)


def test_case_insensitive_matching():
    result_lower = translate_pipeline_error("SECURITY CHECK FAILED: blocked")
    result_mixed = translate_pipeline_error("Security Check Failed: blocked")
    assert result_lower == result_mixed

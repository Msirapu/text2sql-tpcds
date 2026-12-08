"""
Shared Error Translation
=========================
Translates internal pipeline/DB error strings into messages that are
safe and clear to show directly to end users.

Internal error strings (SQL syntax errors, undefined table/column
names, security-check rejections, DB driver exceptions) can leak
schema details or look like a crash to a non-technical user. This
maps known error shapes to plain-language explanations and always
falls back to a generic message rather than ever passing a raw
internal string through to the UI.

Used by both the read-only query pipeline (pipeline/orchestrator.py)
and the DDL execution path (execution/ddl_executor.py).
"""


def translate_pipeline_error(raw_error: str) -> str:
    error = (raw_error or "").strip()
    lowered = error.lower()

    if "security check failed" in lowered:
        return "I couldn't safely generate a query for that question. Please try rephrasing it."
    if error.startswith("SYNTAX_ERROR"):
        return "I generated an invalid query for that question. Please try rephrasing it."
    if error.startswith("UNDEFINED_TABLE") or error.startswith("UNDEFINED_COLUMN"):
        return "I referenced data that isn't available for that question. Please try rephrasing it."
    if error.startswith("CONNECTION_LIMIT"):
        return "The database is temporarily overloaded. Please try again in a moment."
    if error.startswith("EXECUTION_ERROR"):
        return "The database couldn't run the generated query. Please try rephrasing your question."
    if "schema retrieval failed" in lowered:
        return "I couldn't determine which data to use for that question. Please try again."
    if "sql generation returned empty result" in lowered:
        return "I wasn't able to generate a query for that question. Please try rephrasing it."
    if "logic flaw" in lowered:
        return (
            "I generated a query but wasn't confident it correctly answers "
            "your question. Please try rephrasing it or being more specific."
        )
    if "max attempts exceeded" in lowered:
        return (
            "I wasn't able to produce a working query for that question "
            "after several attempts. Please try rephrasing it."
        )

    return "Something went wrong while processing your question. Please try again or rephrase it."

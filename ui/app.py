"""
Text2SQL — Streamlit Chat UI
==============================
Full ChatGPT/Claude style conversation interface.
"""

import os
import uuid
import json
import requests
import streamlit as st

# ── CONFIGURATION ─────────────────────────────────────────────
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000")
APP_NAME = os.getenv("APP_NAME", "Text2SQL")

# ── PAGE SETUP ────────────────────────────────────────────────
st.set_page_config(
    page_title=APP_NAME,
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded"
)

# ── CUSTOM CSS ────────────────────────────────────────────────
st.markdown("""
<style>
.chat-message-user {
    background: #1e88e5;
    color: white;
    padding: 12px 16px;
    border-radius: 18px 18px 4px 18px;
    margin: 8px 0 8px 20%;
    text-align: right;
    word-wrap: break-word;
}
.chat-message-bot {
    background: #f5f5f5;
    color: #333;
    padding: 12px 16px;
    border-radius: 18px 18px 18px 4px;
    margin: 8px 20% 8px 0;
    word-wrap: break-word;
}
.chat-message-error {
    background: #ffebee;
    color: #c62828;
    padding: 12px 16px;
    border-radius: 18px 18px 18px 4px;
    margin: 8px 20% 8px 0;
}
#MainMenu {visibility: hidden;}
footer {visibility: hidden;}
</style>
""", unsafe_allow_html=True)


# ── SESSION STATE INIT ────────────────────────────────────────
def init_session():
    if "session_id" not in st.session_state:
        st.session_state.session_id = str(uuid.uuid4())[:8]
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "total_queries" not in st.session_state:
        st.session_state.total_queries = 0
    if "total_latency_ms" not in st.session_state:
        st.session_state.total_latency_ms = 0.0


# ── API CALL ─────────────────────────────────────────────────
def _friendly_http_error(status_code: int, payload) -> str:
    """
    Turn a non-2xx backend response into a plain-language message.
    Prefers the backend's own crafted error text when present
    (e.g. the rate limiter's message, or our error_message field)
    over a generic status-code explanation — never surfaces raw
    requests/HTTP exception text to the user.
    """
    if isinstance(payload, dict):
        validation_errors = payload.get("validation_errors")
        if validation_errors:
            fields = ", ".join(
                str(v.get("field", "")) for v in validation_errors if isinstance(v, dict)
            )
            return f"Your question wasn't valid ({fields}). Please rephrase and try again."

        msg = payload.get("error_message")
        if msg:
            return msg

    if status_code == 429:
        return "You're sending requests too quickly. Please wait a moment and try again."
    if status_code == 422:
        return "That question couldn't be processed. Please rephrase and try again."
    if status_code >= 500:
        return "The backend ran into an internal error. Please try again in a moment."
    if status_code == 404:
        return "The requested resource wasn't found."
    return f"The backend returned an unexpected error (HTTP {status_code}). Please try again."


def call_backend(question: str, session_id: str) -> dict:
    try:
        response = requests.post(
            f"{BACKEND_URL}/query",
            json={
                "question": question,
                "session_id": session_id,
                "max_results": 200
            },
            timeout=600  # 10 minutes — allows for rate limit retry waits
        )
    except requests.exceptions.Timeout:
        return {
            "status": "error",
            "error_message": "The request took too long and timed out. Please try again.",
            "rows": [], "row_count": 0, "sql": None,
            "total_latency_ms": 600000
        }
    except requests.exceptions.ConnectionError:
        return {
            "status": "error",
            "error_message": f"Can't reach the backend at {BACKEND_URL}. Please check it's running and try again.",
            "rows": [], "row_count": 0, "sql": None,
            "total_latency_ms": 0
        }
    except requests.exceptions.RequestException:
        return {
            "status": "error",
            "error_message": "Something went wrong while contacting the backend. Please try again.",
            "rows": [], "row_count": 0, "sql": None,
            "total_latency_ms": 0
        }

    # The backend always returns structured JSON, on success and on
    # error alike (see main.py's exception handlers) — parse it first
    # regardless of status code so we can surface its own message.
    try:
        payload = response.json()
    except ValueError:
        payload = None

    if response.status_code == 200 and isinstance(payload, dict):
        return payload

    return {
        "status": "error",
        "error_message": _friendly_http_error(response.status_code, payload),
        "rows": [], "row_count": 0, "sql": None,
        "total_latency_ms": 0
    }


# ── RENDER HELPERS ────────────────────────────────────────────
def render_user_message(content: str):
    st.markdown(
        f'<div class="chat-message-user">💬 {content}</div>',
        unsafe_allow_html=True
    )


def render_dataframe(rows, label=None, sql=None):
    """Render a single result table with optional label and SQL expander."""
    import pandas as pd
    if not rows:
        return
    df = pd.DataFrame(rows)
    for col in df.columns:
        if df[col].dtype in ["float64", "float32"]:
            df[col] = df[col].round(2)
    if label:
        st.markdown(f"**{label}**")
    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
        height=min(400, 35 + len(df) * 35)
    )
    st.caption(f"{len(rows):,} row{'s' if len(rows) != 1 else ''} returned")
    if sql:
        with st.expander("📝 View SQL", expanded=False):
            st.code(sql, language="sql")


def render_bot_response(response: dict, question: str):
    status = response.get("status", "error")
    latency = response.get("total_latency_ms", 0)
    from_cache = response.get("from_cache", False)
    row_count = response.get("row_count", 0)
    sql = response.get("sql", "")
    rows = response.get("rows", []) or []
    answer_text = response.get("answer_text", "")
    repairs = response.get("total_repair_attempts", 0)
    decomposed = response.get("was_decomposed", False)

    # ----------------------------------------------------------
    # Normalize sub_results.
    #
    # Expected backend format:
    #
    # [
    #   {
    #       "id": 1,
    #       "rows": [...],
    #       "sql": "..."
    #   },
    #   {
    #       "id": 2,
    #       "rows": [...],
    #       "sql": "..."
    #   }
    # ]
    #
    # Also tolerate a dictionary keyed by sub-question ID.
    # ----------------------------------------------------------

    raw_sub_results = response.get("sub_question_results", []) or []

    if isinstance(raw_sub_results, dict):
        normalized_sub_results = []

        for key, value in raw_sub_results.items():

            if isinstance(value, dict):
                sr = dict(value)
                sr.setdefault("id", key)
                normalized_sub_results.append(sr)

            elif isinstance(value, list):
                normalized_sub_results.append({
                    "id": key,
                    "rows": value
                })

        sub_results = normalized_sub_results

    elif isinstance(raw_sub_results, list):
        sub_results = raw_sub_results

    else:
        sub_results = []

    # ----------------------------------------------------------
    # Error response
    # ----------------------------------------------------------

    if status in ("error", "moderation_blocked"):

        error_msg = response.get(
            "error_message",
            "An error occurred"
        )

        st.markdown(
            f'<div class="chat-message-error">'
            f'⚠️ {error_msg}'
            f'</div>',
            unsafe_allow_html=True
        )

        return

    # ----------------------------------------------------------
    # Bot message
    # ----------------------------------------------------------

    cache_badge = (
        " 🔵 cached"
        if from_cache
        else ""
    )

    repair_badge = (
        f" 🔧 {repairs} repair"
        f"{'s' if repairs != 1 else ''}"
        if repairs > 0
        else ""
    )

    decomposed_badge = (
        " 🔀 multi-question"
        if decomposed
        else ""
    )

    latency_str = (
        f"{latency / 1000:.1f}s"
        if latency > 0
        else ""
    )

    bot_text = (
        answer_text
        or
        f"Found {row_count:,} result"
        f"{'s' if row_count != 1 else ''}."
    )

    st.markdown(
        f'<div class="chat-message-bot">'
        f'🤖 {bot_text}<br>'
        f'<small style="color:#888">'
        f'{latency_str}'
        f'{cache_badge}'
        f'{repair_badge}'
        f'{decomposed_badge}'
        f'</small>'
        f'</div>',
        unsafe_allow_html=True
    )

    # ==========================================================
    # MULTI-QUESTION RESULTS
    # ==========================================================

    if sub_results:

        displayed_tables = 0

        for index, sr in enumerate(
            sub_results,
            start=1
        ):

            # --------------------------------------------------
            # Defensive normalization of each sub-result
            # --------------------------------------------------

            if not isinstance(sr, dict):
                continue

            sr_id = sr.get(
                "id",
                index
            )

            sr_sql = sr.get(
                "sql",
                ""
            ) or ""

            sr_error = sr.get(
                "error",
                ""
            ) or ""

            sr_rows = sr.get(
                "rows",
                []
            ) or []

            # Some result packaging may put the actual result
            # inside "result". Support that without changing
            # the backend.
            if not sr_rows and isinstance(
                sr.get("result"),
                dict
            ):

                result_obj = sr["result"]

                sr_rows = result_obj.get(
                    "rows",
                    []
                ) or []

                if not sr_sql:
                    sr_sql = result_obj.get(
                        "sql",
                        ""
                    ) or ""

                if not sr_error:
                    sr_error = result_obj.get(
                        "error",
                        ""
                    ) or ""

            # A sub-result may itself contain a single
            # dictionary row.
            if isinstance(sr_rows, dict):
                sr_rows = [sr_rows]

            if sr_error and not sr_rows:
                st.warning(
                    f"Answer {sr_id}: {sr_error}"
                )
                continue

            # --------------------------------------------------
            # ACTUAL TABLE RENDERING
            # --------------------------------------------------

            if sr_rows:

                displayed_tables += 1

                render_dataframe(
                    sr_rows,
                    label=f"Answer {sr_id}",
                    sql=sr_sql
                )

        # ------------------------------------------------------
        # Important: do NOT fall through to the single-result
        # renderer when sub_results exists.
        # ------------------------------------------------------

        if displayed_tables == 0:

            st.warning(
                "The backend returned multiple result sets, "
                "but no table rows were found in the response."
            )

        return

    # ==========================================================
    # SINGLE RESULT
    # ==========================================================

    if rows and row_count > 0:

        render_dataframe(
            rows,
            sql=sql
        )

        return

    # ==========================================================
    # EMPTY RESULT
    # ==========================================================

    if status == "success" and row_count == 0:

        st.info(
            "Query returned no results. "
            "Try rephrasing or check filters."
        )


# ── SIDEBAR ───────────────────────────────────────────────────
def render_sidebar():
    with st.sidebar:
        st.title(f"🔍 {APP_NAME}")
        st.markdown("---")

        st.markdown("**Session**")
        st.code(st.session_state.session_id, language=None)

        st.markdown("**Session Stats**")
        col1, col2 = st.columns(2)
        col1.metric("Queries", st.session_state.total_queries)
        if st.session_state.total_queries > 0:
            avg_latency = st.session_state.total_latency_ms / st.session_state.total_queries
            col2.metric("Avg latency", f"{avg_latency/1000:.1f}s")
        else:
            col2.metric("Avg latency", "—")

        st.markdown("---")

        if st.button("🆕 New Conversation", use_container_width=True):
            st.session_state.messages = []
            st.session_state.session_id = str(uuid.uuid4())[:8]
            st.session_state.total_queries = 0
            st.session_state.total_latency_ms = 0.0
            st.rerun()

        st.markdown("---")

        st.markdown("**Example Questions**")
        examples_env = os.getenv("EXAMPLE_QUESTIONS", "")
        if examples_env:
            examples = [e.strip() for e in examples_env.split("|") if e.strip()]
        else:
            examples = []
        for ex in examples:
            if st.button(ex, use_container_width=True, key=f"ex_{hash(ex)}"):
                st.session_state["prefill_question"] = ex
                st.rerun()

        st.markdown("---")

        if st.button("🏥 Check Health", use_container_width=True):
            try:
                r = requests.get(f"{BACKEND_URL}/health", timeout=5)
                health = r.json()
                for svc, status in health.items():
                    if svc not in ("status", "timestamp"):
                        icon = "✅" if status == "healthy" else "⚠️"
                        st.caption(f"{icon} {svc}: {status}")
            except Exception as e:
                st.error(f"Backend unreachable: {e}")


# ── MAIN APP ──────────────────────────────────────────────────
def main():
    init_session()
    render_sidebar()

    st.markdown("### Ask anything about the connected database")
    st.markdown(
        "Type your question in plain English. "
        "Use q1) q2) format for multiple questions. "
        "If the result is wrong, tell me what's wrong and I will fix it."
    )
    st.markdown("---")

    for msg in st.session_state.messages:
        if msg["role"] == "user":
            render_user_message(msg["content"])
        else:
            render_bot_response(msg["response"], msg.get("question", ""))

    prefill = st.session_state.pop("prefill_question", "")
    user_input = st.chat_input("Ask a question...", key="chat_input")
    question = user_input or prefill

    if question:
        st.session_state.messages.append({"role": "user", "content": question})
        render_user_message(question)

        with st.spinner("Generating SQL and querying database..."):
            response = call_backend(question, st.session_state.session_id)

        st.session_state.messages.append({
            "role": "assistant",
            "response": response,
            "question": question
        })

        st.session_state.total_queries += 1
        st.session_state.total_latency_ms += response.get("total_latency_ms", 0)

        if response.get("session_id"):
            st.session_state.session_id = response["session_id"]

        render_bot_response(response, question)
        st.rerun()


if __name__ == "__main__":
    main()
